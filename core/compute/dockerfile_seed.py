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

import base64
import gzip
import logging
import re
from pathlib import Path

from core.compute.admin_repository import ComputeAdminRepository
from core.compute.retired import is_retired_container

logger = logging.getLogger(__name__)

# Simple two-argument context COPY: `COPY <src> <dst>`. Flagged forms
# (--from stage copies don't read the context; --chown/--chmod are unused
# in our images) and multi-source forms pass through untouched.
_CONTEXT_COPY_RE = re.compile(r"^COPY\s+(?!--)(\S+)\s+(\S+)\s*$")

# Containers whose image directory is not named after their slug.
SLUG_TO_DIR: dict[str, str] = {
    "catalyst-mlserver": "mlserver",
}

DEFAULT_RUNTIMES_DIR = Path(__file__).resolve().parents[2] / "docker" / "compute-runtimes"

# Inlined payloads above this size are gzip-compressed before base64 when
# that saves at least GZIP_MIN_SAVING of the encoded bytes, keeping seeded
# Dockerfiles (admin API cap 128 KB) small as adapters grow. Small files stay
# plain so the common case is still readable.
GZIP_MIN_BYTES = 1024
GZIP_MIN_SAVING = 0.2


def _inline_run(payload: bytes, dst: str) -> str:
    """One self-contained ``RUN`` that recreates ``payload`` at ``dst``."""
    plain = base64.b64encode(payload).decode("ascii")
    if len(payload) >= GZIP_MIN_BYTES:
        packed = base64.b64encode(gzip.compress(payload, mtime=0)).decode("ascii")
        if len(packed) <= len(plain) * (1 - GZIP_MIN_SAVING):
            return f"RUN printf '%s' '{packed}' | base64 -d | gzip -dc > {dst}"
    return f"RUN printf '%s' '{plain}' | base64 -d > {dst}"


def inline_copy_instructions(dockerfile: str, context_dir: Path) -> str:
    """Rewrite context ``COPY`` lines into self-contained ``RUN`` writes.

    Kaniko builds receive a ConfigMap holding ONLY the Dockerfile — there is
    no build context — so ``COPY <file> <dst>`` can never succeed in-cluster
    and would fail any Rebuild or Fork of the seeded version. The repo
    Dockerfiles keep their COPY lines (docker builds with real context use
    them); the *seeded* copy inlines each file as base64. Execute bits are
    unaffected: every image chmods its scripts in a later RUN. Stage copies
    (``COPY --from=…``) don't read the context and pass through.
    """
    out: list[str] = []
    for line in dockerfile.splitlines():
        m = _CONTEXT_COPY_RE.match(line.strip())
        if m:
            src, dst = m.groups()
            src_path = context_dir / src
            if src_path.is_file():
                out.append(f"# {line.strip()} — inlined: kaniko builds have no context")
                out.append(_inline_run(src_path.read_bytes(), dst))
                continue
            logger.warning(
                "COPY source '%s' not found under %s; leaving line as-is "
                "(in-cluster rebuilds of this Dockerfile will fail)",
                src, context_dir,
            )
        out.append(line)
    return "\n".join(out) + ("\n" if dockerfile.endswith("\n") else "")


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
        if runtime.has_dockerfile or is_retired_container(runtime.slug):
            # Retired Containers (CAT-403) ship no Dockerfile; a row left in
            # an older database is not a missing file worth a warning.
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
        content = inline_copy_instructions(content, dockerfile_path.parent)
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
