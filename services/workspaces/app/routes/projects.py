from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..auth import CatalystUser, require_git_user

router = APIRouter(prefix="/projects/{owner}/{repo}")


async def _resolved_sha(request: Request, owner: str, repo: str, ref: str, sudo: str) -> str:
    return await request.app.state.forgejo.resolve_ref(owner, repo, ref, sudo)


@router.get("/tree")
async def get_tree(owner: str, repo: str, request: Request, ref: str = "main",
                   user: CatalystUser = Depends(require_git_user)):
    sudo = user.forgejo_username
    sha = await _resolved_sha(request, owner, repo, ref, sudo)
    cache = request.app.state.cache
    key = ("tree", owner, repo, sha)
    cached = cache.get(key)
    if cached is None:
        cached = await request.app.state.forgejo.get_tree(owner, repo, sha, sudo)
        cache.set(key, cached)
    return {"sha": sha, "tree": cached.get("tree", [])}


@router.get("/tree-meta")
async def get_tree_meta(owner: str, repo: str, request: Request, ref: str = "main",
                        user: CatalystUser = Depends(require_git_user)):
    """Tree entries enriched for the Files listing: size (from the git tree)
    plus each path's newest commit message + date, resolved server-side in
    one batched pass (capped) so the browser makes a single request."""
    import asyncio as _asyncio

    sudo = user.forgejo_username
    sha = await _resolved_sha(request, owner, repo, ref, sudo)
    cache = request.app.state.cache
    key = ("tree-meta", owner, repo, sha)
    cached = cache.get(key)
    if cached is not None:
        return cached

    fj = request.app.state.forgejo
    tree = (await fj.get_tree(owner, repo, sha, sudo)).get("tree", [])
    entries = tree[:100]  # cap the per-path commit lookups

    sem = _asyncio.Semaphore(8)

    async def newest(path: str):
        async with sem:
            try:
                commits = await fj.list_commits(owner, repo, sudo, limit=1, path=path)
                if commits:
                    c = commits[0]
                    # Prefer the Forgejo account login; fall back to the git
                    # author identity for commits not linked to an account.
                    author = ((c.get("author") or {}).get("login")
                              or (c.get("commit", {}).get("author") or {}).get("name")
                              or None)
                    return {
                        "message": (c.get("commit", {}).get("message") or "").split("\n")[0][:120],
                        "date": (c.get("commit", {}).get("committer") or {}).get("date")
                                 or c.get("created"),
                        "author": author,
                    }
            except Exception:
                pass
            return {"message": "", "date": None, "author": None}

    metas = await _asyncio.gather(*(newest(e["path"]) for e in entries))
    out = {"sha": sha, "tree": [
        {
            "path": e["path"], "type": e.get("type", "blob"),
            "size": e.get("size"),
            "last_commit_message": m["message"], "last_commit_at": m["date"],
            "last_commit_by": m.get("author"),
        }
        for e, m in zip(entries, metas)
    ], "truncated": len(tree) > len(entries)}
    cache.set(key, out)
    return out


@router.get("/readme")
async def get_readme(owner: str, repo: str, request: Request, ref: str = "main",
                     user: CatalystUser = Depends(require_git_user)):
    sudo = user.forgejo_username
    sha = await _resolved_sha(request, owner, repo, ref, sudo)
    cache = request.app.state.cache
    key = ("readme", owner, repo, sha)
    cached = cache.get(key)
    if cached is None:
        cached = await request.app.state.forgejo.get_readme(owner, repo, ref, sudo)
        cache.set(key, cached)
    return {"sha": sha, "content": cached.get("content"), "encoding": cached.get("encoding")}


@router.get("/raw/{path:path}")
async def get_raw(owner: str, repo: str, path: str, request: Request, ref: str = "main",
                  user: CatalystUser = Depends(require_git_user)):
    body = await request.app.state.forgejo.get_raw(owner, repo, path, ref, user.forgejo_username)
    return Response(content=body, media_type="application/octet-stream")


@router.get("/commits")
async def list_commits(owner: str, repo: str, request: Request, page: int = 1, limit: int = 30,
                       user: CatalystUser = Depends(require_git_user)):
    return await request.app.state.forgejo.list_commits(
        owner, repo, user.forgejo_username, page=page, limit=limit)


@router.get("/commits/{sha}/diff")
async def get_commit_diff(owner: str, repo: str, sha: str, request: Request,
                          user: CatalystUser = Depends(require_git_user)):
    diff = await request.app.state.forgejo.get_commit_diff(owner, repo, sha, user.forgejo_username)
    return Response(content=diff, media_type="text/plain")


@router.get("/branches")
async def list_branches(owner: str, repo: str, request: Request,
                        user: CatalystUser = Depends(require_git_user)):
    branches = await request.app.state.forgejo.list_branches(owner, repo, user.forgejo_username)
    return [{"name": b.get("name"), "sha": b.get("commit", {}).get("id")} for b in branches]


@router.get("/file")
async def get_file(owner: str, repo: str, request: Request, path: str, ref: str = "main",
                   user: CatalystUser = Depends(require_git_user)):
    """Text content of a single file for the in-page file viewer/editor."""
    body = await request.app.state.forgejo.get_raw(owner, repo, path, ref, user.forgejo_username)
    text = body if isinstance(body, str) else body.decode("utf-8", "replace")
    return {"path": path, "ref": ref, "content": text}


class FileWrite(BaseModel):
    path: str = Field(..., min_length=1, max_length=1024)
    content: str = ""
    message: str = Field(default="", max_length=500)
    branch: str = Field(default="main", max_length=200)


@router.put("/file")
async def write_file(owner: str, repo: str, payload: FileWrite, request: Request,
                     user: CatalystUser = Depends(require_git_user)):
    """Create or update a text/markdown file and commit it. Sudo-impersonated
    so Forgejo enforces the user's write permission (no admin escalation).
    PAIRED with compute's services/compute/foundry_files.py ``commit_files``."""
    import base64

    forgejo = request.app.state.forgejo
    sudo = user.forgejo_username
    sha = await forgejo.get_file_sha(owner, repo, payload.path, payload.branch, sudo)
    content_b64 = base64.b64encode(payload.content.encode("utf-8")).decode("ascii")
    message = payload.message or (
        f"{'Update' if sha else 'Create'} {payload.path} via Catalyst Foundry")
    resp = await forgejo.put_file(
        owner, repo, payload.path, content_b64=content_b64, message=message,
        branch=payload.branch, sudo=sudo, sha=sha)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="no write access to this project")
    if resp.status_code == 404:  # the forge's own text tells whether the owner exists
        raise HTTPException(status_code=404, detail="project, branch or file not found")
    if resp.status_code not in (200, 201):
        detail = resp.body.get("message") if isinstance(resp.body, dict) else "write failed"
        raise HTTPException(status_code=resp.status_code, detail=detail or "write failed")
    commit = resp.body.get("commit", {}) if isinstance(resp.body, dict) else {}
    return {"path": payload.path, "created": sha is None, "commit_sha": commit.get("sha")}
