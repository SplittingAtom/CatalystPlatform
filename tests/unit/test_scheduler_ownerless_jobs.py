"""Review wave5 N2: ownerless jobs (created while auth was off) must not be
editable or inspectable by every contributor/reader - config changes need a
super admin, execution internals a scheduler admin."""

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from models.scheduler import JobType

SUPER = SimpleNamespace(id=uuid4(), is_super_admin=True)
USER = SimpleNamespace(id=uuid4(), is_super_admin=False)
OWNERLESS = SimpleNamespace(owner_id=None, job_type=JobType.INGESTION, config={"source_url": "https://x"})


@pytest.fixture(autouse=True)
def auth_on():
    with patch("api.routes.scheduler.is_auth_enabled", return_value=True):
        yield


def test_contributor_cannot_change_ownerless_config():
    from api.routes.scheduler import _require_config_owner

    with pytest.raises(HTTPException) as exc:
        _require_config_owner(OWNERLESS, USER)
    assert exc.value.status_code == 403


def test_super_admin_can_change_ownerless_config():
    from api.routes.scheduler import _require_config_owner

    _require_config_owner(OWNERLESS, SUPER)


def test_reader_cannot_see_ownerless_internals():
    from api.routes.scheduler import _can_see_job_internals

    with patch("api.routes.scheduler.has_access", return_value=False):
        assert _can_see_job_internals(OWNERLESS, USER) is False


def test_scheduler_admin_sees_ownerless_internals():
    from api.routes.scheduler import _can_see_job_internals

    with patch("api.routes.scheduler.has_access", return_value=True):
        assert _can_see_job_internals(OWNERLESS, USER) is True
