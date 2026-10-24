"""Model Runtime type resolution (spec fb278c86, ticket: mlserver + model type).

Model = headless MLServer pod: no ingress, V2 health readiness, artifact pull
coordinates mandatory, always-on by default, no repo clone, no PVC.
"""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import (
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
)
from services.serving.pull_tokens import pull_token_for, verify_pull_token


def _runtime(supported):
    now = datetime.now(timezone.utc)
    return Runtime(
        id=uuid4(),
        slug="catalyst-mlserver",
        name="MLServer (Model Serving)",
        description=None,
        image="git.atom.splittingatom.io/catalyst-containers/catalyst-mlserver:latest",
        app_port=8080,
        supported_types=supported,
        supports_pause=False,
        source_type=ComputeRuntimeSourceType.BUILTIN,
        source_image=None,
        status=ComputeRuntimeStatus.READY,
        owner_id=None,
        created_at=now,
        updated_at=now,
    )


class _FakeRepo:
    def __init__(self, runtime):
        self._runtime = runtime

    def get_runtime(self, _id):
        return self._runtime

    def get_workspace_by_slug(self, _slug):
        return None


def _provisioner(supported):
    return WorkspaceProvisioner(
        repository=_FakeRepo(_runtime(supported)),
        k8s=object(),
        settings=get_compute_settings(),
    )


def _resolve(p, runtime_type="model", **kw):
    return p.resolve_config(
        name="titanic", description=None, template_id=None,
        runtime_id=uuid4(), runtime_type=runtime_type, package_id=None,
        cpus=None, memory_mb=None, storage_gb=None, requested_slug="mdl-test",
        **kw,
    )


ARTIFACT_KW = {
    "model_artifact_url": "http://serving:8000/internal/serving/artifacts/v-1",
    "model_pull_token": "tok",
    "model_version_label": "v1",
}


class TestModelResolve:
    def test_model_on_model_container_ok(self):
        cfg = _resolve(_provisioner([RuntimeType.MODEL]), **ARTIFACT_KW)
        assert cfg.runtime_type == "model"
        assert cfg.is_model
        assert cfg.app_health_path == "/v2/health/ready"
        assert cfg.always_on is True  # D14: always-on by default
        assert cfg.model_artifact_url == ARTIFACT_KW["model_artifact_url"]

    def test_model_requires_artifact_coordinates(self):
        p = _provisioner([RuntimeType.MODEL])
        with pytest.raises(ValueError) as exc:
            _resolve(p)
        assert "model_artifact_url" in str(exc.value)

    def test_model_rejected_on_dev_container(self):
        p = _provisioner([RuntimeType.DEVELOPMENT])
        with pytest.raises(ValueError) as exc:
            _resolve(p, **ARTIFACT_KW)
        msg = str(exc.value).lower()
        assert "does not support" in msg and "model" in msg

    def test_model_container_rejects_development(self):
        p = _provisioner([RuntimeType.MODEL])
        with pytest.raises(ValueError) as exc:
            _resolve(p, runtime_type="development")
        assert "does not support" in str(exc.value).lower()

    def test_always_on_can_be_disabled_explicitly(self):
        cfg = _resolve(_provisioner([RuntimeType.MODEL]), always_on=False, **ARTIFACT_KW)
        assert cfg.always_on is False

    def test_artifact_fields_dropped_for_other_types(self):
        p = _provisioner([RuntimeType.DEVELOPMENT])
        cfg = _resolve(p, runtime_type="development", **ARTIFACT_KW)
        assert cfg.model_artifact_url is None
        assert cfg.model_pull_token is None


class TestModelPodSpec:
    def test_env_carries_pull_contract_and_skips_clone(self):
        p = _provisioner([RuntimeType.MODEL])
        cfg = _resolve(p, project_clone_url="http://forgejo/acme/churn.git",
                       **ARTIFACT_KW)
        spec = p._build_pod_spec(cfg, slug="mdl-test", token="t")
        assert spec.env_vars["SERVING_ARTIFACT_URL"] == ARTIFACT_KW["model_artifact_url"]
        assert spec.env_vars["SERVING_PULL_TOKEN"] == "tok"
        assert spec.env_vars["SERVING_MODEL_VERSION"] == "v1"
        # Attribution-only project association: never a clone-repo init.
        assert all(ic.name != "clone-repo" for ic in spec.init_containers)


class TestServeReservedSubdomain:
    def test_serve_subdomain_reserved(self):
        p = _provisioner([RuntimeType.DEVELOPMENT, RuntimeType.APPLICATION])
        with pytest.raises(ValueError):
            _resolve(p, runtime_type="application", subdomain="serve")


class TestPullTokens:
    def test_roundtrip(self):
        tok = pull_token_for("secret", "version-1")
        assert verify_pull_token("secret", "version-1", tok)

    def test_scoped_to_version(self):
        tok = pull_token_for("secret", "version-1")
        assert not verify_pull_token("secret", "version-2", tok)

    def test_wrong_key_fails(self):
        tok = pull_token_for("secret", "version-1")
        assert not verify_pull_token("other", "version-1", tok)

    def test_empty_never_verifies(self):
        assert not verify_pull_token("secret", "v", "")
        with pytest.raises(ValueError):
            pull_token_for("", "v")


class TestCloneCommandQuoting:
    def _clone_cmd(self, url, token=None):
        p = _provisioner([RuntimeType.DEVELOPMENT])
        cfg = _resolve(p, runtime_type="development", project_clone_url=url,
                       project_git_token=token)
        spec = p._build_pod_spec(cfg, slug="dev-test", token="t")
        (init,) = [ic for ic in spec.init_containers if ic.name == "clone-repo"]
        return init.command[2]

    def test_clone_url_is_shell_quoted(self):
        cmd = self._clone_cmd("https://git.example/acme/site.git; touch /tmp/pwn #")
        assert "git clone 'https://git.example/acme/site.git; touch /tmp/pwn #' /tmp/repo" in cmd

    def test_token_embedded_url_still_clones(self):
        import shlex
        cmd = self._clone_cmd("https://git.example/acme/site.git", token="abc123")
        assert "git clone https://oauth2:abc123@git.example/acme/site.git /tmp/repo" in cmd
        assert shlex.split(cmd.split("git clone ", 1)[1])[0] == \
            "https://oauth2:abc123@git.example/acme/site.git"
