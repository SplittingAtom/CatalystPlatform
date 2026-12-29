"""Configuration for the Model Serving control plane (spec fb278c86).

Everything comes from the environment (k8s Deployment env / Helm values),
mirroring services/compute/config.py. Values are read once at startup into an
immutable dataclass.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

_GIB = 1024 * 1024 * 1024


@dataclass(frozen=True)
class ServingConfig:
    # Artifact store (MinIO; the control plane is the SOLE writer — D5)
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_region: str
    artifact_bucket: str
    artifact_max_bytes: int

    # Internal service-to-service token (router config fetch, artifact pulls)
    internal_token: str

    # Forgejo (authz source of truth: org owners / repo permissions)
    forgejo_url: str
    forgejo_admin_token: str

    # Deploy orchestration
    compute_url: str
    max_model_deployments: int
    promote_deadline_seconds: int
    reconcile_interval_seconds: int  # 0 turns the status check off (CAT-383)

    # Public-endpoint double gate, half 1 (Helm). Half 2 is the per-deployment
    # workspace-admin confirmation (D11).
    allow_public: bool

    # Endpoint bases (rendered into sample code / endpoint display)
    external_base: str
    internal_base: str

    # This service's own in-cluster URL (MLServer pods pull artifacts here)
    own_url: str

    # Sandbox validation (D6): every upload load-checks inside the
    # catalyst-mlserver image via a k8s Job before it can be deployed.
    validation_enabled: bool
    validation_image: str
    validation_namespace: str
    validation_deadline_seconds: int
    registry_pull_secret: str


def config_from_env() -> ServingConfig:
    return ServingConfig(
        s3_endpoint=os.getenv("MINIO_ENDPOINT") or os.getenv("S3_ENDPOINT", ""),
        s3_access_key=os.getenv("MINIO_ACCESS_KEY") or os.getenv("S3_ACCESS_KEY", ""),
        s3_secret_key=os.getenv("MINIO_SECRET_KEY") or os.getenv("S3_SECRET_KEY", ""),
        s3_region=os.getenv("S3_REGION", "us-east-1"),
        artifact_bucket=os.getenv("SERVING_ARTIFACT_BUCKET", "serving"),
        artifact_max_bytes=int(os.getenv("SERVING_ARTIFACT_MAX_BYTES", str(_GIB))),
        internal_token=os.getenv("SERVING_INTERNAL_TOKEN", ""),
        forgejo_url=os.getenv(
            "FORGEJO_URL", "http://forgejo-http.catalyst.svc.cluster.local:3000"
        ),
        forgejo_admin_token=os.getenv("FORGEJO_ADMIN_TOKEN", ""),
        compute_url=os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000"),
        max_model_deployments=int(os.getenv("SERVING_MAX_MODEL_DEPLOYMENTS", "5")),
        promote_deadline_seconds=int(
            os.getenv("SERVING_PROMOTE_DEADLINE_SECONDS", "300")
        ),
        reconcile_interval_seconds=int(
            os.getenv("SERVING_RECONCILE_INTERVAL_SECONDS", "30")
        ),
        allow_public=os.getenv("SERVING_ALLOW_PUBLIC", "false").lower() == "true",
        external_base=os.getenv(
            "SERVING_EXTERNAL_BASE", "https://serve.foundry.atom.splittingatom.io"
        ),
        internal_base=os.getenv("SERVING_INTERNAL_BASE", "http://catalyst-serving"),
        own_url=os.getenv("SERVING_OWN_URL", "http://serving:8000"),
        validation_enabled=os.getenv(
            "SERVING_VALIDATION_ENABLED", "true").lower() == "true",
        validation_image=os.getenv(
            "SERVING_VALIDATION_IMAGE",
            "git.atom.splittingatom.io/catalyst-containers/catalyst-mlserver:latest",
        ),
        validation_namespace=os.getenv("SERVING_NAMESPACE", "catalyst"),
        validation_deadline_seconds=int(
            os.getenv("SERVING_VALIDATION_DEADLINE_SECONDS", "180")),
        registry_pull_secret=os.getenv(
            "SERVING_REGISTRY_PULL_SECRET", "forgejo-registry"),
    )
