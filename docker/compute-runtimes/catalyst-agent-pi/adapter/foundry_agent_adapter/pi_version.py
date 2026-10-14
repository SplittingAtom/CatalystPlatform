"""Probe the installed Pi CLI version and compare it to the required minimum."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
DEFAULT_PROBE_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class PiVersion:
    version: str | None
    ok: bool
    error: str | None


def _parse(version: str) -> tuple[int, int, int]:
    m = _VERSION_RE.match(version.strip())
    if not m:
        raise ValueError(f"not a semantic version: {version!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def version_satisfies(actual: str, minimum: str) -> bool:
    """True when ``actual`` >= ``minimum`` (major.minor.patch; pre-release tags ignored)."""
    return _parse(actual) >= _parse(minimum)


async def probe_pi_version(
    pi_bin: str, *, minimum: str, timeout_s: float = DEFAULT_PROBE_TIMEOUT_S
) -> PiVersion:
    """Run ``pi --version``; never raises — failures are returned in the result."""
    try:
        proc = await asyncio.create_subprocess_exec(
            pi_bin, "--version",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except (OSError, ValueError) as e:
        return PiVersion(version=None, ok=False, error=f"cannot execute {pi_bin!r}: {e}")
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return PiVersion(version=None, ok=False, error=f"{pi_bin} --version timed out after {timeout_s}s")
    if proc.returncode != 0:
        detail = err.decode("utf-8", "replace").strip()
        return PiVersion(version=None, ok=False, error=f"{pi_bin} --version exit {proc.returncode}: {detail}")
    version = out.decode("utf-8", "replace").strip().splitlines()[-1] if out.strip() else ""
    try:
        ok = version_satisfies(version, minimum)
    except ValueError as e:
        return PiVersion(version=version or None, ok=False, error=str(e))
    error = None if ok else f"pi {version} is older than the required minimum {minimum}"
    return PiVersion(version=version, ok=ok, error=error)
