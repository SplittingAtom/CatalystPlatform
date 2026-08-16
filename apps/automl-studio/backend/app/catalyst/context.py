"""Foundry pod context, resolved once at startup from the injected env.

Inside a Foundry Application workload the provisioner clones the project's
git repo to /home/workspace (remote URL carries a managed PAT) and injects
user-bound lake credentials (CATALYST_API_URL / CATALYST_API_KEY). This
module detects both so the rest of the integration can stay pure: when
detection fails (e.g. running locally with `make dev`) the studio simply
runs standalone and every Catalyst feature reports itself unavailable.
"""

import logging
import os
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)

DEFAULT_SERVING_URL = "http://serving.catalyst.svc.cluster.local:8000"
DEFAULT_SERVING_EXTERNAL_BASE = "https://serve.foundry.atom.splittingatom.io"

_REMOTE_RE = re.compile(r"/([^/]+)/([^/]+?)(?:\.git)?/?$")


class CatalystContext(BaseModel):
    """Everything the adapters need to talk to the platform. Frozen."""

    model_config = ConfigDict(frozen=True)

    api_url: str | None = None
    api_key: str | None = None
    serving_url: str = DEFAULT_SERVING_URL
    serving_external_base: str = DEFAULT_SERVING_EXTERNAL_BASE
    repo_root: Path | None = None
    owner: str | None = None
    repo: str | None = None

    @property
    def lake_available(self) -> bool:
        return bool(self.api_url and self.api_key)

    @property
    def repo_available(self) -> bool:
        return self.repo_root is not None and self.owner is not None

    @property
    def deploy_available(self) -> bool:
        return self.lake_available and self.repo_available


def _parse_remote(url: str) -> tuple[str, str] | None:
    match = _REMOTE_RE.search(url.strip())
    if match is None:
        return None
    return match.group(1), match.group(2)


def _detect_repo(repo_root: Path) -> tuple[Path, str, str] | None:
    if not (repo_root / ".git").exists():
        return None
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        logger.warning("Project repo at %s has no readable origin remote", repo_root)
        return None
    parsed = _parse_remote(result.stdout)
    if parsed is None:
        logger.warning("Could not parse owner/repo from the origin remote URL")
        return None
    return repo_root, parsed[0], parsed[1]


def detect_context(repo_root: Path | None = None) -> CatalystContext:
    """Build the context from env + the cloned repo. Never raises."""
    root = repo_root or Path(os.environ.get("AUTOML_REPO_ROOT", "/home/workspace"))
    repo_info = _detect_repo(root)
    return CatalystContext(
        api_url=(os.environ.get("CATALYST_API_URL") or "").rstrip("/") or None,
        api_key=os.environ.get("CATALYST_API_KEY") or None,
        serving_url=(
            os.environ.get("AUTOML_SERVING_URL") or DEFAULT_SERVING_URL
        ).rstrip("/"),
        serving_external_base=(
            os.environ.get("AUTOML_SERVING_EXTERNAL_BASE")
            or DEFAULT_SERVING_EXTERNAL_BASE
        ).rstrip("/"),
        repo_root=repo_info[0] if repo_info else None,
        owner=repo_info[1] if repo_info else None,
        repo=repo_info[2] if repo_info else None,
    )
