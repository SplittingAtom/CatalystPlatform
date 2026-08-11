#!/usr/bin/env python3
"""One-time D4 migration: stamp explicit write_mode into scheduled jobs.

Spec ca722af2 §0.5 (CAT-156). The scheduler executor historically fell back
to write_mode='overwrite' when a job config had no explicit mode. That
fallback is deleted; this script stamps the resolved effective mode
('overwrite') into every table-writing job that lacks one, logging each job
touched — an audit trail of who relied on the implicit default.

Bit-identical behavior: only jobs that would have hit the fallback are
touched, and they get exactly the value the fallback would have used.

Idempotent — a second run finds nothing to stamp.

Usage (from repo root, .env or env vars supplying the app DB):
    python scripts/stamp_scheduled_job_write_mode.py [--dry-run]
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("stamp_write_mode")

# Table-writing jobs: every ingestion job, and query jobs with a target_table.
SELECT_SQL = """
    SELECT id, name, job_type
    FROM scheduled_jobs
    WHERE config->>'write_mode' IS NULL
      AND (
            job_type = 'ingestion'
         OR (job_type = 'query' AND COALESCE(config->>'target_table', '') <> '')
      )
    ORDER BY created_at
"""

STAMP_SQL = """
    UPDATE scheduled_jobs
    SET config = jsonb_set(config, '{write_mode}', '"overwrite"'::jsonb),
        updated_at = NOW()
    WHERE id = %s AND config->>'write_mode' IS NULL
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true", help="List jobs without stamping"
    )
    args = parser.parse_args()

    import psycopg2
    from psycopg2.extras import RealDictCursor

    from config.settings import get_app_db_uri

    conn_string = get_app_db_uri()
    if not conn_string:
        logger.error("App DB URI not configured (get_app_db_uri returned empty)")
        return 1

    conn = psycopg2.connect(conn_string)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(SELECT_SQL)
            jobs = cur.fetchall()

            if not jobs:
                logger.info(
                    "No jobs need stamping — every table-writing job already "
                    "carries an explicit write_mode."
                )
                return 0

            for job in jobs:
                if args.dry_run:
                    logger.info(
                        "[dry-run] would stamp write_mode='overwrite' on "
                        "job %s (%s, type=%s)",
                        job["id"], job["name"], job["job_type"],
                    )
                    continue
                cur.execute(STAMP_SQL, (str(job["id"]),))
                logger.info(
                    "Stamped write_mode='overwrite' on job %s (%s, type=%s) — "
                    "this job relied on the implicit executor default (D4)",
                    job["id"], job["name"], job["job_type"],
                )

            if not args.dry_run:
                conn.commit()
                logger.info("Stamped %d job(s).", len(jobs))
            else:
                logger.info("[dry-run] %d job(s) would be stamped.", len(jobs))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
