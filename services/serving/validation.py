"""Sandboxed upload validation (spec fb278c86 D6).

Every version — regardless of source — passes a load-check that runs INSIDE
the catalyst-mlserver image (a k8s Job in the platform namespace), so
"validates" means "the exact serving stack can load it": flavor resolution,
the pyfunc dependency fence (requirements satisfiable by the baked image,
offending packages listed), and a real model load. The job pulls the
artifact with a version-scoped token; verdicts come back as a JSON line in
the pod log.

Fail-closed: if the sandbox cannot run, the upload errors — an unvalidated
model never reaches 'valid'.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass

from services.serving.pull_tokens import pull_token_for

logger = logging.getLogger(__name__)

_POLL_SECONDS = 2


@dataclass(frozen=True)
class Verdict:
    ok: bool
    message: str = ""
    implementation: str = ""


class SandboxError(Exception):
    """Infrastructure failure — the verdict is unknown, not negative."""


class SandboxValidator:
    def __init__(self, *, namespace: str, image: str, own_url: str,
                 internal_token: str, deadline_seconds: int = 180,
                 pull_secret: str = "forgejo-registry"):
        self._namespace = namespace
        self._image = image
        self._own_url = own_url
        self._internal_token = internal_token
        self._deadline = deadline_seconds
        self._pull_secret = pull_secret

    def _clients(self):
        from kubernetes import client, config
        try:
            config.load_incluster_config()
        except Exception:
            config.load_kube_config()
        return client.BatchV1Api(), client.CoreV1Api()

    def run(self, version_id: str) -> Verdict:
        """Blocking (call via asyncio.to_thread). Creates the Job, awaits the
        verdict line, always cleans the Job up."""
        from kubernetes import client as k8s

        batch, core = self._clients()
        name = f"serving-validate-{uuid.uuid4().hex[:8]}"
        job = k8s.V1Job(
            metadata=k8s.V1ObjectMeta(
                name=name,
                labels={"app.kubernetes.io/name": "serving-validate",
                        "app.kubernetes.io/part-of": "catalyst"}),
            spec=k8s.V1JobSpec(
                backoff_limit=0,
                active_deadline_seconds=self._deadline,
                ttl_seconds_after_finished=600,
                template=k8s.V1PodTemplateSpec(
                    metadata=k8s.V1ObjectMeta(
                        labels={"app.kubernetes.io/name": "serving-validate"}),
                    spec=k8s.V1PodSpec(
                        restart_policy="Never",
                        image_pull_secrets=[
                            k8s.V1LocalObjectReference(name=self._pull_secret)],
                        containers=[k8s.V1Container(
                            name="validate",
                            image=self._image,
                            command=["python", "/opt/serving/entrypoint.py",
                                     "--validate-remote"],
                            env=[
                                k8s.V1EnvVar(
                                    name="SERVING_ARTIFACT_URL",
                                    value=f"{self._own_url}/internal/serving/artifacts/{version_id}"),
                                k8s.V1EnvVar(
                                    name="SERVING_PULL_TOKEN",
                                    value=pull_token_for(self._internal_token, version_id)),
                            ],
                            resources=k8s.V1ResourceRequirements(
                                requests={"cpu": "250m", "memory": "512Mi"},
                                limits={"memory": "2Gi"}),
                        )],
                    ),
                ),
            ),
        )
        try:
            batch.create_namespaced_job(self._namespace, job)
        except Exception as e:
            raise SandboxError(f"could not start the validation sandbox: {e}")

        try:
            return self._await_verdict(batch, core, name)
        finally:
            try:
                batch.delete_namespaced_job(
                    name, self._namespace, propagation_policy="Background")
            except Exception:
                pass

    def _await_verdict(self, batch, core, name: str) -> Verdict:
        deadline = time.monotonic() + self._deadline + 30
        while time.monotonic() < deadline:
            try:
                job = batch.read_namespaced_job(name, self._namespace)
            except Exception as e:
                raise SandboxError(f"validation sandbox unreadable: {e}")
            status = job.status
            if (status.succeeded or 0) >= 1 or (status.failed or 0) >= 1:
                return self._read_verdict(core, name)
            time.sleep(_POLL_SECONDS)
        raise SandboxError(
            f"validation sandbox did not finish within {self._deadline}s")

    def _read_verdict(self, core, name: str) -> Verdict:
        try:
            pods = core.list_namespaced_pod(
                self._namespace, label_selector=f"job-name={name}")
            if not pods.items:
                raise SandboxError("validation pod vanished before logs")
            log = core.read_namespaced_pod_log(
                pods.items[0].metadata.name, self._namespace, tail_lines=20)
        except SandboxError:
            raise
        except Exception as e:
            raise SandboxError(f"could not read the validation verdict: {e}")

        for line in reversed((log or "").strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    verdict = json.loads(line)
                except json.JSONDecodeError:
                    continue
                return Verdict(
                    ok=bool(verdict.get("ok")),
                    message=str(verdict.get("error") or ""),
                    implementation=str(verdict.get("implementation") or ""))
        raise SandboxError("validation produced no verdict (pod log had no JSON)")
