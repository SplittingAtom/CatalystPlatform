"""List model files in the artifact bucket that no model row accounts for.

READ-ONLY: it lists the bucket and reads ``serving.models``; it deletes
nothing and creates nothing. Deletions before CAT-405 removed a model's rows
but left its files, so their prefixes show up here.

Run it where the serving service's environment is present, for example::

    sudo kubectl exec deployment/serving -n catalyst -- \\
        python -m services.serving.orphan_artifacts

Output: one line per leftover prefix (``workspace/project/model/``) with its
object count and size, then a total. Exit status 0 whether or not anything
is found. A file being uploaded right now belongs to a model that exists, so
it is not reported.
"""

from __future__ import annotations

from typing import Iterable


def orphan_prefixes(
    keys: Iterable[tuple[str, int]], models: Iterable[tuple[str, str, str]],
) -> dict[str, tuple[int, int]]:
    """``{prefix: (objects, bytes)}`` for every key whose
    ``workspace/project/model/`` prefix matches no model. Keys that do not
    have that shape are grouped under themselves."""
    known = {f"{w}/{p}/{s}/" for w, p, s in models}
    out: dict[str, tuple[int, int]] = {}
    for key, size in keys:
        parts = key.split("/")
        prefix = "/".join(parts[:3]) + "/" if len(parts) > 3 else key
        if prefix in known:
            continue
        count, total = out.get(prefix, (0, 0))
        out[prefix] = (count + 1, total + size)
    return out


def main() -> int:
    import psycopg2

    from config.settings import get_app_db_uri
    from services.serving.artifacts import ArtifactStore
    from services.serving.config import config_from_env

    cfg = config_from_env()
    store = ArtifactStore(
        endpoint=cfg.s3_endpoint, access_key=cfg.s3_access_key,
        secret_key=cfg.s3_secret_key, region=cfg.s3_region,
        bucket=cfg.artifact_bucket, create_bucket=False)
    conn = psycopg2.connect(get_app_db_uri())
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute("SELECT workspace, project, slug FROM serving.models")
            models = cur.fetchall()
    finally:
        conn.close()
    orphans = orphan_prefixes(store.list_keys(""), models)
    for prefix in sorted(orphans):
        count, size = orphans[prefix]
        print(f"{prefix}\t{count} object(s)\t{size} bytes")
    print(f"{len(orphans)} leftover prefix(es), "
          f"{sum(c for c, _ in orphans.values())} object(s), "
          f"{sum(s for _, s in orphans.values())} bytes "
          f"in bucket {cfg.artifact_bucket}; {len(models)} model(s) registered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
