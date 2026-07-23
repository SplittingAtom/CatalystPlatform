# Demo 1 — Auto-Profiler (spec 027664d7)

**Catalyst ingestion → event → Reaction → agent action**, left running as a
sustained load generator.

- **Generator** (`cronjob.yaml`): every 10 min a k8s CronJob creates a new
  Iceberg table `demo.sensors_raw.batch_<epoch>` and ingests a seeded single
  JSON file (`sensors-seed.ndjson`, 50 rows) → fires `table.created` +
  `ingestion.completed`. Runs on the platform (survives context clears).
- **Reaction** `Auto-Profiler-D1` (`reaction.json`): armed on
  `events:ingestion` / `ingestion.completed`, `subject_glob demo.sensors_raw.*`.
  On each batch it wakes a **headless opencode agent** to profile the table
  (columns, row count, site/value ranges) via MCP.
- **Guardrails (armed BEFORE the generator):** dedupe by table id (one profile
  per batch), `max_concurrency 2`, `rate_limit 6/min`, budget 3M tokens / 180
  min with `dead_man` (auto-disarm on runaway). Global ceiling
  `COMPUTE_MAX_AGENT_RUNTIMES=5`.

## Deploy / reproduce

```bash
# on compute1 (has kubectl). SA key + admin JWT are NOT in git.
export DEMO1_API_KEY="$(kubectl get secret demo1-generator-key -n catalyst -o jsonpath='{.data.API_KEY}' | base64 -d)"  # or a fresh Data-Engineer SA key
export ADMIN_JWT="<admin bearer>"                # mint via the demo/admin account
export REACTION_API="https://foundry.atom.splittingatom.io/bff"   # BFF (cluster DNS compute:8000 is NOT reachable from the host)
KUBECTL="sudo kubectl" ./apply.sh                # arms the Reaction (guardrails first), then starts the CronJob
```

## Health checks

```bash
kubectl get cronjob demo1-sensors-generator -n catalyst           # SCHEDULE */10, LAST SCHEDULE recent
curl -s $REACTION_API/reactions -H "Authorization: Bearer $JWT" | grep -o 'Auto-Profiler-D1'   # armed
# agents it spawned:
kubectl exec -n catalyst supabase-db-0 -- psql -U supabase -d supabase -c \
  "SELECT slug, agent_state FROM compute.compute_workspaces WHERE agent_reaction_id='<rid>' ORDER BY created_at DESC LIMIT 5"
```

## Teardown (end of soak only — generators are normally left running)

```bash
kubectl delete cronjob demo1-sensors-generator -n catalyst
curl -X POST $REACTION_API/reactions/<rid>/disarm -H "Authorization: Bearer $JWT"
```
