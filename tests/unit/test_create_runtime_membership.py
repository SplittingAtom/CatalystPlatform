"""WS 7645a06e: creating a Runtime scoped to a Foundry Workspace requires membership.

The provisioner injects the scoped Workspace's/Project's secret env vars and mints
a Workspace-scoped serving token into the new pod, so without this gate any
authenticated caller could read another Workspace's secrets by pointing a Runtime
at its repo. Pinned here: member proceeds; non-member / service account is refused
BEFORE the provisioner or any repository write; super-admin passes; scope-less
creates are unchanged; an unparseable clone URL is a 400; the in-process headless
path (membership already enforced by the agent routes) skips the check.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from api.routes import workspaces as ws_routes
from models.compute import RuntimeType, WorkspaceCreate
from services.compute import workspace_membership

ACME_URL = "http://forgejo.example/acme/site.git"
GLOBEX_URL = "http://forgejo.example/globex/site.git"
SETTINGS = SimpleNamespace(
    max_running_per_user=0, max_application_runtimes=0, max_agent_runtimes=0,
    max_model_runtimes=0, max_workspaces_per_user=0, apps_allow_public=True,
)


class FakeForgejo:
    enabled = True
    basic_enabled = False  # no admin basic creds: no clone token is minted

    def __init__(self, members):
        self.members = members  # org -> {username}
        self.asked = []

    async def is_same_person(self, username, email):
        return email == f"{username}@example.com"

    async def is_org_owner(self, org, username):
        return False

    async def _get_json(self, path, sudo=None):
        org, username = path.split("/orgs/")[1].split("/members/")
        self.asked.append((org, username))
        return (204 if username in self.members.get(org, set()) else 404), None


class FakeRepo:
    """Records every call so tests can prove nothing was written/counted."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append(name)
            return 0
        return record


class FakeProvisioner:
    def __init__(self):
        self.resolved = []
        self.provisioned = []

    def resolve_config(self, **kwargs):
        self.resolved.append(kwargs)
        return SimpleNamespace(**kwargs)

    async def create_workspace(self, *, cfg, owner_id):
        self.provisioned.append(cfg)
        return SimpleNamespace(
            slug="made", id=uuid4(), type="development", runtime_id=uuid4(),
            agent_reaction_id=None, agent_correlation_id=None, agent_timeout_seconds=None)


def _user(email="alice@example.com", *, super_admin=False, service_account=False):
    return SimpleNamespace(id=uuid4(), email=email, is_super_admin=super_admin,
                           is_service_account=service_account)


def _payload(**kw):
    return WorkspaceCreate(**{"name": "my-runtime", "type": RuntimeType.DEVELOPMENT, **kw})


@pytest.fixture
def harness(monkeypatch):
    repo, prov = FakeRepo(), FakeProvisioner()
    forgejo = FakeForgejo({"acme": {"alice"}})
    monkeypatch.setattr(ws_routes, "get_repository", lambda: repo)
    monkeypatch.setattr(ws_routes, "get_provisioner", lambda: prov)
    monkeypatch.setattr(ws_routes, "get_compute_settings", lambda: SETTINGS)
    monkeypatch.setattr(ws_routes, "_require_module_edit", lambda _u: None)
    monkeypatch.setattr(ws_routes, "_hydrate_workspace_effective", lambda _u, ws: ws)
    monkeypatch.setattr(ws_routes, "publish_runtime_event", lambda *a, **k: None)
    monkeypatch.setattr(ws_routes, "observe_workspace_counts", lambda _r: None)
    monkeypatch.setattr(workspace_membership, "get_forgejo", lambda: forgejo)
    return SimpleNamespace(repo=repo, prov=prov, forgejo=forgejo)


def _assert_refused_untouched(h):
    assert h.prov.resolved == [] and h.prov.provisioned == []
    assert h.repo.calls == []


class TestPublicPathMembership:
    async def test_member_with_clone_url_proceeds_to_provisioning(self, harness):
        await ws_routes._create_workspace(_payload(project_clone_url=ACME_URL), _user())
        assert len(harness.prov.resolved) == 1
        assert len(harness.prov.provisioned) == 1

    async def test_clone_url_org_is_case_insensitive(self, harness):
        await ws_routes._create_workspace(
            _payload(project_clone_url="http://f.example/ACME/site.git"), _user())
        assert len(harness.prov.provisioned) == 1

    async def test_non_member_with_clone_url_is_403_before_any_side_effect(self, harness):
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(_payload(project_clone_url=GLOBEX_URL), _user())
        assert e.value.status_code == 403
        assert "globex" in e.value.detail
        _assert_refused_untouched(harness)

    async def test_non_member_with_workspace_ref_is_403(self, harness):
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(
                _payload(type=RuntimeType.AGENT, workspace_ref="globex"), _user())
        assert e.value.status_code == 403
        assert "globex" in e.value.detail
        _assert_refused_untouched(harness)

    async def test_member_of_ref_but_not_clone_url_org_is_refused(self, harness):
        # The provisioner takes the Project's secrets from the clone-URL org and the
        # serving token from workspace_ref: BOTH must be the caller's.
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(
                _payload(project_clone_url=GLOBEX_URL, workspace_ref="acme"), _user())
        assert e.value.status_code == 403
        _assert_refused_untouched(harness)

    async def test_super_admin_non_member_proceeds(self, harness):
        await ws_routes._create_workspace(
            _payload(project_clone_url=GLOBEX_URL), _user(super_admin=True))
        assert len(harness.prov.provisioned) == 1
        assert harness.forgejo.asked == []  # admin never touches Forgejo

    async def test_service_account_with_clone_url_is_403(self, harness):
        sa = _user("ci@service-account.local", service_account=True)
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(_payload(project_clone_url=ACME_URL), sa)
        assert e.value.status_code == 403
        _assert_refused_untouched(harness)

    async def test_service_account_is_refused_even_by_email_suffix(self, harness):
        sa = _user("ci@service-account.local")  # flag unset: the email alone identifies it
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(_payload(workspace_ref="acme"), sa)
        assert e.value.status_code == 403

    async def test_forgejo_outage_fails_closed(self, harness, monkeypatch):
        class Down(FakeForgejo):
            async def _get_json(self, path, sudo=None):
                raise RuntimeError("forgejo down")

        monkeypatch.setattr(workspace_membership, "get_forgejo", lambda: Down({}))
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(_payload(project_clone_url=ACME_URL), _user())
        assert e.value.status_code == 403
        _assert_refused_untouched(harness)


class TestUnscopedAndInvalid:
    async def test_no_scope_is_unchanged_and_never_asks_forgejo(self, harness):
        await ws_routes._create_workspace(_payload(), _user())
        assert len(harness.prov.provisioned) == 1
        assert harness.forgejo.asked == []

    async def test_no_scope_service_account_is_unchanged(self, harness):
        sa = _user("ci@service-account.local", service_account=True)
        await ws_routes._create_workspace(_payload(), sa)
        assert len(harness.prov.provisioned) == 1

    async def test_unparseable_clone_url_is_400(self, harness):
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(_payload(project_clone_url="not a url"), _user())
        assert e.value.status_code == 400
        assert "project_clone_url" in e.value.detail
        _assert_refused_untouched(harness)

    async def test_clone_url_with_invalid_org_is_400(self, harness):
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(
                _payload(project_clone_url="http://f.example/bad%20org!/site.git"), _user())
        assert e.value.status_code == 400
        _assert_refused_untouched(harness)


class TestCloneUrlShape:
    """A clone URL that git and the org regex read differently could attribute a row
    to the wrong Project/org, so anything but plain http(s)://host/<org>/<repo> is a 400."""

    @pytest.mark.parametrize("url", [
        "https://git.example/acme/site.git?/globex/site",   # regex sees globex, git clones acme
        "https://git.example/globex/site.git?/acme/site",
        "https://git.example/acme/site.git#/globex/site",
        "https://user:tok@git.example/acme/site.git",
        "https://tok@git.example/acme/site.git",
        "https://git.example/extra/acme/site.git",
        "https://git.example/acme/site/more.git",
        "https://git.example/acme",
        "ssh://git.example/acme/site.git",
        "file:///acme/site.git",
        "https:///acme/site.git",
    ])
    async def test_malformed_clone_url_is_400_and_provisioner_untouched(self, harness, url):
        with pytest.raises(HTTPException) as e:
            await ws_routes._create_workspace(_payload(project_clone_url=url), _user())
        assert e.value.status_code == 400
        assert "project_clone_url" in e.value.detail
        _assert_refused_untouched(harness)

    @pytest.mark.parametrize("url", [
        "https://git.example/acme/site.git",
        "https://git.example/acme/site/",
        "https://git.example/acme/site",
        "http://git.example:3000/acme/site.git",
    ])
    async def test_plain_clone_url_still_passes_for_member(self, harness, url):
        await ws_routes._create_workspace(_payload(project_clone_url=url), _user())
        assert len(harness.prov.provisioned) == 1


class TestHeadlessInProcessPath:
    async def test_headless_in_process_path_skips_the_check(self, harness):
        # core.compute.agent_headless already enforced membership in the agent routes
        # and runs as the Workspace's service account (which has no Forgejo identity).
        sa = _user("agent@service-account.local", service_account=True)
        payload = _payload(type=RuntimeType.AGENT, workspace_ref="globex", agent_prompt="go")
        await ws_routes._create_workspace(
            payload, sa, headless_service_account_id=uuid4())
        assert len(harness.prov.provisioned) == 1
        assert harness.forgejo.asked == []
