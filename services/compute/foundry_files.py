"""Request models + the one-commit file writer behind ``foundry_write``.

Validation happens here, at the boundary, before Forgejo is touched: paths are
relative, normalised-looking and unique; content decodes; the whole change set
is capped (100 files, 4 MiB decoded). ``commit_files`` resolves each blob sha
impersonated (``Sudo``) and sends ONE ``ChangeFiles`` request — PAIRED with the
portal BFF's ``routes/projects.py write_file`` (same Sudo, same 403 wording).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from typing import Any, Literal, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from core.compute.forgejo_authz import ForgejoAuthz, ForgejoUnavailable

MAX_FILES = 100
MAX_TOTAL_BYTES = 4 * 1024 * 1024
_SHA_CONCURRENCY = 8
_REPO_NAME_RE = r"^[A-Za-z0-9._-]{1,100}$"
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_B64_WS_RE = re.compile(r"\s+")
_DONE = {"create": "created", "update": "updated", "delete": "deleted"}


class WorkspaceCreate(BaseModel):
    name: str = Field(..., pattern=r"^[a-z][a-z0-9-]{1,39}$")


class ProjectCreate(BaseModel):
    name: str = Field(..., pattern=_REPO_NAME_RE)
    private: bool = True
    description: str = Field(default="", max_length=500)

    @field_validator("name")
    @classmethod
    def _not_dots(cls, v: str) -> str:
        if v in (".", ".."):
            raise ValueError("invalid project name")
        return v


class FileChange(BaseModel):
    path: str = Field(..., min_length=1, max_length=1024)
    content: str = ""
    encoding: Literal["utf-8", "base64"] = "utf-8"
    operation: Literal["write", "delete"] = "write"

    @field_validator("path")
    @classmethod
    def _safe_path(cls, v: str) -> str:
        if v.startswith("/") or "\\" in v or _CONTROL_RE.search(v):
            raise ValueError("path must be relative, without backslashes or control characters")
        if any(seg in ("", ".", "..") for seg in v.split("/")):
            raise ValueError("path must not contain empty, '.' or '..' segments")
        return v

    def decoded(self) -> bytes:
        """The file bytes (empty for a delete); ValueError on invalid base64."""
        if self.operation == "delete":
            return b""
        if self.encoding == "utf-8":
            return self.content.encode("utf-8")
        try:
            return base64.b64decode(_B64_WS_RE.sub("", self.content), validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError(f"invalid base64 content for {self.path}") from e


class FilesWrite(BaseModel):
    files: list[FileChange] = Field(..., min_length=1, max_length=MAX_FILES)
    message: str = Field(default="", max_length=500)
    branch: str = Field(default="main", min_length=1, max_length=200)

    @model_validator(mode="after")
    def _caps(self) -> "FilesWrite":
        paths = [f.path for f in self.files]
        if len(set(paths)) != len(paths):
            raise ValueError("file paths must be unique")
        if sum(len(f.decoded()) for f in self.files) > MAX_TOTAL_BYTES:
            raise ValueError(f"total content exceeds {MAX_TOTAL_BYTES} bytes")
        return self


async def _resolve_shas(forgejo: ForgejoAuthz, owner: str, repo: str, sudo: str,
                        body: FilesWrite) -> list[Optional[str]]:
    """Blob sha per file on ``body.branch`` (None when absent), impersonated."""
    gate = asyncio.Semaphore(_SHA_CONCURRENCY)

    async def one(path: str) -> Optional[str]:
        async with gate:
            status, sha = await forgejo.get_file_sha(owner, repo, path, body.branch, sudo)
        if status == 200 and sha:
            return sha
        if status == 200:  # a directory (or non-file) sits at this path
            raise HTTPException(status_code=409, detail="commit conflict")
        if status == 404:
            return None
        raise ForgejoUnavailable(f"GET contents returned HTTP {status}")

    return list(await asyncio.gather(*(one(f.path) for f in body.files)))


def _operation(change: FileChange, sha: Optional[str]) -> dict[str, Any]:
    if change.operation == "delete":
        if not sha:
            raise HTTPException(status_code=404, detail=f"file not found: {change.path}")
        return {"operation": "delete", "path": change.path, "sha": sha}
    op = {"operation": "update" if sha else "create", "path": change.path,
          "content": base64.b64encode(change.decoded()).decode("ascii")}
    return {**op, "sha": sha} if sha else op


def _commit_error(status: int) -> HTTPException:
    if status == 403:
        return HTTPException(status_code=403, detail="no write access to this project")
    if status == 404:
        return HTTPException(status_code=404, detail="Project not found")
    if status in (409, 422):
        return HTTPException(status_code=409, detail="commit conflict")
    raise ForgejoUnavailable(f"POST contents returned HTTP {status}")


async def commit_files(forgejo: ForgejoAuthz, owner: str, repo: str, sudo: str,
                       body: FilesWrite) -> "tuple[Optional[str], list[dict[str, str]]]":
    """Commit ``body`` as ONE commit; ``(commit sha, [{path, operation}])``."""
    shas = await _resolve_shas(forgejo, owner, repo, sudo, body)
    ops = [_operation(f, sha) for f, sha in zip(body.files, shas)]
    message = body.message or f"Update {len(ops)} file(s) via Catalyst Foundry MCP"
    status, result = await forgejo.change_files(
        owner, repo, sudo, {"branch": body.branch, "message": message, "files": ops})
    if status not in (200, 201):
        raise _commit_error(status)
    commit = result.get("commit") if isinstance(result, dict) else None
    sha = commit.get("sha") if isinstance(commit, dict) else None
    return (str(sha) if sha else None), [
        {"path": op["path"], "operation": _DONE[op["operation"]]} for op in ops]
