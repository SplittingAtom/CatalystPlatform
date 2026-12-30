"""Events of Foundry: Model Serving, Runtimes and applications, the Model Gateway."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from core.event_catalog.model import (
    MODEL, PERSON_ID, PROJECT, PROJECT_REF, WORKSPACE, EventType, Field as F, sample_id,
)
from models.events import ActorType

_USER, _SYSTEM = ActorType.USER, ActorType.SYSTEM

# -- events:serving ---------------------------------------------------------

_WORKSPACE = F("workspace", "The Workspace", WORKSPACE)
_PROJECT = F("project", "The project", PROJECT)
_MODEL = F("model", "The model", MODEL)
_SLUG = F("slug", "The model", MODEL)
_VERSION = F("version", "Version of the model", 3)
_DEPLOYMENT = F("deployment_id", "The deployment", sample_id(30))
_ACTION = F("action", "deploy, promote or rollback", "deploy")
_STATUS_FIELDS = (
    _DEPLOYMENT,
    F("previous_status", "Status before", "healthy"),
    F("status", "Status now: healthy, stopped or failed", "failed"),
    F("message", "Why, in words", "The model's container failed."),
)


def _deployment(event_type: str, description: str, *fields: F, **kw: Any) -> EventType:
    values: dict[str, Any] = dict(
        stream="events:serving", source="serving", module="serving", actor=_USER,
        subject_type="model_deployment", subject=sample_id(30),
        subject_description="Id of the deployment", fields=(_WORKSPACE, _PROJECT, _MODEL, *fields))
    return EventType(event_type, description=description, **{**values, **kw})


def _model(event_type: str, description: str, *fields: F) -> EventType:
    return _deployment(event_type, description, subject=sample_id(31),
                       subject_description="Id of the model",
                       fields=(_WORKSPACE, _PROJECT, *fields))


def _key(event_type: str, description: str) -> EventType:
    return _deployment(
        event_type, description, subject=sample_id(32), subject_description="Id of the key",
        fields=(_WORKSPACE,
                F("project", "The project; absent on a Runtime's own token", PROJECT, optional=True),
                F("model", "The model; absent on a Runtime's own token", MODEL, optional=True),
                F("deployment_id", "The deployment; absent on a Runtime's own token", sample_id(30),
                  optional=True),
                F("key_prefix", "First characters of the key, to recognise it by", "example",
                  optional=True),
                F("key_name", "Name of the key", "example-key", optional=True),
                F("kind", "\"instance_token\" on a Runtime's own token, else absent",
                  "instance_token", optional=True),
                F("instance_slug", "The Runtime, on a Runtime's own token", "example-runtime",
                  optional=True)))


_SERVING = (
    _model("serving.model.registered", "A model was registered.", _SLUG,
           F("name", "Its display name", "Demand forecast")),
    _model("serving.model.deleted", "A model was deleted.", _SLUG),
    _model("serving.version.registered", "A version of a model was registered.", _SLUG, _VERSION,
           F("flavor", "Library the model was made with", "sklearn")),
    _model("serving.artifact.fetched_from_runtime", "A model file was copied from a Runtime and "
           "registered as a version.", _MODEL,
           F("runtime_id", "The Runtime it came from", sample_id(40)),
           F("path", "The file in the Runtime", "models/model.pkl"), _VERSION,
           F("bytes", "Size of the file", 20480)),
    _deployment("serving.deployment.created", "A model got its first deployment. It does not serve "
                "yet: serving.deployment.deployed or .failed follows.", _VERSION,
                F("auth_mode", "Who may call it: api_key or public", "api_key"),
                F("access", "Who may see it: workspace or private", "workspace", optional=True)),
    _deployment("serving.deployment.deployed", "A deploy or promote finished, and the new version "
                "serves.", _DEPLOYMENT, _VERSION, _ACTION),
    _deployment("serving.deployment.rolled_back", "A rollback finished, and the earlier version "
                "serves.", _DEPLOYMENT, _VERSION,
                F("action", "Always \"rollback\"", "rollback")),
    _deployment("serving.deployment.failed", "A deploy, promote or rollback did not finish, or a "
                "registration that was to deploy failed before that, in the validation for example. "
                "If an earlier version was serving, it still is.",
                F("deployment_id", "The deployment; absent when there was none yet", sample_id(30),
                  optional=True),
                F("version", "Version of the model; absent when none was stored", 3, optional=True),
                F("registration_id", "The registration, when it ended before a deploy started",
                  sample_id(33), optional=True),
                _ACTION,
                F("error", "What went wrong, at most 500 characters",
                  "The model's container did not become ready."),
                subject_description="Id of the deployment, or of the model when there is none yet"),
    _deployment("serving.deployment.unhealthy", "A model that was serving no longer is: its "
                "container stopped, failed or is gone.", *_STATUS_FIELDS, actor=_SYSTEM),
    _deployment("serving.deployment.status_changed", "The status of a deployment changed, "
                "recovery included. For problems only, use serving.deployment.unhealthy.",
                *_STATUS_FIELDS, actor=_SYSTEM),
    _deployment("serving.deployment.deleted", "A deployment was deleted."),
    _deployment("serving.deployment.auth_mode_changed", "Who may call the model changed.",
                F("auth_mode", "api_key or public", "public"),
                F("confirmed_by", "Who confirmed making it public; empty otherwise", PERSON_ID)),
    _deployment("serving.deployment.access_changed", "Who may see the deployment, or its owner, "
                "changed.",
                F("access", "workspace or private", "workspace"),
                F("previous", "The value before", "private"),
                F("owner_id", "The new owner, on a transfer", sample_id(2), optional=True),
                F("previous_owner_id", "The former owner, on a transfer", PERSON_ID, optional=True)),
    _deployment("serving.deployment.settings_changed", "The request log of a deployment was "
                "switched or its sampling changed.",
                F("logging_enabled", "Whether requests are logged", True),
                F("sampling_pct", "Share of the requests logged, in percent", 10)),
    _key("serving.key.created", "A key to call a model was created. Never carries the key."),
    _key("serving.key.revoked", "A key to call a model was revoked."),
)

# -- events:compute: Runtimes -----------------------------------------------

def runtime_event(event_type: str, description: str, *fields: F,
                  runtime_type: str = "development", **kw: Any) -> EventType:
    values: dict[str, Any] = dict(
        stream="events:compute", source="compute", module="compute", actor=_SYSTEM,
        subject_type="runtime", subject="example-runtime", subject_description="Slug of the Runtime",
        fields=(F("workspace_id", "Id of the Runtime (the older name for it, not a Foundry "
                  "Workspace)", sample_id(40)),
                F("runtime_type", "development, application, model or agent", runtime_type),
                *fields))
    return EventType(event_type, description=description, **{**values, **kw})


_CONTAINER = F("runtime_id", "The container definition it was started from", sample_id(41))
_REASON = F("reason", "Why, when the platform did it", "idle", optional=True)
_IDLE = F("idle_seconds", "How long it had been idle", 3600, optional=True)
_PROCESSES = F("processes", "Processes affected", 4)

_RUNTIMES = (
    runtime_event("compute.runtime.created", "A Runtime was created.", _CONTAINER, actor=_USER),
    runtime_event("compute.runtime.ready", "A Runtime is up."),
    runtime_event("compute.runtime.woken", "A hibernated Runtime was started again.", actor=_USER),
    runtime_event("compute.runtime.hibernated", "A Runtime was stopped, by somebody or because it "
                  "was idle. Its files are kept.", _REASON, _IDLE,
                  F("pause_max_minutes", "The longest pause allowed, when that ended",
                    120, optional=True)),
    runtime_event("compute.runtime.deleted", "A Runtime was deleted.", _REASON,
                  F("stopped_at", "When it had stopped", "2026-01-01T00:00:00+00:00", optional=True),
                  F("terminated_at", "When its files became orphaned", "2026-01-01T00:00:00+00:00",
                    optional=True),
                  F("retention_hours", "How long orphaned files are kept", 48, optional=True)),
    runtime_event("compute.runtime.updated", "Settings, access or owner of a Runtime changed.",
                  F("fields", "What changed", ["access_tier"]),
                  F("rolled", "Whether the Runtime was restarted for it", True, optional=True),
                  F("access_tier", "The new access tier", "private", optional=True),
                  F("previous_access_tier", "The tier before", "workspace", optional=True),
                  F("owner_id", "The new owner", sample_id(2), optional=True),
                  F("previous_owner_id", "The former owner", PERSON_ID, optional=True), actor=_USER),
    runtime_event("compute.runtime.paused", "The processes of a Runtime were frozen. It keeps its "
                  "memory.", _PROCESSES,
                  F("full", "Whether every process was frozen", True), actor=_USER),
    runtime_event("compute.runtime.unpaused", "A paused Runtime continues.", _PROCESSES, actor=_USER),
    runtime_event("compute.runtime.unstable", "A Runtime keeps restarting.",
                  F("restart_count", "Restarts so far", 3),
                  F("reason", "Why it last stopped", "OOMKilled", nullable=True),
                  F("window_minutes", "The period the restarts are counted over", 15)),
)

# Published beside the compute.runtime.* event for the same change, with the
# same data and metadata.deprecated set.
_BY_TYPE = {e.event_type: e for e in _RUNTIMES}
_LEGACY = tuple(
    replace(new, event_type=f"workspace.{old}", subject_type="workspace", deprecated=True,
            replaced_by=new.event_type,
            description=f"Older name of {new.event_type}, published beside it for the same "
                        "change. Do not subscribe to both.")
    for old, new in (
        ("created", _BY_TYPE["compute.runtime.created"]),
        ("started", _BY_TYPE["compute.runtime.woken"]),
        ("stopped", _BY_TYPE["compute.runtime.hibernated"]),
        ("hibernated", _BY_TYPE["compute.runtime.hibernated"]),
        ("deleted", _BY_TYPE["compute.runtime.deleted"]),
        ("terminated", _BY_TYPE["compute.runtime.deleted"]),
    )
)

# -- events:compute: applications -------------------------------------------

_DEPLOY_ID = F("deploy_id", "The deploy attempt; absent on a first start", sample_id(42), optional=True)
_REF = F("ref", "The git ref asked for", "main", optional=True)
_COMMIT = F("commit_sha", "The commit", "0123456789abcdef0123456789abcdef01234567", optional=True)
_KIND = F("kind", "deploy, rollback, provision (a first start) or start", "deploy")


def _application(event_type: str, description: str, *fields: F, **kw: Any) -> EventType:
    values: dict[str, Any] = dict(
        stream="events:compute", source="compute", module="compute", actor=_SYSTEM,
        subject_type="application", subject="example-app",
        subject_description="Slug of the application",
        fields=(F("runtime_id", "Id of the application", sample_id(40)),
                F("workspace_id", "The same id under its older name", sample_id(40)),
                F("runtime_type", "Always \"application\"", "application"),
                F("name", "Its name", "Example app", nullable=True),
                F("project_ref", "Its project, as workspace/project", PROJECT_REF, nullable=True),
                F("workspace_ref", "Its Workspace", WORKSPACE, nullable=True), *fields))
    return EventType(event_type, description=description, **{**values, **kw})


_APPLICATIONS = (
    _application("compute.application.deployed", "A deploy or rollback of an application finished, "
                 "or a new application became ready.", _KIND, _DEPLOY_ID, _REF, _COMMIT, actor=_USER),
    _application("compute.application.failed", "A deploy or rollback of an application failed, or "
                 "it never became ready.", _KIND, _DEPLOY_ID, _REF, _COMMIT,
                 F("step", "The step that failed", "start"),
                 F("reason", "Why, at most 500 characters",
                   "The application did not answer on its port."), actor=_USER),
    _application("compute.application.unhealthy", "An application that was serving crashed or keeps "
                 "restarting.",
                 F("reason", "Why, at most 500 characters", "the application keeps restarting"),
                 F("restart_count", "Restarts so far", 3, optional=True),
                 F("window_minutes", "The period the restarts are counted over", 15, optional=True)),
)

# -- events:compute: environment variables ----------------------------------


def _envvar(event_type: str, description: str) -> EventType:
    return EventType(
        event_type, "events:compute", description, source="compute", module="compute", actor=_USER,
        scoped=False, subject_type="envvar", subject=f"workspace:{WORKSPACE}:EXAMPLE_SETTING",
        subject_description="level:scope:key",
        fields=(F("scope_level", "platform, workspace or project", "workspace"),
                F("scope_ref", "Which Workspace or project", WORKSPACE, nullable=True),
                F("key", "Name of the variable", "EXAMPLE_SETTING"),
                F("type", "plain or secret", "plain")))


_ENVVARS = (
    _envvar("compute.envvar.created", "An environment variable was created. Never carries the value."),
    _envvar("compute.envvar.updated", "An environment variable was changed. Never carries the value."),
    _envvar("compute.envvar.deleted", "An environment variable was deleted."),
    EventType("compute.envvar.injected", "events:compute", "A Runtime started with environment "
              "variables. Never carries the values.", source="compute", module="compute",
              scoped=False, actor=_USER, subject_type="workspace", subject="example-runtime",
              subject_description="Slug of the Runtime",
              fields=(F("workspace_id", "Id of the Runtime", sample_id(40)),
                      F("instance_id", "The same id", sample_id(40)),
                      F("keys", "Names of the variables", ["EXAMPLE_SETTING"]))),
)

# -- events:models: the Model Gateway ---------------------------------------

_ATTRIBUTION = (
    F("workspace", "Slug of the Runtime that called; empty when unknown", "example-runtime"),
    F("instance_id", "Id of that Runtime; empty when unknown", sample_id(40)),
    F("owner_id", "Its owner; empty when unknown", PERSON_ID),
    F("owner_name", "The owner's name; empty when unknown", "Example User"),
)


def _gateway(event_type: str, description: str, *fields: F, subject: str = "example-model",
             about: str = "Name the model was called by", attributed: bool = True,
             actor: ActorType = _USER) -> EventType:
    return EventType(event_type, "events:models", description, source="models-adapter",
                     module="models", subject_type="model", subject=subject,
                     subject_description=about, actor=actor,
                     fields=(*(_ATTRIBUTION if attributed else ()), *fields))


_ALIAS = F("alias", "Name the model was called by", "example-model")
_RESOLVED = F("resolved_model", "The model that answered", "provider/example-model", optional=True)
_LATENCY = F("latency_ms", "How long it took, in milliseconds", 840.0, optional=True)

_MODELS = (
    _gateway("models.request.completed", "A call through the Model Gateway succeeded.", _ALIAS,
             F("prompt_tokens", "Tokens in", 120), F("completion_tokens", "Tokens out", 80),
             F("total_tokens", "Both", 200), F("status_code", "HTTP status", 200),
             _RESOLVED, _LATENCY,
             F("cache_hit", "Whether it came from the cache", False, optional=True),
             F("empty_completion", "Whether the answer was empty", False, optional=True),
             F("body_preview", "Start of the text, only when the gateway is set to record it",
               {"output": "Example text"}, optional=True)),
    _gateway("models.request.failed", "A call through the Model Gateway failed. Refusals for too "
             "many requests are counted in models.rate_limited instead.", _ALIAS,
             F("status_code", "HTTP status; 0 when there was none", 500),
             F("error_class", "Kind of error", "InternalServerError"), _RESOLVED, _LATENCY,
             F("retry_after", "Seconds to wait, when the provider said so", 30, optional=True),
             F("error_detail", "What the provider answered", "The provider did not answer.",
               optional=True)),
    _gateway("models.rate_limited", "A key made too many requests. Sent once per key and minute.",
             F("minute", "The minute, counted from 1970", 29474190),
             F("count", "Requests refused in it", 14),
             subject="example-key", about="Alias of the key"),
    _gateway("models.quota.warning", "A Runtime used 80% of its token quota. Sent once.",
             F("workspace", "Slug of the Runtime", "example-runtime"),
             F("used_tokens", "Tokens used", 80000), F("quota_tokens", "The quota", 100000),
             F("threshold_pct", "The share that was passed", 80),
             subject="example-runtime", about="Slug of the Runtime", attributed=False,
             actor=_SYSTEM),
    _gateway("models.key.minted", "A Model Gateway key was issued. Never carries the key.",
             F("key_type", "Kind of key", "instance"), subject=sample_id(43), about="Id of the key"),
    _gateway("models.key.revoked", "A Model Gateway key was revoked.",
             F("key_type", "Kind of key", "instance"), subject=sample_id(43), about="Id of the key"),
)

EVENTS: tuple[EventType, ...] = (
    *_SERVING, *_RUNTIMES, *_LEGACY, *_APPLICATIONS, *_ENVVARS, *_MODELS)
