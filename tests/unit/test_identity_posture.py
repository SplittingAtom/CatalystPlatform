"""L5: startup warning + health detail for the identity provider's signup posture."""

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.identity import posture

pytestmark = pytest.mark.asyncio


def _provider(result):
    p = MagicMock()
    p.signup_posture = AsyncMock(return_value=result)
    return p


async def test_logs_warning_when_autoconfirm_on(caplog):
    prov = _provider({"autoconfirm": True, "signup_disabled": True,
                      "warnings": ["autoconfirm is ON: CAT-203 linking trusts email_confirmed_at"]})
    with caplog.at_level(logging.WARNING):
        await posture.log_identity_posture_at_startup(prov)
    assert any("autoconfirm" in r.message and r.levelno >= logging.WARNING for r in caplog.records)


async def test_quiet_when_safe(caplog):
    prov = _provider({"autoconfirm": False, "signup_disabled": True, "warnings": []})
    with caplog.at_level(logging.WARNING):
        await posture.log_identity_posture_at_startup(prov)
    assert not caplog.records


async def test_provider_without_posture_is_skipped():
    await posture.log_identity_posture_at_startup(object())  # must not raise


async def test_failure_is_logged_not_raised(caplog):
    prov = MagicMock()
    prov.signup_posture = AsyncMock(side_effect=RuntimeError("boom"))
    with caplog.at_level(logging.WARNING):
        await posture.log_identity_posture_at_startup(prov)
    assert any("posture" in r.message.lower() for r in caplog.records)


async def test_detail_for_health_endpoint():
    prov = _provider({"autoconfirm": True, "signup_disabled": False, "warnings": ["w"]})
    assert (await posture.posture_detail(prov))["autoconfirm"] is True
    assert await posture.posture_detail(object()) is None
