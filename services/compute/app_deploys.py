"""Application deploys that run after the HTTP response (CAT-390).

``POST /runtimes/{id}/deploy`` and ``/rollback`` open a row in
``compute_app_deploys`` and answer at once with its id; :func:`run_app_deploy`
then does the work as a task and writes each step to that row, so any compute
replica can answer ``GET /runtimes/{id}/deploys/{deploy_id}``.

Steps, in order:

  fetch     git fetch, and resolve the ref to a commit. Nothing is changed.
  install   install that commit's requirements.txt. The working copy still
            holds the version that is serving.
  checkout  switch the working copy to the ref and record the deploy.
  restart   roll the pod.
  start     wait for the new pod to become ready.

A failure in fetch or install leaves the working copy and the running pod as
they were, so the previous version keeps serving and still serves after a
later restart. The pod is restarted only once the install has succeeded.

The first three steps run in the application's own container. An application
whose container does not stay up (a first start that failed, a crash loop) has
no container to run them in, so it is taken down and they run in a *deploy pod*
that has its image and its volume (CAT-415, :func:`_place`). Nothing else about
the application changes, and none of its credentials is minted anew.

The fetch reads the project with a token of the application's owner, made for it
and revoked after it (CAT-417, :func:`_fetch`). A rollback fetches nothing.
"""

import asyncio
import logging
import re
import shlex
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlsplit

from core.compute.config import get_compute_settings
from core.compute.lake_declaration import PUSHES_WITH_CLONE_CREDENTIAL
from services.compute import push_token
from services.compute.clone_token import allowed_clone_hosts

from core.compute.deploy_origin import FIELDS

logger = logging.getLogger(__name__)

# A git ref as deploy accepts it: starts with a letter/digit (never "-", so it
# cannot read as an option), then letters, digits, "." "_" "/" "-"; 1-200 chars.
_DEPLOY_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
_ID_RE = re.compile(r"^[0-9a-f-]{1,64}$")
# user:token@ in a remote URL that git may echo in an error.
_URL_CREDENTIALS_RE = re.compile(r"(?<=://)[^/@\s]+@")

# What git says when the server does not let the token's person read the project.
_READ_REFUSED_RE = re.compile(r"repository '[^']*' not found|returned error: 40[134]"
                              r"|Authentication failed")

FETCH_TIMEOUT_SECONDS = 180
INSTALL_TIMEOUT_SECONDS = 900
CHECKOUT_TIMEOUT_SECONDS = 180
START_TIMEOUT_SECONDS = 300
# A new pod counts as started once it has stayed ready this long without a
# restart: an app without a readiness probe is "ready" the moment it launches.
START_SETTLE_SECONDS = 10
START_POLL_SECONDS = 3
# Taking a crashing application down (its pod gets 30 s to exit), and the deploy
# pod's own start: attach the volume, perhaps pull the image on another node.
TAKE_DOWN_TIMEOUT_SECONDS = 90
DEPLOY_POD_TIMEOUT_SECONDS = 300
# Kubernetes ends a deploy pod nobody came back for.
DEPLOY_POD_TTL_SECONDS = (DEPLOY_POD_TIMEOUT_SECONDS + FETCH_TIMEOUT_SECONDS
                          + INSTALL_TIMEOUT_SECONDS + CHECKOUT_TIMEOUT_SECONDS + 60)
HEARTBEAT_SECONDS = 10
# No heartbeat for this long means the compute pod running the deploy is gone.
STALE_SECONDS = 120
LOG_TAIL_LINES = 40
LOG_TAIL_CHARS = 4000

STALE_REASON = ("the deploy stopped before it finished because the compute service "
                "restarted; check the application and deploy again")

RESTART_ANNOTATION = "catalyst.io/restartedAt"

_MARKERS = ("PREV:", "PREVREF:", "SHA:", "TARGET:", "REQS:", "INSTALL_OK", "INSTALL_FAIL",
            "CHECKOUT_FAIL", "FETCH_FAIL", "NOGIT", "NOREF", "NOWORKDIR")


class DeployFailed(Exception):
    """A deploy step failed. ``reason`` is for the person or agent to read;
    ``http_status`` is what a caller that waited (``wait: true``) receives."""

    def __init__(self, reason: str, log_tail: str = "", http_status: int = 400):
        super().__init__(reason)
        self.reason = reason
        self.log_tail = log_tail
        self.http_status = http_status


class _Superseded(Exception):
    """The row is no longer queued/running (failed as stale): stop quietly."""


def valid_ref(ref: str) -> bool:
    return bool(_DEPLOY_REF_RE.fullmatch(ref)) and ".." not in ref \
        and not ref.endswith("/") and not ref.endswith(".lock")


def _marker(out: str, name: str) -> str:
    """The value of an `echo NAME:value` line in a deploy script's output ("" when absent)."""
    for line in out.splitlines():
        if line.startswith(f"{name}:"):
            return line[len(name) + 1:].strip()
    return ""


def _redact(text: str) -> str:
    return _URL_CREDENTIALS_RE.sub("***@", text or "")


def _without_markers(out: str) -> str:
    """The script output minus the bookkeeping lines, for a message a caller reads."""
    return "\n".join(line for line in out.splitlines()
                     if not line.startswith(_MARKERS)).strip()


def _tail(out: str) -> str:
    """The last lines of a step's output, without markers or URL credentials."""
    lines = _redact(_without_markers(out)).splitlines()[-LOG_TAIL_LINES:]
    return "\n".join(lines)[-LOG_TAIL_CHARS:]


def _record_deploy_baseline(repo, ws, out: str, new_sha: str, at: str) -> None:
    """Record the commit that was running before this deploy when the history
    does not already head at it. The provisioned clone is never recorded by
    itself, so without this the first rollback finds a one-entry history and
    refuses; a working copy moved by hand is captured the same way. A deploy
    that lands on the commit already running records nothing extra."""
    prev = _marker(out, "PREV")
    if not prev or prev == new_sha:
        return
    history = repo.get_deploys(ws.id)
    if history and history[0].get("sha") == prev:
        return
    if not history and getattr(ws, "ready_at", None) is None:
        return  # the first commit never ran: nothing to roll back to (CAT-415)
    note = "provision" if not history else "baseline"
    started = getattr(ws, "ready_at", None) or getattr(ws, "last_started_at", None)
    baseline_at = started.isoformat() if hasattr(started, "isoformat") else at
    repo.append_deploy(ws.id, prev, _marker(out, "PREVREF") or "HEAD", baseline_at, note)


# ── The three scripts run in the application's pod ──────────────────────────

def _recorded_commit(sha: str) -> str:
    """Shell that prints the one commit whose id starts with ``sha``. By object,
    never by name: a branch or tag somebody pushed under that name would
    otherwise turn a rollback into a deploy of its code (CAT-399). Nothing when
    two commits match: the history keeps short ids, and one can be made to
    collide."""
    return (f"for o in $(git rev-parse --disambiguate={shlex.quote(sha)} 2>/dev/null); do "
            '[ "$(git cat-file -t "$o" 2>/dev/null)" = commit ] && echo "$o"; done '
            "| awk '{l=$0} END {if (NR==1) print l}'")


_FETCH_STORED = "git fetch --all --tags --quiet"


def _fetch_with_token(url: str, keep_stored: bool = False) -> str:
    """Shell that fetches from ``url`` with the token given on stdin.

    git gets it from a credential helper that prints an environment variable:
    it is in no file and on no command line. Helpers configured on the volume
    are left out (one could save it), and so are the volume's hooks. ``url``
    comes from the row and the helper answers for its host only, because the
    code on the volume may have changed the remote (CAT-399).

    The remote then loses the credential the clone was made with: nothing uses
    it any more, except where ``keep_stored`` says so. A clone of another Git
    host is fetched as before."""
    parts = urlsplit(url)
    helper = ('!f() { test "$1" = get && printf "username=oauth2\\npassword=%s\\n" '
              '"$FOUNDRY_GIT_TOKEN"; }; f')
    options = " ".join(f"-c {shlex.quote(o)}" for o in (
        "credential.helper=", f"credential.{parts.scheme}://{parts.netloc}.helper={helper}",
        "core.hooksPath=/dev/null"))
    ours = "|".join(f"*://{h}/*|*://{h}:*" for h in sorted(
        allowed_clone_hosts() | {parts.hostname}))
    url = shlex.quote(url)
    forget = "" if keep_stored else (
        f"git remote set-url origin {url} 2>/dev/null || git remote add origin {url}; ")
    return (
        "fetch() { "
        "ORIGIN=$(git config --get remote.origin.url | sed -E 's#^([a-z]+://)[^/@]*@#\\1#'); "
        f'case "$ORIGIN" in ""|{ours}) ;; *) {_FETCH_STORED}; return;; esac; '
        f"FOUNDRY_GIT_TOKEN=$FOUNDRY_GIT_TOKEN GIT_TERMINAL_PROMPT=0 git {options} fetch --quiet "
        f"--tags --no-recurse-submodules {url} '+refs/heads/*:refs/remotes/origin/*' || return 1; "
        f"{forget}}}; fetch")


def _fetch_script(ref: str, rollback: bool = False, url: str = "",
                  keep_stored: bool = False) -> str:
    """``url``: fetch from there with the token on stdin; without it, as the
    clone on the volume is set up. A rollback goes back to a commit that was
    deployed here, so it needs neither."""
    remote = shlex.quote(f"refs/remotes/origin/{ref}^{{commit}}")
    local = shlex.quote(f"{ref}^{{commit}}")
    return (
        ("IFS= read -r FOUNDRY_GIT_TOKEN; " if url else "") +
        "cd /home/workspace 2>/dev/null || { echo NOWORKDIR; exit 3; }; "
        "git config --global --add safe.directory /home/workspace >/dev/null 2>&1; "
        "if [ ! -d .git ]; then echo NOGIT; exit 4; fi; "
        # The commit running NOW, read before anything moves: it becomes the
        # history baseline when it is not recorded yet (the provisioned clone
        # never is), so the first rollback has somewhere to go (WS abde2124).
        "echo PREV:$(git rev-parse --short HEAD 2>/dev/null); "
        "echo PREVREF:$(git rev-parse --abbrev-ref HEAD 2>/dev/null); "
        + ("" if rollback else
           f"{{ {_fetch_with_token(url, keep_stored) if url else _FETCH_STORED}; }} 2>&1 "
           "|| { echo FETCH_FAIL; exit 5; }; ")
        # A branch deploys its tip on the remote (what the checkout lands on);
        # a tag or sha deploys itself.
        # A rollback goes back to a commit that was recorded here.
        + (f"T=$({_recorded_commit(ref)}); " if rollback else
           f"T=$(git rev-parse -q --verify {remote} 2>/dev/null "
           f"|| git rev-parse -q --verify {local} 2>/dev/null); ") +
        'if [ -z "$T" ]; then echo NOREF; exit 6; fi; '
        "echo TARGET:$T; "
        'if git cat-file -e "$T:requirements.txt" 2>/dev/null; '
        "then echo REQS:yes; else echo REQS:no; fi"
    )


def _install_script(target: str, deploy_id: str) -> str:
    """Install the TARGET commit's requirements.txt while the working copy still
    holds the serving version. The file is read out of git, so nothing the
    running app uses is touched before the install has succeeded.

    Apps started by ``foundry-app-run`` import from the venv on the volume, so
    the install goes there (the same install the pod runs when it starts);
    other apps keep the ``--target .packages`` install they had.
    """
    req = f"/home/workspace/.foundry-deploy-req-{deploy_id}.txt"
    log = f"/tmp/foundry-deploy-{deploy_id}.log"
    return (
        "cd /home/workspace 2>/dev/null || { echo NOWORKDIR; exit 3; }; "
        "rm -f /home/workspace/.foundry-deploy-req-*.txt; "
        f"git show {target}:requirements.txt > {req} 2>{log} || FAILED=1; "
        'if [ -z "${FAILED:-}" ]; then '
        "  if [ -x .foundry-venv/bin/python ]; then "
        f"    .foundry-venv/bin/python -m pip install --disable-pip-version-check -r {req} >{log} 2>&1 || FAILED=1; "
        "  else "
        f"    pip install -q --target /home/workspace/.packages -r {req} >{log} 2>&1 "
        f"    || python3 -m pip install -q --target /home/workspace/.packages -r {req} >>{log} 2>&1 "
        "    || FAILED=1; "
        "  fi; "
        "fi; "
        f'if [ -n "${{FAILED:-}}" ]; then echo INSTALL_FAIL; tail -n {LOG_TAIL_LINES} {log}; '
        f"rm -f {req} {log}; exit 7; fi; "
        f"rm -f {req} {log}; echo INSTALL_OK"
    )


def _checkout_script(ref: str) -> str:
    safe_ref, remote = shlex.quote(ref), shlex.quote(f"refs/remotes/origin/{ref}")
    return (
        "cd /home/workspace 2>/dev/null || { echo NOWORKDIR; exit 3; }; "
        # `--` keeps git from reading the ref as a path (a path checkout would
        # silently discard working-copy changes instead of switching commits).
        f"git checkout --quiet {safe_ref} -- 2>&1 || {{ echo CHECKOUT_FAIL; exit 5; }}; "
        # A branch moves to the tip that was fetched. No `git pull`: it would
        # need the credential again.
        f'if [ "$(git symbolic-ref -q --short HEAD)" = {safe_ref} ]; then '
        f"git merge --quiet --ff-only {remote} >/dev/null 2>&1 || true; fi; "
        "echo SHA:$(git rev-parse --short HEAD)"
    )


# ── The worker ──────────────────────────────────────────────────────────────

_TASKS: set = set()


def spawn(coro) -> "asyncio.Task":
    """Run a deploy as a task the event loop keeps a reference to."""
    task = asyncio.get_running_loop().create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


def deploy_view(row: dict) -> dict:
    """A deploy attempt as the API returns it."""
    def stamp(v):
        return v.isoformat() if hasattr(v, "isoformat") else v
    status = row.get("status")
    return {
        "deploy_id": str(row.get("id")),
        "runtime_id": str(row.get("workspace_id")),
        "kind": row.get("kind"),
        "ref": row.get("ref"),
        "status": status,
        "step": row.get("step"),
        "done": status in ("succeeded", "failed"),
        "commit_sha": row.get("commit_sha"),
        "previous_sha": row.get("previous_sha"),
        "reason": row.get("reason"),
        "log_tail": row.get("log_tail"),
        "created_at": stamp(row.get("created_at")),
        "updated_at": stamp(row.get("updated_at")),
        "finished_at": stamp(row.get("finished_at")),
        "requested_by_name": row.get("requested_by_name"),
        # As the caller reported them (core/compute/deploy_origin.py).
        **{f: row.get(f) for f in FIELDS},
    }


async def _heartbeat(repo, deploy_id) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            repo.update_app_deploy(deploy_id)
        except Exception as e:  # a missed beat is not a failed deploy
            logger.warning("deploy %s heartbeat failed: %s", deploy_id, type(e).__name__)


def _advance(repo, deploy_id, **fields) -> None:
    if not repo.update_app_deploy(deploy_id, **fields):
        raise _Superseded()


# ── Where the scripts run ───────────────────────────────────────────────────

NOT_RUNNING = "the application is not running. Start it, then deploy again"


async def _until(condition: Callable[[], Awaitable[Any]], timeout: int) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout
    while not await condition():
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(START_POLL_SECONDS)
    return True


def _container(pod) -> Any:
    statuses = getattr(getattr(pod, "status", None), "container_statuses", None) or []
    return next((c for c in statuses if c.name == "workspace"), None)


def _is_up(cs) -> bool:
    """The container runs and has once listened on its port since it started."""
    return bool(cs and cs.state and cs.state.running and (cs.started or cs.ready))


def _has_run(cs) -> bool:
    """The container was started at least once. Before that its volume is still
    being filled by the first clone, which must not be interrupted."""
    return bool(cs and (cs.restart_count or (cs.state and (cs.state.running or cs.state.terminated))
                        or (cs.last_state and cs.last_state.terminated)))


def _is_gone(pod) -> bool:
    """No pod, or one that has ended (an evicted pod stays listed)."""
    return pod is None or getattr(getattr(pod, "status", None), "phase", "") in (
        "Failed", "Succeeded")


class _InApp:
    """The application's own container, which is up."""
    up = True

    def __init__(self, k8s, ws):
        self._k8s, self._ws = k8s, ws

    async def run(self, command: list, **stdin) -> str:
        return await self._k8s.exec_in_workspace(
            self._ws.namespace, self._ws.slug, command, **stdin)

    async def leave(self) -> None:
        pass


class _InDeployPod:
    """A pod with the application's image and volume, while the application,
    which does not stay up, is taken down."""
    up = False

    def __init__(self, k8s, ws):
        self._k8s, self._at = k8s, (ws.namespace, ws.slug)

    async def run(self, command: list, **stdin) -> str:
        return await self._k8s.exec_in_deploy_pod(*self._at, command, **stdin)

    async def _app_gone(self) -> bool:
        return _is_gone(await self._k8s.read_workspace_pod(*self._at))

    async def _gone(self) -> bool:
        return await self._k8s.read_deploy_pod(*self._at) is None

    async def _ready(self) -> bool:
        cs = _container(await self._k8s.read_deploy_pod(*self._at))
        return bool(cs and cs.ready)

    async def enter(self, deployment, node: Optional[str]) -> None:
        await self._k8s.scale_workspace_deployment(*self._at, 0)
        await self._k8s.delete_deploy_pod(*self._at)       # of a deploy that was cut off
        if not (await _until(self._app_gone, TAKE_DOWN_TIMEOUT_SECONDS)
                and await _until(self._gone, TAKE_DOWN_TIMEOUT_SECONDS)):
            raise DeployFailed("the failing container did not stop in time. Nothing was "
                               "deployed; deploy again")
        await self._k8s.create_deploy_pod(
            *self._at, deployment, ttl_seconds=DEPLOY_POD_TTL_SECONDS, node=node)
        if not await _until(self._ready, DEPLOY_POD_TIMEOUT_SECONDS):
            raise DeployFailed("the application's files could not be opened for the deploy in "
                               "time. Nothing was deployed; deploy again")

    async def leave(self) -> None:
        """Free the volume before the application's pod asks for it."""
        await self._k8s.delete_deploy_pod(*self._at)
        await _until(self._gone, TAKE_DOWN_TIMEOUT_SECONDS)

    async def put_back(self) -> None:
        for undo in (lambda: self._k8s.scale_workspace_deployment(*self._at, 1),
                     lambda: self._k8s.delete_deploy_pod(*self._at)):
            try:
                await undo()
            except Exception as e:  # stopped or deleted meanwhile
                logger.warning("deploy of %s: could not put the application back: %s",
                               self._at[1], type(e).__name__)


@asynccontextmanager
async def _place(repo, k8s, ws):
    """Where this deploy's scripts run. The block ends with the restart.

    Only an application that is not up is taken down. When the block fails it is
    started again as it was, so one that had only crashed for a moment comes
    back on the version it had."""
    if getattr(k8s._settings, "dry_run", False):
        yield _InApp(k8s, ws)
        return
    deployment = await k8s.read_workspace_deployment(ws.namespace, ws.slug)
    if deployment is None:
        raise DeployFailed(NOT_RUNNING, http_status=409)
    pod = await k8s.read_workspace_pod(ws.namespace, ws.slug)
    cs = _container(pod)
    if _is_up(cs):
        yield _InApp(k8s, ws)
        return
    # No replicas: an earlier deploy was cut off while it had the application down.
    if deployment.spec.replicas != 0 and not _has_run(cs):
        waiting = getattr(getattr(cs, "state", None), "waiting", None)
        why = f" ({waiting.reason})" if waiting and waiting.reason else ""
        raise DeployFailed(f"the application's container has not started yet{why}. Nothing was "
                           "changed; deploy again once it is running or has failed",
                           http_status=409)

    logger.info("deploy of %s: its container is not up, using a deploy pod", ws.slug)
    place = _InDeployPod(k8s, ws)
    try:
        await place.enter(deployment, getattr(getattr(pod, "spec", None), "node_name", None))
        yield place
    except BaseException as e:
        # A newer deploy may have it now; then it is not this one's to touch.
        if not (isinstance(e, _Superseded) and repo.latest_app_deploy(ws.id, active_only=True)):
            await place.put_back()
        raise


async def _exec(run, script: str, timeout: int, what: str, **stdin) -> str:
    try:
        out = await asyncio.wait_for(run(["sh", "-c", script], **stdin), timeout)
    except asyncio.TimeoutError:
        raise DeployFailed(f"{what} took longer than {timeout} seconds and was abandoned")
    except RuntimeError as e:
        # exec_in_workspace: "Workspace pod is not running".
        raise DeployFailed(str(e), http_status=409)
    return (out or "").strip()


async def _fetch(repo, place, ws, ref: str, rollback: bool) -> str:
    """Run the fetch script, with a token of the application's owner that is
    gone afterwards.

    The owner's, whoever deploys: the application's code could read it, and it
    already runs with the owner's rights. A super-admin's token would show it
    every repository they can read. Where none can be minted, what the clone
    holds is used."""
    async def run(url: str = "", **stdin) -> str:
        keep = getattr(ws, "runtime_slug", None) in PUSHES_WITH_CLONE_CREDENTIAL
        return await _exec(place.run, _fetch_script(ref, rollback, url, keep), FETCH_TIMEOUT_SECONDS,
                           "git fetch", **stdin)

    if rollback or not ws.project_ref:
        return await run()
    # Read now: the application cannot change owner while a deploy is active.
    owner = SimpleNamespace(email=repo.owner_email(ws.id))
    if not push_token.can_mint_for(owner):
        return await run()
    credential = await push_token.mint_deploy_token(owner)
    if credential is None:
        raise DeployFailed("no Git access could be issued for the application's owner: their Git "
                           "account is missing or not active, or the Git server did not answer. "
                           "Nothing was deployed")
    try:
        out = await run(f"https://{get_compute_settings().forgejo_public_host}/{ws.project_ref}.git",
                        stdin=credential.token + "\n")
    finally:
        await asyncio.shield(_revoke(credential))
    out = out.replace(credential.token, "***")
    if "FETCH_FAIL" in out and _READ_REFUSED_RE.search(out):
        raise DeployFailed("the application's owner can no longer read the project, so nothing was "
                           "deployed. Give them access to it, or transfer the application",
                           log_tail=_tail(out))
    return out


async def _revoke(credential) -> None:
    for wait in (0, 1, 3):
        await asyncio.sleep(wait)
        if await push_token.revoke_push_token(credential):
            return
    logger.warning("the deploy token of %s could not be revoked; the next one made for them "
                   "removes it once it is a day old", credential.username)


async def _watch_start(k8s, health: Callable[[str, str], Awaitable[dict]], ws,
                       stamp: str, sha: str, was_up: bool = True) -> None:
    """Wait for the pod created by this deploy's restart to become ready."""
    before = ("The previous version is no longer running" if was_up
              else "It was not running before this deploy either")
    if getattr(getattr(k8s, "_settings", None), "dry_run", False):
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + START_TIMEOUT_SECONDS
    ready_since: Optional[float] = None
    while True:
        pod = await k8s.read_workspace_pod(ws.namespace, ws.slug)
        meta = getattr(pod, "metadata", None)
        ours = (pod is not None
                and (getattr(meta, "annotations", None) or {}).get(RESTART_ANNOTATION) == stamp
                and getattr(meta, "deletion_timestamp", None) is None)
        if ours:
            h = await health(ws.namespace, ws.slug)
            crashed = h.get("crash_reason") or int(h.get("restart_count") or 0) > 0
            if crashed:
                raise DeployFailed(
                    f"{sha} was deployed but the application did not start: "
                    f"{h.get('crash_reason') or 'the app process exited'}. {before}; "
                    "fix the code and deploy again, or roll back.",
                    log_tail=await _start_logs(k8s, ws))
            if h.get("ready"):
                ready_since = ready_since if ready_since is not None else loop.time()
                if loop.time() - ready_since >= START_SETTLE_SECONDS:
                    return
            else:
                ready_since = None
        if loop.time() >= deadline:
            raise DeployFailed(
                f"{sha} was deployed but the application was not ready after "
                f"{START_TIMEOUT_SECONDS} seconds. Check its logs; roll back to restore the "
                "previous version.",
                log_tail=await _start_logs(k8s, ws))
        await asyncio.sleep(START_POLL_SECONDS)


async def _start_logs(k8s, ws) -> str:
    for previous in (True, False):
        try:
            logs = await k8s.read_workspace_logs(
                ws.namespace, ws.slug, tail_lines=LOG_TAIL_LINES, previous=previous)
        except Exception:
            logs = ""
        if logs and logs.strip():
            return _redact(logs.strip())[-LOG_TAIL_CHARS:]
    return ""


def _publish_outcome(verb: str, ws, deploy_id, ref: str, note: str, actor_id: str,
                     **data: Any) -> None:
    """Publish ``compute.application.deployed|failed`` for a finished attempt
    (CAT-396). The reason is the one the deploy row shows; the log tail stays
    in the row, because application output can hold anything. Fail-safe."""
    try:
        from core.event_publishers import publish_application_event
        publish_application_event(
            verb, ws, user_id=actor_id or "system",
            data={"deploy_id": str(deploy_id), "ref": ref,
                  "kind": "rollback" if note == "rollback" else "deploy",
                  **{k: v for k, v in data.items() if v is not None}})
    except Exception as e:
        logger.warning("compute.application.%s not published for %s: %s",
                       verb, getattr(ws, "slug", "?"), type(e).__name__)


async def run_app_deploy(repo, k8s, health: Callable[[str, str], Awaitable[dict]], ws,
                         deploy_id, ref: str, note: str = "",
                         rolled: "Optional[asyncio.Future]" = None,
                         actor_id: str = "system",
                         refresh: Optional[Callable[[Any], Awaitable[Any]]] = None) -> None:
    """Run one deploy attempt to its end, writing each step to its row.

    ``rolled`` (for a caller that waits) resolves with the legacy deploy
    response once the new commit is checked out and the restart requested, or
    with :class:`DeployFailed`.

    The outcome is also published as ``compute.application.deployed`` or
    ``compute.application.failed``. An attempt whose compute pod died without
    warning is failed later as stale by whoever looks at it next
    (``fail_stale_app_deploys``); that path publishes nothing.
    """
    step = "fetch"
    sha: Optional[str] = None
    beat = asyncio.get_running_loop().create_task(_heartbeat(repo, deploy_id))

    def settle(result: Any = None, error: Optional[BaseException] = None) -> None:
        if rolled is not None and not rolled.done():
            if error is not None:
                rolled.set_exception(error)
            else:
                rolled.set_result(result)

    try:
        _advance(repo, deploy_id, status="running", step=step)
        rollback = note == "rollback"
        async with _place(repo, k8s, ws) as place:
            kept = ("the previous version is still running" if place.up else
                    "the application, which was not running, is as it was before")
            out = await _fetch(repo, place, ws, ref, rollback)
            if "NOGIT" in out or "NOWORKDIR" in out:
                raise DeployFailed("no git repo in this app", http_status=409)
            target = _marker(out, "TARGET")
            if "FETCH_FAIL" in out:
                raise DeployFailed("git fetch failed; the project could not be reached from the "
                                   "application", log_tail=_tail(out))
            if rollback and "NOREF" in out:
                raise DeployFailed(f"{ref} is no longer in the application's working copy; deploy "
                                   "a branch or tag that has it", log_tail=_tail(out))
            if "NOREF" in out or not _SHA_RE.fullmatch(target):
                raise DeployFailed(f"'{ref}' is not a branch, tag or commit in this project",
                                   log_tail=_tail(out))
            fetch_out = out
            _advance(repo, deploy_id, previous_sha=_marker(out, "PREV") or None)

            if _marker(out, "REQS") == "yes":
                step = "install"
                _advance(repo, deploy_id, step=step)
                if not _ID_RE.fullmatch(str(deploy_id)):
                    raise DeployFailed("internal error: bad deploy id")
                out = await _exec(place.run, _install_script(target, str(deploy_id)),
                                  INSTALL_TIMEOUT_SECONDS, "the dependency install")
                if "INSTALL_OK" not in out:
                    raise DeployFailed(
                        "the dependency install failed (requirements.txt). Nothing was deployed "
                        f"and {kept}.", log_tail=_tail(out))

            step = "checkout"
            _advance(repo, deploy_id, step=step)
            out = await _exec(place.run, _checkout_script(target if rollback else ref),
                              CHECKOUT_TIMEOUT_SECONDS, "git checkout")
            sha = _marker(out, "SHA")
            if "CHECKOUT_FAIL" in out or not sha:
                raise DeployFailed(f"git could not check out '{ref}'. Nothing was deployed and "
                                   f"{kept}.", log_tail=_tail(out))
            now = datetime.now(timezone.utc).isoformat()
            _record_deploy_baseline(repo, ws, fetch_out, sha, now)
            history = repo.append_deploy(ws.id, sha, ref, now, note)

            step = "restart"
            _advance(repo, deploy_id, step=step, commit_sha=sha)
            try:
                await place.leave()
                await k8s.restart_workspace_deployment(ws.namespace, ws.slug, now)
            except Exception as e:
                logger.warning("deploy restart failed for %s: %s", ws.slug, e)
                raise DeployFailed(
                    f"{sha} is checked out but the restart could not be requested "
                    f"({type(e).__name__}); {kept if place.up else 'the application is not running'}"
                    ". Deploy again.",
                    http_status=502)
        settle({"deployed": True, "ref": ref, "commit_sha": sha, "history": history,
                "deploy_id": str(deploy_id)})

        step = "start"
        _advance(repo, deploy_id, step=step)
        await _watch_start(k8s, health, ws, now, sha, place.up)
        if refresh is not None:
            # A failed first start left "error" on the row; whoever sees this
            # deploy as done must not read that beside it.
            try:
                await refresh(ws.id)
            except Exception as e:
                logger.warning("status of %s not refreshed after its deploy: %s",
                               ws.slug, type(e).__name__)
        repo.update_app_deploy(deploy_id, status="succeeded", step="done")
        _publish_outcome("deployed", ws, deploy_id, ref, note, actor_id, commit_sha=sha)
    except DeployFailed as f:
        logger.info("deploy %s of %s failed at %s: %s", deploy_id, ws.slug, step, f.reason)
        repo.update_app_deploy(deploy_id, status="failed", reason=f.reason,
                               log_tail=f.log_tail or None)
        _publish_outcome("failed", ws, deploy_id, ref, note, actor_id,
                         step=step, reason=f.reason, commit_sha=sha)
        settle(error=f)
    except _Superseded:
        logger.warning("deploy %s of %s was failed as stale; stopping at %s",
                       deploy_id, ws.slug, step)
        settle(error=DeployFailed(STALE_REASON, http_status=409))
    except asyncio.CancelledError:
        # The compute process is stopping. Say so now instead of leaving the
        # row to be failed as stale two minutes later.
        try:
            repo.update_app_deploy(
                deploy_id, status="failed",
                reason=f"{STALE_REASON} (it stopped at the {step} step)")
        except Exception:
            pass
        _publish_outcome("failed", ws, deploy_id, ref, note, actor_id, step=step,
                         reason=f"{STALE_REASON} (it stopped at the {step} step)",
                         commit_sha=sha)
        settle(error=DeployFailed(STALE_REASON, http_status=503))
        raise
    except Exception as e:
        logger.exception("deploy %s of %s crashed at %s", deploy_id, ws.slug, step)
        failure = DeployFailed(f"the deploy failed at the {step} step with an internal error "
                               f"({type(e).__name__})", http_status=500)
        try:
            repo.update_app_deploy(deploy_id, status="failed", reason=failure.reason)
        except Exception:
            pass
        _publish_outcome("failed", ws, deploy_id, ref, note, actor_id,
                         step=step, reason=failure.reason, commit_sha=sha)
        settle(error=failure)
    finally:
        beat.cancel()
