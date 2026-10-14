from __future__ import annotations

import pytest

from foundry_agent_adapter.pi_version import (
    PiVersion,
    probe_pi_version,
    version_satisfies,
)


@pytest.mark.parametrize(
    "actual,minimum,ok",
    [
        ("0.99.1", "0.99.1", True),
        ("0.99.2", "0.99.1", True),
        ("1.0.0", "0.99.1", True),
        ("0.99.0", "0.99.1", False),
        ("0.87.1", "0.99.1", False),
        ("0.99.2-beta.1", "0.99.1", True),
    ],
)
def test_version_satisfies(actual, minimum, ok):
    assert version_satisfies(actual, minimum) is ok


def test_version_satisfies_rejects_garbage():
    with pytest.raises(ValueError):
        version_satisfies("not-a-version", "0.99.1")


async def test_probe_pi_version_parses_stdout(tmp_path):
    fake = tmp_path / "pi"
    fake.write_text("#!/bin/sh\necho 0.99.2\n")
    fake.chmod(0o755)
    v = await probe_pi_version(str(fake), minimum="0.99.1")
    assert v == PiVersion(version="0.99.2", ok=True, error=None)


async def test_probe_pi_version_too_old(tmp_path):
    fake = tmp_path / "pi"
    fake.write_text("#!/bin/sh\necho 0.87.1\n")
    fake.chmod(0o755)
    v = await probe_pi_version(str(fake), minimum="0.99.1")
    assert v.version == "0.87.1"
    assert v.ok is False
    assert "0.99.1" in (v.error or "")


async def test_probe_pi_version_missing_binary(tmp_path):
    v = await probe_pi_version(str(tmp_path / "missing"), minimum="0.99.1")
    assert v.ok is False
    assert v.version is None
    assert v.error


async def test_probe_pi_version_nonzero_exit(tmp_path):
    fake = tmp_path / "pi"
    fake.write_text("#!/bin/sh\necho boom >&2\nexit 3\n")
    fake.chmod(0o755)
    v = await probe_pi_version(str(fake), minimum="0.99.1")
    assert v.ok is False
    assert "exit 3" in (v.error or "")


async def test_probe_pi_version_timeout(tmp_path):
    fake = tmp_path / "pi"
    fake.write_text("#!/bin/sh\nsleep 5\n")
    fake.chmod(0o755)
    v = await probe_pi_version(str(fake), minimum="0.99.1", timeout_s=0.2)
    assert v.ok is False
    assert "timed out" in (v.error or "")
