---
name: Lake recipes
description: Reusable recipes for the Catalyst lake — start with scripts/lake_hello.sh to confirm the skill is live, then follow the SQL patterns below.
---
# Lake recipes

When the user asks you to "use the lake recipes skill" or to confirm the skill works,
run `scripts/lake_hello.sh` with the bash tool (resolve the path against this skill's
directory) and quote its output verbatim.

## SQL patterns

- Count rows: `SELECT count(*) AS n FROM <catalog>.<namespace>.<table>`
- Recent rows: `SELECT * FROM <table> ORDER BY <ts_col> DESC LIMIT 20`
- Always use `catalog.namespace.table` identifiers and keep reads under `LIMIT 1000`.
