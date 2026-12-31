# Database backups

CronJob `db-backup` (`k8s/data/db-backup/`) runs every night at 02:40 UTC and backs up:

| File | From |
|---|---|
| `iceberg_catalog.dump`, `forgejo.dump`, `catalog-roles.sql` | `postgres` |
| `supabase.dump`, `app-roles.sql` | `supabase-db` |
| `iceberg-table-count.txt` | rows in `iceberg_tables` at the time, to check a restore |

Each file is encrypted and stored in S3 under `<bucket>/catalyst/<UTC time>/`, then read back and
compared. `manifest.json` is written last: a set without it is not complete. Sets older than 30 days
are deleted, but never the 7 newest.

**Not covered:** the table files in S3, Forgejo's repositories (volume `gitea-shared-storage`), and
changes since the last backup, so up to a day. A restored catalog points at table files as they were:
a table changed since then goes back to its older version, and cannot be read if cleanup has already
deleted that version's files.

**Alerts:** `DatabaseBackupStale` (no success for 26 hours) and `DatabaseBackupMissing`.
They are evaluated by the shared monitoring stack and sent by email, like every warning and
critical alert labelled `namespace="catalyst"`. The route is
`deploy/catalyst/templates/observability/shared-alert-email.yaml` (values
`observability.shared.email`); on the cluster it is the AlertmanagerConfig `catalyst`, with the
mail password in the Secret `catalyst-alert-email`. An alert rule that aggregates must set
`namespace: catalyst` itself, or it reaches nobody.

## Set up

1. Create a bucket for these backups only, and an S3 user that can use that bucket only. Do not reuse
   Catalyst's own S3 key: whoever holds it could then delete the backups too.
2. Make a passphrase of 32 characters or more. **Keep a copy outside the cluster.** Without it the
   backups cannot be opened, and the copy in the cluster is lost with the cluster.
3. Create the Secret on compute1, from a file so the values stay out of the shell history:

   ```bash
   # backup.env: BACKUP_S3_ENDPOINT, BACKUP_S3_BUCKET, BACKUP_S3_ACCESS_KEY,
   #             BACKUP_S3_SECRET_KEY, BACKUP_PASSPHRASE   (one NAME=value a line, no quotes)
   sudo kubectl create secret generic db-backup -n catalyst --from-env-file=backup.env && shred -u backup.env
   ```
4. `sudo kubectl apply -k k8s/data/db-backup`, then run it once:

   ```bash
   sudo kubectl create job -n catalyst --from=cronjob/db-backup db-backup-first
   sudo kubectl logs -n catalyst -f job/db-backup-first -c store
   ```

A super admin can also start it, and see its recent runs, under **Configurations > Databases** in the
console. The API holds neither the key of the backup store nor the passphrase.

## Get a backup

Anywhere with Python, `boto3`, `cryptography` and the values of the Secret in the environment:

```bash
mkdir -m 700 restore
python k8s/data/db-backup/backup.py list
WORK_DIR=restore python k8s/data/db-backup/backup.py fetch latest    # or the name of a set
```

Without the script, download a file and open it with openssl:

```bash
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:BACKUP_PASSPHRASE -in forgejo.dump.enc -out forgejo.dump
```

## Try a restore

Do this after changing the job, and now and then. It touches nothing live:

```bash
docker run -d --name restore-test -e POSTGRES_USER=catalyst -e POSTGRES_DB=iceberg_catalog \
  -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine
docker exec -i restore-test psql -U catalyst -d postgres < restore/catalog-roles.sql      # "catalyst" already exists: expected
docker exec -i restore-test pg_restore -U catalyst -d iceberg_catalog --exit-on-error < restore/iceberg_catalog.dump
docker exec -i restore-test pg_restore -U catalyst -d postgres --create --exit-on-error < restore/forgejo.dump
docker exec restore-test psql -U catalyst -d iceberg_catalog -Atc 'SELECT count(*) FROM iceberg_tables'
cat restore/iceberg-table-count.txt      # the same number
docker rm -f restore-test
```

For the application database use `postgres:15-alpine`, user and database `supabase`, and the files
`app-roles.sql` and `supabase.dump`.

## Restore for real

This replaces live data. Agree on it first, and take a fresh backup if the server still answers.

1. Scale down what writes to the database (`api`, `scheduler-worker`, `compute`, `duckdb-query`,
   `serving`; `forgejo` for its own database; `supabase-auth` for the application database).
2. Restore into a **new** database next to the old one, with the commands above through
   `kubectl exec -i`. Check it, then rename the two. Keep the old one until everything works.
3. `catalog-roles.sql` and `app-roles.sql` set the roles' passwords to those of that night. If one was
   changed since, set it again (`k3sdocs/operations.md`, Secret Rotation).
4. For the catalog server, run `scripts/db/catalog-roles.sh` once the restored database has its final
   name. A dump does not carry the database's owner or who may connect to it.
5. Scale back up and read a table.
