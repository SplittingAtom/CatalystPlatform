"""One `pi --mode rpc` subprocess: strict JSONL over stdio (Pi RPC docs).

Responsibilities: spawn, id-correlated commands, fan-out of session events to
subscribers, routing of `extension_ui_request` records to a handler, and
orderly/unexpected exit handling. Stdout is split on LF only (never on Unicode
separators); stderr is logged, never parsed. A dead process fails every
pending command and every subscriber with a `process_exit` event.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping, Optional

logger = logging.getLogger(__name__)

STDOUT_LIMIT = 64 * 1024 * 1024  # one JSON record per line; tool results can be large
DEFAULT_COMMAND_TIMEOUT_S = 60.0
CLOSE_GRACE_S = 5.0


class PiProcessError(RuntimeError):
    """The Pi process is not running or could not be started."""


class PiRpcError(RuntimeError):
    """Pi rejected a command (``success: false``)."""


UiHandler = Callable[[dict[str, Any]], Awaitable[None]]


class PiProcess:
    def __init__(self, pi_bin: str, args: list[str], *, cwd: Path, env: Mapping[str, str]) -> None:
        self.pi_bin = pi_bin
        self.args = list(args)
        self.cwd = Path(cwd)
        self.env = dict(env)
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._pending: dict[str, asyncio.Future] = {}
        self._subscribers: set[asyncio.Queue] = set()
        self._ui_handler: Optional[UiHandler] = None
        self._ids = itertools.count(1)
        self._write_lock = asyncio.Lock()
        self._background: set[asyncio.Task] = set()
        self._failed = False
        self._closed = False
        self.exit_code: Optional[int] = None

    # ---- lifecycle --------------------------------------------------------
    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None and not self._closed

    async def start(self) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                self.pi_bin, *self.args, cwd=str(self.cwd), env=self.env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=STDOUT_LIMIT,
            )
        except (OSError, ValueError) as e:
            raise PiProcessError(f"cannot start pi ({self.pi_bin}): {e}") from e
        self._reader_task = asyncio.create_task(self._read_stdout(), name="pi-stdout")
        self._stderr_task = asyncio.create_task(self._read_stderr(), name="pi-stderr")

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), CLOSE_GRACE_S)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
        for task in (self._reader_task, self._stderr_task):
            if task is not None and task is not asyncio.current_task():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self._fail_all(PiProcessError("pi process closed"))

    # ---- I/O ----------------------------------------------------------------
    async def _write(self, record: dict[str, Any]) -> None:
        if not self.alive or self._proc is None or self._proc.stdin is None:
            raise PiProcessError("pi process is not running")
        payload = (json.dumps(record) + "\n").encode("utf-8")
        async with self._write_lock:
            try:
                self._proc.stdin.write(payload)
                await self._proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, RuntimeError) as e:
                raise PiProcessError(f"pi stdin closed: {e}") from e

    async def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        fatal: Optional[str] = None
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                line = line.rstrip(b"\r\n")
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as e:
                    logger.error("pi emitted non-JSON on stdout (%d bytes): %s", len(line), e)
                    continue
                if not isinstance(record, dict):
                    logger.error("pi emitted a non-object record on stdout: %r", type(record).__name__)
                    continue
                self._dispatch(record)
        except asyncio.CancelledError:
            raise
        except ValueError as e:  # record longer than STDOUT_LIMIT: the stream cannot be resynced
            fatal = f"pi stdout record exceeded {STDOUT_LIMIT} bytes: {e}"
        except Exception as e:  # reader must never die silently
            fatal = f"pi stdout reader failed: {e}"
            logger.exception(fatal)
        finally:
            # Once we stop draining stdout, a live Pi would block on a full pipe
            # with nobody noticing: kill it so every waiter learns the truth.
            if fatal and self._proc is not None and self._proc.returncode is None:
                logger.error("%s; killing pi", fatal)
                with contextlib.suppress(ProcessLookupError):
                    self._proc.kill()
            code = await self._proc.wait() if self._proc is not None else None
            self.exit_code = code
            if not self._closed:
                logger.error("pi process exited unexpectedly (exit %s)", code)
            self._fail_all(PiProcessError(fatal or f"pi process exited (exit {code})"))

    async def _read_stderr(self) -> None:
        """Drain stderr in chunks (never line-limited) so Pi can never block on it."""
        assert self._proc is not None and self._proc.stderr is not None
        try:
            while True:
                chunk = await self._proc.stderr.read(65536)
                if not chunk:
                    break
                for line in chunk.decode("utf-8", "replace").splitlines():
                    if line.strip():
                        logger.warning("pi stderr: %s", line.rstrip())
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("pi stderr reader failed: %s", e)

    def _dispatch(self, record: dict[str, Any]) -> None:
        kind = record.get("type")
        if kind == "response":
            fut = self._pending.pop(str(record.get("id")), None)
            if fut is None:
                logger.warning("pi response without a pending command: %s", record.get("command"))
                return
            if not fut.done():
                fut.set_result(record)
            return
        if kind == "extension_ui_request":
            handler = self._ui_handler
            if handler is None:
                logger.warning("extension_ui_request %s with no handler installed", record.get("method"))
                return
            task = asyncio.create_task(self._safe_ui(handler, record))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            return
        for queue in list(self._subscribers):
            queue.put_nowait(record)

    async def _safe_ui(self, handler: UiHandler, record: dict[str, Any]) -> None:
        try:
            await handler(record)
        except Exception as e:
            logger.exception("extension UI handler failed for %s: %s", record.get("method"), e)

    def _fail_all(self, error: Exception) -> None:
        if self._failed:
            return
        self._failed = True
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(error)
        self._pending.clear()
        exit_record = {"type": "process_exit", "exit_code": self.exit_code, "error": str(error)}
        for queue in list(self._subscribers):
            queue.put_nowait(exit_record)

    # ---- public API -----------------------------------------------------------
    async def command(self, kind: str, *, timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S, **fields: Any) -> Any:
        """Send one command and return its ``data`` (or the record when there is none)."""
        if not self.alive:
            raise PiProcessError("pi process is not running")
        cid = f"c{next(self._ids)}"
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[cid] = fut
        try:
            await self._write({"id": cid, "type": kind, **fields})
            record = await asyncio.wait_for(fut, timeout_s)
        except asyncio.TimeoutError as e:
            self._pending.pop(cid, None)
            raise PiProcessError(f"pi command {kind!r} timed out after {timeout_s}s") from e
        except BaseException:  # includes cancellation
            self._pending.pop(cid, None)
            raise
        if not record.get("success", False):
            raise PiRpcError(str(record.get("error") or f"{kind} failed"))
        return record.get("data", record)

    async def respond_ui(self, request_id: str, **fields: Any) -> None:
        await self._write({"type": "extension_ui_response", "id": request_id, **fields})

    def set_ui_handler(self, handler: Optional[UiHandler]) -> None:
        self._ui_handler = handler

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue]:
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)
