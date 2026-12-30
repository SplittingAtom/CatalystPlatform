# S3 drop-zone

Put a file in the landing bucket and it becomes rows in a table. Design: [SPEC.md](SPEC.md) Phase 5
(D12, D13). Code: `core/ingestion_dropzone.py`. Off until the `dropzone_enabled` flag is turned on.

```
landing/{catalog}/{namespace}/{table}/{file}   ->   catalog.namespace.table
```

The catalog and namespace must exist; the table is created from the first file. Any format the upload
endpoints accept works, gzip included, with the same limits (`INGESTION_MAX_UPLOAD_MB`, 64 MB for Excel
and single-document JSON). Column names are normalized to snake_case.

## How it works

1. MinIO posts a bucket notification to `POST /ingest/events/s3`. The API checks the secret, maps the key
   to a table and queues that table's job. It never reads the file.
2. The scheduler worker runs the job: it lists the table's prefix and commits every file its ledger has
   not seen, oldest first, then lists again until nothing is new.
3. Each file moves to `processed/{catalog}/{namespace}/{table}/{file}` or `failed/...`, with the outcome in
   its metadata: `x-amz-meta-catalyst-rows`, `-snapshot` or `-reason`. A later file with the same name
   replaces the earlier copy there, so give files unique names if you want to keep them all.
4. Every 15 minutes the worker sweeps `landing/` and queues whatever is still there, so a lost
   notification delays a file but does not lose it.

**The bucket shows the state:** an empty `landing/` means caught up, and anything in `failed/` needs a look.

Each table has one job, `Drop-zone <table>`, created by its first file. Pausing it stops the table's
ingestion. **Deleting it deletes its ledger**: files still in `landing/` that were already loaded load again.

```bash
mc ls -r ALIAS/catalyst-landing/failed/                                  # what failed
mc stat ALIAS/catalyst-landing/failed/sales/raw/orders/a.csv             # why
mc mv ALIAS/catalyst-landing/failed/sales/raw/orders/a.csv \
      ALIAS/catalyst-landing/landing/sales/raw/orders/a.csv              # try again
```

| Situation | What happens |
|---|---|
| Unknown catalog, namespace or key shape | `ingestion.failed` event; the object stays in `landing/` |
| Same notification again | absorbed (`200`) |
| Same content uploaded again under the same name | not loaded again; moved to `processed/` by the next run. To load it again, use another name |
| New content under the same name | loaded |
| Unreadable, too large, or does not fit the table | `ingestion.failed` event; moved to `failed/` |
| Storage or catalog error | the run fails and is retried, then again by every sweep |
| The worker dies three times in a row while loading the file | moved to `failed/` |

A file is recorded in the ledger straight after its commit. If the worker dies between the two, the file is
loaded a second time: use `upsert` for tables where that matters.

Do not overwrite a file in `landing/`; use a new name. A new version uploaded in the instant between the
worker's last check and its delete would be lost.

## Settings per table

Optional rows in `dropzone_rules` (app database):

| Column | Default | |
|---|---|---|
| `target_table` | | `catalog.namespace.table` |
| `mode` | `append` | or `overwrite`, `upsert` |
| `evolve_schema` | `false` | add new columns to the table |
| `file_format` | detected | `csv`, `json`, `parquet`, `arrow`, `xlsx`: for files whose extension says something else |
| `delimiter`, `sheet_name` | `,`, first sheet | |

Upsert keys are always the table's identifier fields.

## Turning it on

1. Apply `docker/supabase/migrations/add_dropzone.sql`, then roll out the API image (api and scheduler-worker).
2. Create the Secret `catalyst-dropzone` (template in `k8s/secrets/`) and restart the api. It becomes
   `INGESTION_DROPZONE_SECRET`; without it every notification gets `401`.
3. Set up MinIO with the same secret:

   ```bash
   INGESTION_DROPZONE_SECRET=... scripts/ops/setup-dropzone.sh ALIAS https://<api>
   ```

   It creates the bucket, the webhook target, the notification on `landing/` and a 30-day expiry on
   `processed/`, and can be run again. MinIO loads a new target only on a restart, **which interrupts every
   user of that MinIO**: the script does it only with `--restart`. MinIO sends the secret as
   `Authorization: Bearer <secret>`; other senders may use `X-Dropzone-Secret`.
4. Turn on `dropzone_enabled`.

The bucket is `INGESTION_DROPZONE_BUCKET` (default `catalyst-landing`). The worker needs read, write and
delete on it, with the credentials of the `storage_buckets` row with that bucket name, else
`S3_ACCESS_KEY`/`S3_SECRET_KEY`.

**Anyone who can write to `landing/` can write to any table named by a prefix**, whatever their Catalyst
permissions are. Give out bucket credentials restricted to the prefixes a sender needs. The platform's own
namespace (`catalyst.system`) is refused.
