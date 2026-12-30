"""Events of Foundry's own agents and of Reactions, and the agents:* streams.

Kept apart because these agents are being retired (CAT-388, CAT-401). When a
publisher goes, ``test_event_catalog.py`` names the entries to delete here.
"""

from __future__ import annotations

from typing import Any

from core import event_types as et
from core.event_catalog.foundry import runtime_event
from core.event_catalog.model import EventType, Field as F, sample_id
from models.events import ActorType

_USER = ActorType.USER



def _agent(event_type: str, description: str, *fields: F, **kw: Any) -> EventType:
    return runtime_event(event_type, description, *fields, runtime_type="agent", **kw)


# -- compute.runtime.*: runs of an agent Runtime ----------------------------

_REACTION = F("reaction_id", "The Reaction that started it", sample_id(50), nullable=True)
_CAUSE = F("correlation_id", "Correlation id of the event that started it", sample_id(99), nullable=True)
_CONTAINER = F("runtime_id", "The container definition it was started from", sample_id(41))
_OUTCOME = (_CONTAINER, _REACTION, _CAUSE,
            F("exit_code", "Exit code of the run", 0, optional=True),
            F("duration_seconds", "How long it ran", 42.5, optional=True))
_RUN = F("run_id", "The run", sample_id(51))
_EVENT = "The event's name inside the agent service"
_SESSION = F("session_id", "The session", sample_id(52), optional=True)
_TOKENS = (F("tokens_in", "Tokens in", 120, optional=True), F("tokens_out", "Tokens out", 80, optional=True))
_MS = F("duration_ms", "How long it took, in milliseconds", 4200, optional=True)

_RUNS = (
    _agent("compute.runtime.spawned", "An agent Runtime was started for one run.",
           _CONTAINER, _REACTION, _CAUSE,
           F("timeout_seconds", "How long it may run", 900, optional=True, nullable=True),
           actor=_USER),
    _agent("compute.runtime.started", "The agent started working.",
           _CONTAINER, _REACTION, _CAUSE),
    _agent("compute.runtime.completed", "The agent finished.", *_OUTCOME),
    _agent("compute.runtime.failed", "The agent failed.", *_OUTCOME),
    _agent("compute.runtime.timeout", "The agent ran longer than allowed.", *_OUTCOME),
    _agent("compute.runtime.run_started", "A turn or call of a long-lived agent started.",
           _RUN, F("event", _EVENT, "agent.run.started"), F("kind", "turn or invoke", "turn"),
           _SESSION),
    _agent("compute.runtime.run_completed", "A turn or call of a long-lived agent finished.",
           _RUN, F("event", _EVENT, "agent.run.completed"), _SESSION, *_TOKENS, _MS),
    _agent("compute.runtime.run_failed", "A turn or call of a long-lived agent failed.",
           _RUN, F("event", _EVENT, "agent.run.failed"), _SESSION,
           F("error", "What went wrong", "agent returned 500", optional=True), _MS),
)

# -- agent.* on events:compute. They carry no Workspace: super-admins only. --

def _unscoped(event_type: str, description: str, *fields: F) -> EventType:
    return _agent(event_type, description, *fields, scoped=False)


_AGENT = (
    _unscoped("agent.runtime.woke", "An agent's Runtime was started for a call.",
              F("wake_ms", "How long that took, in milliseconds", 1200), F("reason", "Why", "invocation")),
    _unscoped("agent.runtime.hibernated", "An agent's Runtime was stopped because it was idle.",
           F("reason", "Why", "idle"), F("idle_seconds", "How long it had been idle", 3600)),
    _unscoped("agent.tool.denied", "A headless run was refused a tool.",
              _RUN, F("tool", "Name of the tool", "bash"),
              F("principal", "Always \"service_account\"", "service_account"),
              F("service_account_id", "The Workspace's service account", sample_id(56)),
              F("definition_id", "The agent definition", sample_id(57)),
              F("reason", "Why", "headless auto mode: not allow-listed")),
)

# -- reaction.* on events:system --------------------------------------------


def _reaction(event_type: str, description: str, *fields: F, actor: ActorType = _USER) -> EventType:
    return EventType(event_type, "events:system", description, source="reaction-dispatcher",
                     module="reactions", subject_type="reaction", subject=sample_id(50),
                     subject_description="Id of the Reaction", actor=actor,
                     fields=(F("reaction_id", "The Reaction", sample_id(50)),
                             F("reaction_name", "Its name", "example-reaction"), *fields))


_WHY = (F("reason", "Which limit applied", "budget"),
        F("detail", "In words", "the daily limit is used up", nullable=True))

_REACTIONS = (
    _reaction("reaction.armed", "A Reaction was switched on."),
    _reaction("reaction.disarmed", "A Reaction was switched off."),
    _reaction("reaction.spawned", "A Reaction started an agent.",
              F("runtime_id", "The agent's Runtime", sample_id(40)),
              F("runtime_slug", "Its slug", "example-runtime"),
              F("event_type", "The event that matched", et.INGESTION_COMPLETED),
              F("subject", "What that event was about", "demo.sales.orders")),
    _reaction("reaction.skipped", "An event matched, but a limit kept the agent from starting.", *_WHY),
    _reaction("reaction.tripped", "A Reaction was switched off because it passed its budget.", *_WHY),
)

# -- agents:* ---------------------------------------------------------------


def _message(event_type: str, stream: str, description: str, *fields: F, **kw: Any) -> EventType:
    values: dict[str, Any] = dict(
        source="mcp", module="agents", subject_type="topic", subject="reports.daily",
        subject_description="The topic", actor=_USER, published_by="clients")
    return EventType(event_type, stream, description, fields=fields, **{**values, **kw})


_FREE = F("text", "Free-form: the publisher decides the keys", "Example message", optional=True)

_COORDINATION = (
    _message("agent.result", "agents:results", "An agent started by a Reaction finished. Carries "
             "the correlation id of the event that started it.",
             F("workspace_id", "The agent's Runtime", sample_id(40)),
             F("reaction_id", "The Reaction", sample_id(50), nullable=True),
             F("state", "completed, failed or timeout", "completed"),
             F("exit_code", "Exit code; null when there was none", 0, nullable=True),
             F("output", "What the agent wrote, at most 8000 characters", "Example output"),
             source="agent-runtime", subject_type="agent_result", subject="example-runtime",
             subject_description="Slug of the agent's Runtime", published_by="platform",
             actor=ActorType.AGENT),
    _message(et.AGENT_MESSAGE_POSTED, "agents:messages", "A message to a topic, posted by an agent "
             "or a tool.", _FREE),
    _message(et.AGENT_TASK_CREATED, "agents:tasks", "A task was put on a topic for an agent to take.", _FREE),
    _message(et.AGENT_TASK_COMPLETED, "agents:tasks", "An agent finished a task.", _FREE),
    _message(et.AGENT_RESULT_POSTED, "agents:results", "An agent posted a result.", _FREE),
    _message(et.AGENT_STATUS_UPDATED, "agents:status", "An agent reported its status.", _FREE),
)

EVENTS: tuple[EventType, ...] = (*_RUNS, *_AGENT, *_REACTIONS, *_COORDINATION)
