"""A Workspace admin is the owner's own git account, not a look-alike (CAT-388)."""
import asyncio
from types import SimpleNamespace

import pytest

from services.compute.workspace_membership import is_workspace_admin


class Forgejo:
    enabled = True

    def __init__(self, same):
        self.same = same

    async def is_org_owner(self, ref, username):
        return True

    async def is_same_person(self, username, email):
        return self.same


@pytest.mark.parametrize("email,same,expected", [
    ("a.b@example.com", True, True),
    ("a.b@example.com", False, False),
    ("bot@service-account.local", True, False),
])
def test_admin_needs_the_callers_own_account(email, same, expected):
    user = SimpleNamespace(id="u", email=email, is_super_admin=False)
    assert asyncio.run(is_workspace_admin("ws", user, lambda: Forgejo(same))) is expected
