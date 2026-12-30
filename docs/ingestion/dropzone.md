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

Each table has one job, `Drop-zone <table>`, created by its first file. It also runs every hour, so a lost
notification delays a file of a known table but does not lose it. Pausing the job stops the table's
ingestion. **Deleting the job deletes its ledger**, and files still in `landing/` load again.

| Situation | What happens |
|---|---|
| Unknown catalog, namespace or key shape | `ingestion.failed` event; the object is not touched |
| Same notification again, or the same content uploaded again under the same name | absorbed (`200`) |
| New content under the same name | loaded |
| Unreadable, too large, or does not fit the table | `ingestion.failed` event, recorded as failed; tried again only when it is uploaded again |
| Storage or catalog error | the run fails and is retried, then again every hour |

A file is recorded in the ledger straight after its commit. If the worker dies between the two, the file is
loaded a second time: use `upsert` for tables where that matters.

Files are not yet moved to `processed/` or `failed/`, and a first file for a new table is not picked up if
its notification is lost. Both are CAT-168.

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
2. Create the bucket (`INGESTION_DROPZONE_BUCKET`, default `catalyst-landing`). The worker reads it with the
   credentials of the `storage_buckets` row with that bucket name, else `S3_ACCESS_KEY`/`S3_SECRET_KEY`.
3. Set `INGESTION_DROPZONE_SECRET` on the api. Without it every notification gets `401`.
4. In MinIO, add a webhook target for `https://<api>/ingest/events/s3` with the secret as its `auth_token`,
   and a notification on the bucket for `s3:ObjectCreated:*` under `landing/`. MinIO sends the token as
   `Authorization: Bearer <token>`; other senders may use `X-Dropzone-Secret`.
5. Turn on `dropzone_enabled`.

**Anyone who can write to `landing/` can write to any table named by a prefix**, whatever their Catalyst
permissions are. Give out bucket credentials restricted to the prefixes a sender needs. The platform's own
namespace (`catalyst.system`) is refused.
