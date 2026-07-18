from fastapi import APIRouter, Depends, Request, Response

from ..auth import CatalystUser, require_user

router = APIRouter(prefix="/projects/{owner}/{repo}")


async def _resolved_sha(request: Request, owner: str, repo: str, ref: str, sudo: str) -> str:
    return await request.app.state.forgejo.resolve_ref(owner, repo, ref, sudo)


@router.get("/tree")
async def get_tree(owner: str, repo: str, request: Request, ref: str = "main",
                   user: CatalystUser = Depends(require_user)):
    sudo = user.forgejo_username
    sha = await _resolved_sha(request, owner, repo, ref, sudo)
    cache = request.app.state.cache
    key = ("tree", owner, repo, sha)
    cached = cache.get(key)
    if cached is None:
        cached = await request.app.state.forgejo.get_tree(owner, repo, sha, sudo)
        cache.set(key, cached)
    return {"sha": sha, "tree": cached.get("tree", [])}


@router.get("/readme")
async def get_readme(owner: str, repo: str, request: Request, ref: str = "main",
                     user: CatalystUser = Depends(require_user)):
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
                  user: CatalystUser = Depends(require_user)):
    body = await request.app.state.forgejo.get_raw(owner, repo, path, ref, user.forgejo_username)
    return Response(content=body, media_type="application/octet-stream")


@router.get("/commits")
async def list_commits(owner: str, repo: str, request: Request, page: int = 1, limit: int = 30,
                       user: CatalystUser = Depends(require_user)):
    return await request.app.state.forgejo.list_commits(
        owner, repo, user.forgejo_username, page=page, limit=limit)


@router.get("/commits/{sha}/diff")
async def get_commit_diff(owner: str, repo: str, sha: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    diff = await request.app.state.forgejo.get_commit_diff(owner, repo, sha, user.forgejo_username)
    return Response(content=diff, media_type="text/plain")


@router.get("/branches")
async def list_branches(owner: str, repo: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    branches = await request.app.state.forgejo.list_branches(owner, repo, user.forgejo_username)
    return [{"name": b.get("name"), "sha": b.get("commit", {}).get("id")} for b in branches]


@router.get("/file")
async def get_file(owner: str, repo: str, request: Request, path: str, ref: str = "main",
                   user: CatalystUser = Depends(require_user)):
    """Text content of a single file for the in-page file viewer/editor."""
    body = await request.app.state.forgejo.get_raw(owner, repo, path, ref, user.forgejo_username)
    text = body if isinstance(body, str) else body.decode("utf-8", "replace")
    return {"path": path, "ref": ref, "content": text}
