"""Events of Foundry's own agents and of Reactions, and the agents:* streams.

Kept apart because these agents are being retired (CAT-388, CAT-401). When a
publisher goes, ``test_event_catalog.py`` names the entries to delete here.
"""

from __future__ import annotations

from typing import Any

from core import event_types as et
from core.event_catalog.foundry import runtime_event
from core.event_catalog.model import PERSON_ID, WORKSPACE, EventType, Field as F, sample_id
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
    _agent("compute.runtime.agent.session.created", "A session with an agent was created.",
           _RUN, F("event", _EVENT, "agent.session.created"), _SESSION,
           F("forked_from", "The session it was copied from", sample_id(53), optional=True)),
    _agent("compute.runtime.agent.budget.exceeded", "A call was refused because the agent "
           "used its monthly tokens.",
           F("run_id", "Always \"-\"", "-"), F("event", _EVENT, "agent.budget.exceeded"),
           F("used", "Tokens used this month", 100000), F("quota", "The quota", 100000)),
)

# -- agent.* on events:compute. They carry no Workspace: super-admins only. --

_TOOL_FIELDS = (F("session_id", "The session", sample_id(52), optional=True),
                F("approval_id", "The request", "example-approval", optional=True),
                F("tool", "Name of the tool", "bash"),
                F("decided_by", "Who decided", PERSON_ID, optional=True, nullable=True))


def _unscoped(event_type: str, description: str, *fields: F) -> EventType:
    return _agent(event_type, description, *fields, scoped=False)


def _mcp(event_type: str, description: str, *fields: F) -> EventType:
    return runtime_event(
        event_type, description, actor=_USER, scoped=False, subject_type="workspace", subject=WORKSPACE,
        subject_description="The Workspace",
        fields=(F("workspace_ref", "The Workspace", WORKSPACE),
                F("runtime_type", "Always \"agent\"", "agent"), *fields))


_REGISTRATION = F("registration_id", "The registered server", sample_id(54), optional=True)
_SERVER = F("name", "Its name", "example-server", optional=True)
_CONNECTION = F("connection_id", "The connection", sample_id(55), optional=True)

_AGENT = (
    _unscoped("agent.runtime.woke", "An agent's Runtime was started for a call.",
              F("wake_ms", "How long that took, in milliseconds", 1200), F("reason", "Why", "invocation")),
    _unscoped("agent.runtime.hibernated", "An agent's Runtime was stopped because it was idle.",
           F("reason", "Why", "idle"), F("idle_seconds", "How long it had been idle", 3600)),
    _unscoped("agent.runtime.materialized", "The agent's files and settings were written to its "
           "Runtime. Names and counts only; more keys than listed here.",
           F("reason", "Why", "wake"), _SESSION,
           F("agents", "Names of the agents", ["example-agent"], optional=True),
           F("written", "Files written", 2), F("removed", "Files removed", 0)),
    _unscoped("agent.tool.approved", "Somebody allowed an agent to use a tool.", *_TOOL_FIELDS),
    _unscoped("agent.tool.denied", "An agent was refused a tool.", *_TOOL_FIELDS,
           F("reason", "Why, when nobody decided", "args_hash mismatch", optional=True)),
    _unscoped("agent.tool.expired", "Nobody answered an agent's request in time; it was refused.",
           *_TOOL_FIELDS),
    _mcp("agent.mcp.connected", "Somebody connected an MCP server to their agent. Never carries a "
         "credential.", _REGISTRATION, _SERVER, _CONNECTION,
         F("auth_kind", "api_key or oauth", "oauth"), F("tools", "Number of tools", 12)),
    _mcp("agent.mcp.tools_changed", "The tools of a connected MCP server changed.",
         _REGISTRATION, _SERVER, _CONNECTION, F("changed", "Tools that changed", ["example_tool"]),
         F("added", "New tools", ["new_tool"], optional=True),
         F("removed", "Tools that are gone", ["old_tool"], optional=True),
         F("detected", "\"wake\" when found while starting", "wake", optional=True)),
    _mcp("agent.mcp.revoked", "A connection to an MCP server was removed.",
         _REGISTRATION, _SERVER, _CONNECTION,
         F("reason", "Why, when the registration was deleted", "registration deleted", optional=True)),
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
