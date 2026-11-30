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
routes or for callers holding `catalog:write`, and expire (default 1 h). The switch is **off by default**. While it is off the api
behaves exactly as before, apart from the new `/credentials` endpoint, which answers 501.

> **Owner-gated.** Nothing in this runbook has been run. The MinIO steps (section 2) need the
> MinIO admin credentials and change IAM on 192.168.1.5. Run them only with the owner's
> approval.

## 1. Design

| Item | Behaviour |
|------|-----------|
| Switch | env `ICEBERG_STS_ENABLED` (api deployment), read once at startup |
| Signer | a dedicated MinIO user `catalyst-sts` (Secret `catalyst-sts-minio`). The bucket keys **cannot** sign: AssumeRole with them answered `AccessDenied` (probe below). |
| Session policy | `s3:GetObject` on `<bucket>/<table-prefix>/*`; `s3:ListBucket` on the bucket with condition `s3:prefix` in `[<prefix>/, <prefix>/*]` (no bare `<prefix>`: it would list sibling `<prefix>_other/` key names). Write mode adds `s3:PutObject`, `s3:DeleteObject`, `s3:AbortMultipartUpload`, `s3:ListMultipartUploadParts` on the same prefix. If the metadata file sits outside the location (registered tables), its directory is added **read-only**. A location at the bucket root, or one containing `* ? $` or `..`, is refused: the call fails closed and nothing is minted. |
| Effective rights | the intersection of the `catalyst-sts` user's policy and the session policy |
| Access mode | **write** on create/register/commit, and on loadTable / `/credentials` for callers holding `catalog:write` (appenders load, write data files, then commit; they may commit anyway, so this grants nothing new). **read** for everyone else and for scan planning. |
| Scope source | the catalog's **stored** location for the table. If the response metadata names a different location the call fails closed. |
| Duration | `ICEBERG_STS_DURATION_SECONDS` (1800–43200, default 3600). Values 900–1799 are raised to 1800 with a warning; anything else invalid falls back to 3600. |
| Cache | in-process, per (STS endpoint, signer, table scope, mode). Credentials are re-minted when less than max(900 s, duration/4) of their life is left, so every vended credential has at least 15 min left. That is more than flight's 10 min renewal window plus its re-check interval, so a renewing flight always gets newer credentials. A single scan longer than about 10 min can still outlive the credentials it started with. At most 1024 entries. |
| Response | `config` and spec `storage-credentials: [{"prefix": "s3://bucket/prefix", "config": {...}}]` carry `s3.access-key-id`, `s3.secret-access-key`, `s3.session-token`, `s3.session-token-expires-at-ms`. Scan-plan responses (which had a raw config in `storage-credentials`) switch to the spec shape. |
| Refresh | `GET /v1/{prefix}/namespaces/{ns}/tables/{t}/credentials` (spec loadCredentials) returns credentials with the same caller gate and access mode as loadTable. It answers 501 while the switch is off. |
| Who gets static keys | service accounts whose **id** is in `ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS` (comma-separated UUIDs). Names are not used: user admins can create or rename an account to any name. The principal must be a real service account on an auth-enabled deployment; with auth disabled nobody is exempt. The manifest lists `flight-rust-catalog` = `a947cfa9-dc92-4148-9de4-89c8dcabbe61` (live `service_accounts` row, 2026-11-29). The old name-based `ICEBERG_STS_STATIC_SERVICE_ACCOUNTS` is ignored (a warning is logged if it is set). |
| Stripping | with the switch on, every credential key in `config` and `storage-credentials` is removed before the minted entry is added, so no static key can pass through a response shape the code did not expect. |
| Location rules | see section 1a. |
| Gate | unchanged. STS applies only *after* `may_receive_storage_credentials` allowed the caller. Personal keys, and users who fail the gate or have a Shield restriction, still get metadata only. |
| Failure | there is **never a static fallback**. Read routes (loadTable, plan, credentials) answer **503 `ServiceUnavailableException`**. Write routes (create/register/commit) have already applied the change, so they answer 200 with **metadata only**; this stops the client retrying a commit that succeeded. Logs carry the table URI, the mode and the exception class/code, never key material. |
| Metrics | `catalyst_iceberg_sts_mint_total{outcome=ok\|error}`, `catalyst_iceberg_credential_vend_total{outcome=sts\|static_exempt\|failed, mode=read\|write}` |
| Internal reads | pyiceberg inside the api, the scheduler-worker and the native catalog keep their own static settings and are not affected |

Code: `core/sts_session_policy.py` (policy, pure), `core/sts_credentials.py` (settings,
boto3 client, cache), `api/iceberg_sts_vending.py` (response rewrite, exemptions, metric),
`api/routes/iceberg_rest.py` (`vend_storage_credentials`, `/credentials`). Rust Flight:
`rust-flight/src/query/refreshing_table.rs` + `executor.rs` (credential-expiry renewal).

### 1a. Location rules for REST writers (H1)

The scope comes from the table location, and a `catalog:write` caller controls that value
on create, register and commit. Without rules, a caller could create a table at the warehouse
root or inside another table, register a live table's metadata file, or `set-location` onto
another table, and then receive write credentials there (or purge-drop someone else's files).
The adapter (`core/iceberg_location_guard.py`, `core/iceberg_rest_adapter.py`) enforces:

| Rule | When |
|------|------|
| A new table's effective location (client `location`, or the default including a namespace `location` property) is not the tier warehouse root or an ancestor of it | always |
| It does not equal, contain or sit inside any registered table's location (compared at a `/` boundary; `s3a`/`s3n` count as `s3`) | always |
| register: the location declared in the metadata file is inside the tier warehouse and passes the two rules above; the metadata file is not inside another table | always |
| create: `write.data.path`, `write.metadata.path`, `write.object-storage.path`, `write.folder-storage.path` properties stay inside the table location | always |
| commit and commit-transaction: `set-location` to a different place is rejected (a no-op to the same location is allowed); `write.*.path` updates must stay inside the table location | always |
| A new location must be canonical `<warehouse>/<namespace>/<table>` or below it | only with `ICEBERG_STS_ENABLED` |

Violations answer **400 `BadRequestException`**. The message never names the other table.

Why most rules are always on: a read-only check of the live catalog DB (2026-11-29) found all
284 tables at the canonical `<bucket>/warehouse/<ns>/<table>`, none overlapping, none at a
warehouse root, and no namespace `location` property, so no live table violates them. The
rules also close a non-STS hazard (two tables sharing a directory, so a purge of one deletes
the other's files). The canonical rule is tied to the switch because without STS a caller
already gets bucket-wide keys and a custom, non-overlapping location harms nothing.

The rules apply only to the external REST surface. Internal writers (ingestion, CTAS,
feature store, bucket adoption in `api/routes/storage.py`, see `docs/iceberg-table-discovery.md`)
call PyIceberg directly and are not affected, so adopting tables at arbitrary locations
still works through the Storage page.

Behaviour changes for REST clients:
- Recreating a renamed table's old name with the default location now fails, because the
  renamed table still owns that directory. Pass a different `location` (STS off) or pick
  another name.
- With STS on, `register` of a table that lives at a non-canonical path is refused; adopt it
  through the Storage page instead.
- `set-location` commits are refused.

Overlap checks read every table's metadata location with one catalog-DB query. Tables whose
metadata is not in `<location>/metadata/` are loaded so their real location counts; if one
cannot be loaded the create/register fails closed ("cannot verify ...").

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

Run these from a machine that has `mc` and the MinIO admin credentials. Keep secrets out of
shell history **and out of argv** (a variable expanded on the command line is visible in `ps`):
let `mc` prompt for them.

```bash
# omit the keys: mc prompts for the access key and secret key
mc alias set catalyst-admin http://192.168.1.5:9000

# Parent policy: the most any vended credential may ever do (session policies only narrow).
# Narrowed to the warehouse prefix: every storage_buckets row has warehouse_prefix
# "warehouse" and all 284 live tables (and their metadata) sit under <bucket>/warehouse/
# (read-only check 2026-11-29). The REST rules (section 1a) keep new tables there too.
# Tables live in data, catalystbronze, catalystsilver and sandbox; catalyst has none yet
# but is the gold tier bucket, so it stays.
umask 077
cat > /tmp/catalyst-sts-parent.json <<'EOF'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                 "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
      "Resource": ["arn:aws:s3:::catalyst/warehouse/*", "arn:aws:s3:::data/warehouse/*",
                   "arn:aws:s3:::catalystsilver/warehouse/*",
                   "arn:aws:s3:::catalystbronze/warehouse/*",
                   "arn:aws:s3:::sandbox/warehouse/*"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": ["arn:aws:s3:::catalyst", "arn:aws:s3:::data",
                   "arn:aws:s3:::catalystsilver", "arn:aws:s3:::catalystbronze",
                   "arn:aws:s3:::sandbox"],
      "Condition": {"StringLike": {"s3:prefix": ["warehouse/", "warehouse/*"]}}
    }
  ]
}
EOF
mc admin policy create catalyst-admin catalyst-sts-parent /tmp/catalyst-sts-parent.json
rm -f /tmp/catalyst-sts-parent.json

# Dedicated signer user (a regular user, NOT a service account / access key).
# Keep the secret out of argv / ps: generate it into a 0600 file, let mc PROMPT for it
# (omit the secret argument) and paste it from the file in a private terminal. The same
# file feeds the k8s secret in section 3 via --from-file, and is then shredded.
openssl rand -base64 36 | tr -d '/+=\n' | cut -c1-40 > ~/catalyst-sts.secret   # umask 077 -> 0600
mc admin user add catalyst-admin catalyst-sts        # prompts for the secret key
mc admin policy attach catalyst-admin catalyst-sts-parent --user catalyst-sts
mc admin user info catalyst-admin catalyst-sts     # status: enabled, policy: catalyst-sts-parent
```

If your `mc` does not prompt when the secret is omitted, create the user from the MinIO
Console (Identity, Users) instead of passing the secret on the command line.

If a bucket is added to `storage_buckets` later (or a bucket's `warehouse_prefix` changes),
add `<bucket>/<warehouse_prefix>/*` and its ListBucket prefix to `catalyst-sts-parent` as well.
Until you do, minting for tables in that bucket returns credentials that MinIO denies.

## 3. Kubernetes secret

```bash
# on compute1: copy ~/catalyst-sts.secret over (scp, mode 0600), then build the secret from
# the file so the value never appears in argv (--from-literal would put it in ps output)
sudo kubectl create secret generic catalyst-sts-minio -n catalyst \
  --from-literal=access-key=catalyst-sts \
  --from-file=secret-key="$HOME/catalyst-sts.secret"
shred -u ~/catalyst-sts.secret      # here and on the admin host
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
- **Phased rollout:** keep flight-rust-catalog's id in `ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS`
  (the manifest default) when you first enable STS. Once the flight image with renewal is
  deployed, drop it (`kubectl set env deployment/api ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS=`).
  Then run DataFusion queries on the same table across more than one credential lifetime.
  Setting `ICEBERG_STS_DURATION_SECONDS=1800` (the minimum) shortens the test to about 30 min.
  Watch the flight logs for `credential renewal: true`.
- If flight-rust-catalog's key is rotated the id stays the same. If the account is deleted and
  recreated, update the id in the manifest.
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
#  list_objects_v2(Bucket=b, Prefix=<prefix>)  (no slash)  → AccessDenied (L1)
#  list_objects_v2(Bucket=<other tier bucket>)            → AccessDenied
```

Write scope on load (M4). As a user or service account with `catalog:write` (never on a
production table: use a scratch table in a sandbox namespace):

```python
# loadTable → vended creds → put_object(<prefix>/data/probe) → allowed; delete it again
# the same as a catalog:read-only user → put_object → AccessDenied
# pyiceberg end-to-end: load_table(...).append(small_arrow_table) succeeds (data-file PUTs
# happen before the commit, so this fails if load vended read scope)
```

Location rules (section 1a), as a `catalog:write` caller:
- create with `location` = the warehouse root, or inside an existing table → 400
- register with an existing table's current `metadata-location` → 400
- commit with `{"action": "set-location", ...}` to another path → 400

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
  covered: reads of those files return 403 under STS. New ones can no longer be created through
  REST (section 1a); internal writers do not set these properties.
- Live tables are trusted as they are: the scope check compares against the catalog's stored
  location and does not re-run the overlap check on every load. The 2026-11-29 check found no
  overlapping or root-level table. Re-run it after bulk adoptions (SELECT-only query on
  `iceberg_tables.metadata_location`, comparing each table's directory at a `/` boundary).
- Iceberg-Java clients could auto-refresh through `client.refresh-credentials-endpoint`, which
  is not advertised yet. pyiceberg does not refresh; clients reload the table.
- The cache is per api replica (replicas=1 today), so each replica mints its own credentials.
