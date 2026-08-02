"""BFF validation of Run-from-repo panel process config.

provision_runtime forwards app_command / app_port / app_health_path to
compute; the _clean_* validators reject malformed values with a 400 before
the payload leaves the BFF.
"""

import pytest
from fastapi import HTTPException

from services.workspaces.app.routes.instances import (
    _clean_command,
    _clean_health,
    _clean_port,
)


# ── app_command ─────────────────────────────────────────────────────────────

def test_command_passthrough_strips():
    assert _clean_command("  foundry-app-run -- python app.py  ") == \
        "foundry-app-run -- python app.py"


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_command_absent_or_blank_is_none(empty):
    assert _clean_command(empty) is None


def test_command_too_long_is_400():
    with pytest.raises(HTTPException) as exc:
        _clean_command("x" * 4001)
    assert exc.value.status_code == 400


# ── app_port ────────────────────────────────────────────────────────────────

def test_port_passthrough_coerces_int():
    assert _clean_port(8501) == 8501
    assert _clean_port("8501") == 8501


@pytest.mark.parametrize("empty", [None, ""])
def test_port_absent_is_none(empty):
    assert _clean_port(empty) is None


@pytest.mark.parametrize("bad", [0, -5, 65536, "abc", 1.5, [8501]])
def test_port_invalid_is_400(bad):
    with pytest.raises(HTTPException) as exc:
        _clean_port(bad)
    assert exc.value.status_code == 400


# ── app_health_path ─────────────────────────────────────────────────────────

def test_health_passthrough():
    assert _clean_health("/_stcore/health") == "/_stcore/health"


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_health_absent_or_blank_is_none(empty):
    assert _clean_health(empty) is None


@pytest.mark.parametrize("bad", ["health", "no-slash", "/" + "x" * 512])
def test_health_invalid_is_400(bad):
    with pytest.raises(HTTPException) as exc:
        _clean_health(bad)
    assert exc.value.status_code == 400
