"""Pydantic models for the Catalyst integration endpoints."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class CatalystStatus(Frozen):
    """What the studio is connected to — drives which UI affordances show."""

    lake_available: bool
    repo_available: bool
    deploy_available: bool
    owner: str | None = None
    repo: str | None = None


class FeatureSource(Frozen):
    """A feature view or ready training dataset the user can import."""

    id: str
    kind: Literal["feature_view", "training_dataset"]
    name: str
    entity: str | None = None
    table: str
    columns: tuple[str, ...] = ()
    description: str | None = None


class ImportRequest(Frozen):
    source_id: str = Field(min_length=1, max_length=200)


class SaveResult(Frozen):
    """Outcome of committing model artifacts to the project repo."""

    repo_path: str
    commit_sha: str | None = None
    files: tuple[str, ...]


class DeployRequest(Frozen):
    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")


class DeploymentInfo(Frozen):
    """Persisted per-model deployment record (deployment.json)."""

    status: Literal["deploying", "healthy", "failed"]
    model_slug: str
    version: int | None = None
    endpoint_url: str | None = None
    api_key: str | None = None  # raw csk_ key — shown once, kept in the model dir
    error: str | None = None
