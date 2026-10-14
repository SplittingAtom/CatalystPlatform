"""Pydantic models for the **Reaction** primitive (spec 0caa3c5e Phase 2).

A Reaction is the missing wire between the Event Hub and Foundry agents:
*when this event happens, wake this agent with this prompt, under these
guardrails*. The event IS the prompt — a template interpolates the
EventEnvelope into the agent's opening instruction, so there is no per-Reaction
glue code.

    Reaction {
      match:      { streams[], event_types[], subject_glob, actor_filter }
      dispatch:   { prompt_template, runtime:{container_slug, model, timeout} }
      guardrails: { dedupe_key, max_concurrency, rate_limit_per_min,
                    budget_tokens, budget_minutes, dead_man }
    }
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, model_validator, field_validator


class ReactionStatus(str, Enum):
    DRAFT = "draft"        # being authored; never dispatches
    ARMED = "armed"        # live; the dispatcher consumes its streams
    DISARMED = "disarmed"  # paused by a human
    TRIPPED = "tripped"    # auto-disarmed by the dead-man switch (budget)


# --------------------------------------------------------------------------- #
# match / dispatch / guardrails
# --------------------------------------------------------------------------- #

class ReactionMatch(BaseModel):
    """Which events wake this Reaction. Empty list/None = 'any'."""

    streams: list[str] = Field(..., min_length=1,
                               description="Valkey streams to consume, e.g. ['events:catalog'].")
    event_types: list[str] = Field(default_factory=list,
                                   description="Match these event_types; empty = any on the stream.")
    subject_glob: Optional[str] = Field(default=None, max_length=512,
                                        description="fnmatch glob over subject.identifier.")
    actor_filter: Optional[str] = Field(default=None, max_length=64,
                                        description="Match actor.type (user|agent|system|service_account) or an exact actor id.")
    data_equals: dict[str, str] = Field(default_factory=dict,
                                        description="Match when event.data[key]==value for ALL pairs. Enables deterministic cascade chaining, e.g. {'reaction_id':'<prev-stage-id>'} to fire only on the previous stage's agent.result.")

    @field_validator("streams")
    @classmethod
    def _cap_streams(cls, v: list[str]) -> list[str]:
        if len(v) > 10:
            raise ValueError("A Reaction may match at most 10 streams")
        return v


class ReactionRuntime(BaseModel):
    """The Agent Runtime the Reaction spawns."""

    container_slug: str = Field(default="opencode-agent", max_length=64,
                                description="Agent-capable Container to run (supported_types must include 'agent').")
    model: Optional[str] = Field(default=None, max_length=64,
                                 description="Optional gateway model override (e.g. catalyst/reasoning).")
    timeout_seconds: int = Field(default=900, ge=30, le=86_400,
                                 description="Wall-clock budget per spawned agent (CATALYST_AGENT_TIMEOUT).")
    # Catalyst Agents D12 (fc2ee8af, ticket 8ab9f985): dispatch to a PUBLISHED agent definition instead of a
    # bare prompt on a batch Container. The rendered prompt_template becomes the headless /invoke input, the
    # definition supplies prompt/model/tools/skills/MCP, and the run executes under the Workspace service
    # account on the Workspace's shared headless Pi pod (auto mode: un-allow-listed tools are denied + logged).
    agent_definition_id: Optional[UUID] = Field(default=None,
                                                description="Published agent_definitions id to run (gallery or workspace scope).")
    workspace_ref: Optional[str] = Field(default=None, max_length=63, pattern=r"^[a-z0-9][a-z0-9._-]{0,62}$",
                                         description="Workspace whose service account + headless pod run the definition (required with agent_definition_id).")

    @model_validator(mode="after")
    def _definition_needs_workspace(self) -> "ReactionRuntime":
        if self.agent_definition_id is not None and not self.workspace_ref:
            raise ValueError("dispatch.runtime.workspace_ref is required when agent_definition_id is set")
        return self


class ReactionDispatch(BaseModel):
    prompt_template: str = Field(..., min_length=1, max_length=20_000,
                                 description="Opening instruction; {{envelope.paths}} interpolate the event.")
    runtime: ReactionRuntime = Field(default_factory=ReactionRuntime)


class ReactionGuardrails(BaseModel):
    """Governance — contain the 3 a.m. retry loop (spec P2 guardrails)."""

    dedupe_key: Optional[str] = Field(default="{{correlation_id}}", max_length=512,
                                      description="Templated key; one spawn per rendered value within the dedupe window. None disables dedupe.")
    dedupe_window_seconds: int = Field(default=3600, ge=1, le=604_800)
    max_concurrency: int = Field(default=1, ge=0, le=100,
                                 description="Max simultaneously-running agents for this Reaction (0 = unlimited).")
    rate_limit_per_min: int = Field(default=0, ge=0, le=10_000,
                                    description="Max spawns per minute (0 = unlimited).")
    budget_tokens: Optional[int] = Field(default=None, ge=0,
                                         description="Cumulative gateway-token budget; exceeding trips the dead-man.")
    budget_minutes: Optional[float] = Field(default=None, ge=0,
                                            description="Cumulative runtime-minute budget; exceeding trips the dead-man.")
    dead_man: bool = Field(default=True,
                           description="Auto-disarm (trip) when a budget is exceeded.")


# --------------------------------------------------------------------------- #
# Reaction
# --------------------------------------------------------------------------- #

class ReactionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    match: ReactionMatch
    dispatch: ReactionDispatch
    guardrails: ReactionGuardrails = Field(default_factory=ReactionGuardrails)
    # Start disarmed by default; arm explicitly (or via the create?armed flag).
    status: ReactionStatus = ReactionStatus.DRAFT


class ReactionUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    match: Optional[ReactionMatch] = None
    dispatch: Optional[ReactionDispatch] = None
    guardrails: Optional[ReactionGuardrails] = None


class Reaction(BaseModel):
    id: UUID
    name: str
    description: Optional[str] = None
    match: ReactionMatch
    dispatch: ReactionDispatch
    guardrails: ReactionGuardrails
    status: ReactionStatus
    disarmed_reason: Optional[str] = None
    # Rolling counters surfaced for the fleet panel (P3).
    spawn_count: int = 0
    last_triggered_at: Optional[datetime] = None
    owner_id: UUID
    owner_name: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
