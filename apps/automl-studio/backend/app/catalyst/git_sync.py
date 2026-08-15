"""Commit studio outputs into the project's git repo.

The Foundry provisioner clones the project repo to the workspace root with
a managed PAT embedded in the origin remote, so plain `git push` works.
Everything here is fail-explicit: callers get an AppError with a friendly
message, and the detailed git output goes to the server log only.
"""

import logging
import shutil
import subprocess
from pathlib import Path

from app.api.envelope import AppError
from app.catalyst.context import CatalystContext

logger = logging.getLogger(__name__)

GIT_TIMEOUT = 60
COMMIT_AUTHOR_NAME = "AutoML Studio"
COMMIT_AUTHOR_EMAIL = "automl-studio@foundry.local"

_NO_REPO = AppError(
    "PROJECT_REPO_UNAVAILABLE",
    "This studio isn't attached to a project repository.",
    status_code=503,
)


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    )


def _require_root(ctx: CatalystContext) -> Path:
    if ctx.repo_root is None:
        raise _NO_REPO
    return ctx.repo_root


def repo_relative_dir(ctx: CatalystContext, *parts: str) -> Path:
    """A directory inside the project repo, created if missing."""
    target = _require_root(ctx).joinpath(*parts)
    target.mkdir(parents=True, exist_ok=True)
    return target


def copy_into_repo(ctx: CatalystContext, source: Path, *dest_parts: str) -> Path:
    """Copy a file into the repo working tree, returning its new path."""
    destination = repo_relative_dir(ctx, *dest_parts[:-1]) / dest_parts[-1]
    shutil.copyfile(source, destination)
    return destination


def commit_and_push(
    ctx: CatalystContext, paths: tuple[Path, ...], message: str
) -> str | None:
    """Stage the given paths, commit as AutoML Studio, push. Returns the sha.

    Returns None when there was nothing new to commit (identical content).
    """
    root = _require_root(ctx)
    relative = [str(p.relative_to(root)) for p in paths]
    add = _run_git(root, "add", "--", *relative)
    if add.returncode != 0:
        logger.error("git add failed: %s", add.stderr)
        raise AppError(
            "REPO_COMMIT_FAILED",
            "Couldn't stage the files in the project repository.",
            status_code=502,
        )
    commit = _run_git(
        root,
        "-c",
        f"user.name={COMMIT_AUTHOR_NAME}",
        "-c",
        f"user.email={COMMIT_AUTHOR_EMAIL}",
        "commit",
        "-m",
        message,
        "--",
        *relative,
    )
    if commit.returncode != 0:
        if "nothing to commit" in (commit.stdout + commit.stderr).lower():
            return None
        logger.error("git commit failed: %s %s", commit.stdout, commit.stderr)
        raise AppError(
            "REPO_COMMIT_FAILED",
            "Committing to the project repository failed.",
            status_code=502,
        )
    push = _run_git(root, "push", "origin", "HEAD")
    if push.returncode != 0 and (
        "fetch first" in push.stderr or "non-fast-forward" in push.stderr
    ):
        # The repo moved on since this workload cloned it (portal edits,
        # other workloads). Replay our commit on top and push again.
        branch = _run_git(root, "rev-parse", "--abbrev-ref", "HEAD")
        rebase = _run_git(
            root, "pull", "--rebase", "origin", branch.stdout.strip() or "main"
        )
        if rebase.returncode == 0:
            push = _run_git(root, "push", "origin", "HEAD")
    if push.returncode != 0:
        logger.error("git push failed: %s", push.stderr)
        raise AppError(
            "REPO_PUSH_FAILED",
            "The commit succeeded locally but pushing to the project "
            "repository failed. The studio's repository credential may have "
            "expired — restart the workload to refresh it.",
            status_code=502,
        )
    sha = _run_git(root, "rev-parse", "HEAD")
    return sha.stdout.strip() if sha.returncode == 0 else None
