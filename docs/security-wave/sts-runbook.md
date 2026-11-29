# STS-scoped Iceberg credentials: runbook (CAT-287)

Follow-on of CAT-81 item 4. Until now the Iceberg REST catalog (`/v1/catalyst/*`) vended the
**long-lived, bucket-wide keys** from `storage_buckets` in loadTable, create, register,
commit and scan-plan responses. The 2026-11 security wave narrowed *who* gets them (JWT
users past the lake gate with no Shield restriction on the table, plus service accounts;
`api/iceberg_credential_policy.py`). It did not narrow *what* they open: anyone who
received them could read and write every table in that tier bucket for as long as the
keys stay valid.

With `ICEBERG_STS_ENABLED=true` the api mints **MinIO STS AssumeRole credentials** for each
table instead. They are limited to that table's location prefix, can write only on commit
routes, and expire (default 1 h). The switch is **off by default**. While it is off the api
behaves exactly as before, apart from the new `/credentials` endpoint, which answers 501.

> **Owner-gated.** Nothing in this runbook has been run. The MinIO steps (section 2) need the
> MinIO admin credentials and change IAM on 192.168.1.5. Run them only with the owner's
> approval.

## 1. Design

| Item | Behaviour |
|------|-----------|
| Switch | env `ICEBERG_STS_ENABLED` (api deployment), read once at startup |
| Signer | a dedicated MinIO user `catalyst-sts` (Secret `catalyst-sts-minio`). The bucket keys **cannot** sign: AssumeRole with them answered `AccessDenied` (probe below). |
| Session policy | `s3:GetObject` on `<bucket>/<table-prefix>/*`; `s3:ListBucket` on the bucket with condition `s3:prefix` in `[<prefix>, <prefix>/*]`. Commit/create/register (write mode) add `s3:PutObject`, `s3:DeleteObject`, `s3:AbortMultipartUpload`, `s3:ListMultipartUploadParts` on the same prefix. If the metadata file sits outside the location (registered tables), its directory is added **read-only**. A location at the bucket root, or one containing `* ? $` or `..`, is refused: the call fails closed and nothing is minted. |
| Effective rights | the intersection of the `catalyst-sts` user's policy and the session policy |
| Duration | `ICEBERG_STS_DURATION_SECONDS` (900–43200, default 3600) |
| Cache | in-process, per (STS endpoint, signer, table scope, mode). Credentials are re-minted when less than max(60 s, duration/4) of their life is left, so every vended credential has at least 15 min left at the default duration. At most 1024 entries. |
| Response | `config` and spec `storage-credentials: [{"prefix": "s3://bucket/prefix", "config": {...}}]` carry `s3.access-key-id`, `s3.secret-access-key`, `s3.session-token`, `s3.session-token-expires-at-ms`. Scan-plan responses (which had a raw config in `storage-credentials`) switch to the spec shape. |
| Refresh | `GET /v1/{prefix}/namespaces/{ns}/tables/{t}/credentials` (spec loadCredentials) returns read-scoped credentials, with the same caller gate as loadTable. It answers 501 while the switch is off. |
| Who gets static keys | service accounts named in `ICEBERG_STS_STATIC_SERVICE_ACCOUNTS`. This must be a real service-account principal on an auth-enabled deployment; a user with the same display name does not count, and with auth disabled nobody does. The default manifest lists `flight-rust-catalog` (see section 5). |
| Gate | unchanged. STS applies only *after* `may_receive_storage_credentials` allowed the caller. Personal keys, and users who fail the gate or have a Shield restriction, still get metadata only. |
| Failure | there is **never a static fallback**. Read routes (loadTable, plan, credentials) answer **503 `ServiceUnavailableException`**. Write routes (create/register/commit) have already applied the change, so they answer 200 with **metadata only**; this stops the client retrying a commit that succeeded. Logs carry the table URI, the mode and the exception class/code, never key material. |
| Metrics | `catalyst_iceberg_sts_mint_total{outcome=ok\|error}`, `catalyst_iceberg_credential_vend_total{outcome=sts\|static_exempt\|failed, mode=read\|write}` |
| Internal reads | pyiceberg inside the api, the scheduler-worker and the native catalog keep their own static settings and are not affected |

Code: `core/sts_session_policy.py` (policy, pure), `core/sts_credentials.py` (settings,
boto3 client, cache), `api/iceberg_sts_vending.py` (response rewrite, exemptions, metric),
`api/routes/iceberg_rest.py` (`vend_storage_credentials`, `/credentials`). Rust Flight:
`rust-flight/src/query/refreshing_table.rs` + `executor.rs` (credential-expiry renewal).

### Topology facts (read-only checks, 2026-11-29)

- Every `storage_buckets` row (`catalystsilver`, `catalystbronze`, `sandbox`, `data`,
  `catalyst`) has the endpoint `http://192.168.1.5:9000` and region `us-east-1`. That is
  **one MinIO deployment and one STS endpoint**. `ICEBERG_STS_ENDPOINT` can override it.
  By default the bucket's endpoint is used.
- All five rows share **one** access key id (`count(distinct access_key_id) = 1`).
- Feasibility probe: **one** AssumeRole call from the api pod, signed with that bucket key, with
  a read-only session policy for `mlb.lahman.batting` (bucket `data`) and DurationSeconds=900.
  MinIO answered **`AccessDenied`**. The STS endpoint itself answers (it returned an STS error,
  not a 404 or NotImplemented). MinIO refuses AssumeRole for service-account (access-key)
  credentials, and for temporary credentials. The bucket key is most likely one of those (whether it is the root key could not be checked without MinIO admin access). Either way it cannot be the signer. A
  dedicated regular MinIO user is required. No credentials were issued and nothing was printed.

## 2. MinIO setup (owner)

Run these from a machine that has `mc` and the MinIO admin credentials. Do not paste secrets
into shell history: use `read -s`.

```bash
read -s -p "MinIO admin secret: " MINIO_ADMIN_SECRET; echo
mc alias set catalyst-admin http://192.168.1.5:9000 <minio-admin-user> "$MINIO_ADMIN_SECRET"
unset MINIO_ADMIN_SECRET

# Parent policy: the most any vended credential may ever do (session policies only narrow).
cat > /tmp/catalyst-sts-parent.json <<'EOF'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                 "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
      "Resource": ["arn:aws:s3:::catalyst/*", "arn:aws:s3:::data/*",
                   "arn:aws:s3:::catalystsilver/*", "arn:aws:s3:::catalystbronze/*",
                   "arn:aws:s3:::sandbox/*"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": ["arn:aws:s3:::catalyst", "arn:aws:s3:::data",
                   "arn:aws:s3:::catalystsilver", "arn:aws:s3:::catalystbronze",
                   "arn:aws:s3:::sandbox"]
    }
  ]
}
EOF
mc admin policy create catalyst-admin catalyst-sts-parent /tmp/catalyst-sts-parent.json

# Dedicated signer user (a regular user, NOT a service account / access key).
STS_SECRET=$(openssl rand -base64 36 | tr -d '/+=' | cut -c1-40)
mc admin user add catalyst-admin catalyst-sts "$STS_SECRET"
mc admin policy attach catalyst-admin catalyst-sts-parent --user catalyst-sts
mc admin user info catalyst-admin catalyst-sts     # status: enabled, policy: catalyst-sts-parent
```

If a bucket is added to `storage_buckets` later, add it to `catalyst-sts-parent` as well.
Until you do, minting for tables in that bucket returns credentials that MinIO denies.

## 3. Kubernetes secret

```bash
# on compute1, with STS_SECRET carried over without echoing (e.g. paste into read -s)
read -s -p "catalyst-sts secret: " STS_SECRET; echo
sudo kubectl create secret generic catalyst-sts-minio -n catalyst \
  --from-literal=access-key=catalyst-sts \
  --from-literal=secret-key="$STS_SECRET"
unset STS_SECRET
```

## 4. Deploy and enable

1. Build and deploy the api image from this branch (digest-pinned on api, scheduler-worker and
   compute, as in CLAUDE.md). Then apply `k8s/system/api.yaml`, which adds the env entries with
   `ICEBERG_STS_ENABLED="false"` and the optional secret refs. Behaviour is unchanged at this point.
2. Verify the switch is off: `GET .../tables/<t>/credentials` → 501.
3. Enable:
   ```bash
   sudo kubectl set env deployment/api -n catalyst ICEBERG_STS_ENABLED=true
   sudo kubectl rollout status deployment/api -n catalyst
   ```
   (`set env` keeps the pinned image digest.)

## 5. Rust Flight (consumer)

- iceberg-rust 0.10 / iceberg-storage-opendal 0.10.1 passes `s3.session-token` to opendal, so
  session credentials work for reads.
- Before this change a registered table's provider was rebuilt **only when its
  metadata-location changed**. The `RefreshingTable` check runs every
  `FLIGHT_TABLE_REFRESH_SECONDS`, default 10 s, but a quiet table would have kept expired
  credentials and started failing with 403. This branch also rebuilds the provider when the
  current credentials expire within 10 min **and** the catalog now returns longer-lived ones.
  It also rebuilds once when the catalog switches between static and expiring keys. Expiry is
  read from `s3.session-token-expires-at-ms`.
- Metadata-only `count(*)` builds a fresh FileIO on every call, so it is unaffected.
- The opt-in glob fallback (`FLIGHT_ALLOW_GLOB_FALLBACK`, off) ignores `s3.session-token` and
  would fail under STS.
- **Phased rollout:** keep `flight-rust-catalog` in `ICEBERG_STS_STATIC_SERVICE_ACCOUNTS` (the
  manifest default) when you first enable STS. Once the flight image with renewal is deployed,
  drop it from the list (`kubectl set env deployment/api ICEBERG_STS_STATIC_SERVICE_ACCOUNTS=`).
  Then run DataFusion queries on the same table across more than one credential lifetime.
  Setting `ICEBERG_STS_DURATION_SECONDS=900` shortens the test to about 15 min. Watch the flight
  logs for `credential renewal: true`.
- When flight forwards a **user's** token (`ICEBERG_SERVICE_TOKEN` unset), the user receives
  STS credentials and the renewal above covers them. Live, the `flight-rust-catalog` secret is
  present.

## 6. Verification (switch on)

Run this inside the api pod as a JWT test user (claude@). Only print booleans and error codes,
never credentials:

```python
# loadTable via the REST API as claude@ → resp["config"]
cfg = resp["config"]
assert "s3.session-token" in cfg and "s3.session-token-expires-at-ms" in cfg
# boto3 s3 client with the vended creds (path-style):
#  list_objects_v2(Bucket=b, Prefix=<prefix>/metadata/)  → allowed
#  head_object(<metadata-location>)                      → allowed
#  list_objects_v2(Bucket=b)                              → AccessDenied
#  put_object(Bucket=b, Key=<prefix>/probe)               → AccessDenied (read mode)
#  list_objects_v2(Bucket=<other tier bucket>)            → AccessDenied
```

Also check:
- `curl -s localhost:8000/metrics | grep catalyst_iceberg_` should show `sts_mint_total{outcome="ok"}`
  rising and `credential_vend_total{outcome="static_exempt"}` for flight.
- DataFusion queries (`query_sql_datafusion`, Query page) keep working.
- `/credentials` returns one `storage-credentials` entry whose prefix is the table location.
- Failure drill (optional): point `ICEBERG_STS_ENDPOINT` at an unroutable address
  on a canary pod and expect loadTable 503 as a JWT user, while flight (exempt) keeps working.

## 7. Rollback

| Scope | Action |
|-------|--------|
| Behaviour | `sudo kubectl set env deployment/api -n catalyst ICEBERG_STS_ENABLED=false`. Static vending resumes on the next pod; flight rebuilds its providers once (expiring → static). |
| Kill outstanding STS creds | `mc admin user disable catalyst-admin catalyst-sts`. MinIO invalidates temp credentials whose parent is disabled. |
| Full removal | `mc admin user remove catalyst-admin catalyst-sts`; `mc admin policy remove catalyst-admin catalyst-sts-parent`; `kubectl delete secret catalyst-sts-minio -n catalyst` |
| Code | redeploy the previous api digest (`a31fe88` build) |

## 8. Residual risk and follow-ups

- Static bucket keys still exist and still go to exempt service accounts (flight until
  phase 2) and to internal pyiceberg. Rotate the bucket key after phase 2 so that keys vended
  before STS stop working.
- A credential cannot be revoked before it expires except by disabling `catalyst-sts`, which
  revokes all of them. Keep the duration short.
- Tables whose `write.data.path` / `write.metadata.path` point outside their location are not
  covered: reads of those files return 403 under STS.
- Iceberg-Java clients could auto-refresh through `client.refresh-credentials-endpoint`, which
  is not advertised yet. pyiceberg does not refresh; clients reload the table.
- The cache is per api replica (replicas=1 today), so each replica mints its own credentials.
