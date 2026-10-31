# Event-driven demos — DECOMMISSIONED 2026-10-31

The three living-soak demos (Auto-Profiler, PII Sentinel, Event-Driven Cascade)
were **removed from the cluster on 2026-10-31**: CronJobs, generator Secrets,
seed ConfigMaps, the seven demo Reactions, the two demo service accounts, the
`demo` catalog (2,097 `batch_*` tables across `demo.sensors_raw` /
`demo.orders_raw` / `demo.pii_raw` / `demo.pii_sentinel` / `demo.orders_insights`)
and ~27 GB of their S3 files.

Why: the generators had been creating one Iceberg table per 10-minute batch
since July 2026. The catalog-metrics daemon loads every table each sweep, so
2,000+ dead demo tables dominated background catalog/S3 load on the API.

These manifests stay in git as the worked examples referenced by
[docs/building-event-driven-agents.md](../../docs/building-event-driven-agents.md).
If you redeploy one, give the generator a bounded lifetime (or reuse one table)
so it cannot accumulate thousands of tables again.
