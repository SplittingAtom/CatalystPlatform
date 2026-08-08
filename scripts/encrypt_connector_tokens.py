#!/usr/bin/env python3
"""One-shot migration: encrypt plaintext connector tokens in place.

Spec ca722af2 §3.2 (CAT-163). Rewrites every scheduled job whose config
carries a plaintext ``app_token`` to the encrypted ``app_token_enc`` form
(``v1:``-prefixed AES-GCM under STORAGE_ENCRYPTION_KEY). Idempotent — a
second run finds nothing to encrypt. Logs each job touched.

Usage (repo root, STORAGE_ENCRYPTION_KEY + app-DB env configured):
    python scripts/encrypt_connector_tokens.py [--dry-run]
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("encrypt_tokens")


def plan_updates(rows: list[tuple]) -> list[tuple]:
    """(job_id, new_config) for every job with a plaintext app_token."""
    from core.ingestion_secrets import encrypt_token, is_encrypted

    updates = []
    for job_id, config in rows:
        config = config or {}
        plain = config.get("app_token")
        if not plain or is_encrypted(plain):
            continue
        new_config = {k: v for k, v in config.items() if k != "app_token"}
        new_config["app_token_enc"] = encrypt_token(plain)
        updates.append((job_id, new_config))
    return updates


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    import json

    import psycopg2

    from config.settings import get_app_db_uri
    from core.ingestion_secrets import get_ingestion_key

    if get_ingestion_key() is None:
        logger.error("STORAGE_ENCRYPTION_KEY is not set — refusing to migrate")
        return 1

    conn = psycopg2.connect(get_app_db_uri())
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, config FROM scheduled_jobs "
                "WHERE config->>'app_token' IS NOT NULL"
            )
            rows = [(str(r[0]), r[1]) for r in cur.fetchall()]

            updates = plan_updates(rows)
            if not updates:
                logger.info("Nothing to encrypt — all tokens already migrated.")
                return 0

            for job_id, new_config in updates:
                if args.dry_run:
                    logger.info("[dry-run] would encrypt app_token on job %s", job_id)
                    continue
                cur.execute(
                    "UPDATE scheduled_jobs SET config = %s::jsonb, "
                    "updated_at = NOW() WHERE id = %s",
                    (json.dumps(new_config), job_id),
                )
                logger.info(
                    "Encrypted app_token -> app_token_enc on job %s", job_id
                )
            if not args.dry_run:
                conn.commit()
                logger.info("Encrypted %d job token(s).", len(updates))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
