"""Seed stored Dockerfiles so every Container is editable (WS spec bff58c60).

Two idempotent backfills, run at compute-service startup:

1. Builtin runtimes get their Dockerfile from the repo's
   ``docker/compute-runtimes/<slug>/Dockerfile`` (shipped in the image).
   Only rows where ``dockerfile IS NULL`` are touched — admin edits are
   never overwritten, and re-runs are no-ops.
2. Imported runtimes created before the persist fix get their synthesized
   ``FROM <source_image>`` line backfilled from ``source_image``.
"""

from __future__ import annotations

import logging
from pathlib import Path

from core.compute.admin_repository import ComputeAdminRepository

logger = logging.getLogger(__name__)

# Containers that share one image directory: several opencode Containers are
# built from the single docker/compute-runtimes/opencode/ Dockerfile.
SLUG_TO_DIR: dict[str, str] = {
    "opencode-agent": "opencode",
    "opencode-tui": "opencode",
    "opencode-web": "opencode",
    "catalyst-mlserver": "mlserver",
}

DEFAULT_RUNTIMES_DIR = Path(__file__).resolve().parents[2] / "docker" / "compute-runtimes"


def seed_builtin_dockerfiles(
    repo: ComputeAdminRepository,
    runtimes_dir: Path = DEFAULT_RUNTIMES_DIR,
) -> dict[str, int]:
    """Backfill missing Dockerfiles. Returns counts for logging/tests.

    Never raises on a missing source file — a builtin without a shipped
    Dockerfile simply stays NULL (the UI shows a paste hint for those).
    """
    seeded = 0
    skipped = 0
    missing = 0

    for runtime in repo.list_runtimes():
        if runtime.source_type.value != "builtin":
            continue
        if runtime.has_dockerfile:
            skipped += 1
            continue
        dir_name = SLUG_TO_DIR.get(runtime.slug, runtime.slug)
        dockerfile_path = runtimes_dir / dir_name / "Dockerfile"
        if not dockerfile_path.is_file():
            missing += 1
            logger.warning(
                "No shipped Dockerfile for builtin runtime '%s' (looked in %s)",
                runtime.slug, dockerfile_path,
            )
            continue
        try:
            content = dockerfile_path.read_text(encoding="utf-8")
        except OSError as e:
            missing += 1
            logger.warning("Could not read %s: %s", dockerfile_path, e)
            continue
        repo.update_runtime_dockerfile(runtime.id, content)
        seeded += 1
        logger.info("Seeded Dockerfile for builtin runtime '%s' from %s",
                    runtime.slug, dockerfile_path)

    imported = backfill_imported_dockerfiles(repo)
    return {
        "seeded": seeded,
        "skipped": skipped,
        "missing": missing,
        "imported_backfilled": imported,
    }


def backfill_imported_dockerfiles(repo: ComputeAdminRepository) -> int:
    """Give pre-existing imported runtimes their FROM-line Dockerfile."""
    updated = 0
    for runtime in repo.list_runtimes():
        if runtime.source_type.value != "imported":
            continue
        if runtime.has_dockerfile or not runtime.source_image:
            continue
        repo.update_runtime_dockerfile(
            runtime.id, f"FROM {runtime.source_image}\n"
        )
        updated += 1
        logger.info("Backfilled Dockerfile for imported runtime '%s'", runtime.slug)
    return updated
