"""8ab9f985 ac-3: a Reaction's dispatch may name a published agent_definitions id; the dispatcher then runs
it headlessly under the Workspace service account instead of spawning a batch Container."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from core.reactions.dispatcher import ReactionDispatcher
from models.events import Actor, ActorType, EventEnvelope, Subject
from models.reactions import ReactionDispatch, ReactionRuntime


def test_runtime_model_accepts_a_definition_target_with_a_workspace():
    rt = ReactionRuntime(agent_definition_id=uuid4(), workspace_ref="foundry-demo")
    assert rt.container_slug == "opencode-agent"  # untouched default for the batch path
    with pytest.raises(ValidationError, match="workspace_ref is required"):
        ReactionRuntime(agent_definition_id=uuid4())
    with pytest.raises(ValidationError):
        ReactionRuntime(agent_definition_id=uuid4(), workspace_ref="Bad Space")
    d = ReactionDispatch(prompt_template="Profile {{subject.identifier}}", runtime=rt)
    assert d.runtime.agent_definition_id == rt.agent_definition_id


async def test_dispatcher_routes_a_definition_target_to_the_headless_invoke(monkeypatch):
    calls = []
    ws = SimpleNamespace(id=uuid4(), slug="hl1")
    async def fake_invoke(**kw):
        calls.append(kw); return {"runtime_id": str(ws.id), "run_id": str(uuid4()), "status": "completed_denied", "denials": ["write"]}
    import services.compute.agent_headless as h
    monkeypatch.setattr(h, "invoke_definition_headless", fake_invoke)
    import core.reactions.dispatcher as dmod
    owner_email = "alice@example.com"
    monkeypatch.setattr(dmod, "_owner_principal", lambda oid: SimpleNamespace(id=oid, email=owner_email, is_super_admin=False))
    compute = SimpleNamespace(get_workspace=lambda wid: ws if wid == ws.id else None)
    disp = ReactionDispatcher(reaction_repo=SimpleNamespace(_connection_string="x"), compute_repo=compute, provisioner=object(), hub=object())
    did = uuid4()
    reaction = SimpleNamespace(id=uuid4(), name="profile", owner_id=uuid4(),
                               dispatch=ReactionDispatch(prompt_template="Profile {{subject.identifier}} now", runtime=ReactionRuntime(agent_definition_id=did, workspace_ref="acme")))
    env = EventEnvelope(event_type="table.created", source="catalog-service", correlation_id="corr-1",
                        actor=Actor(type=ActorType.USER, id="u1", name="alice"),
                        subject=Subject(type="table", identifier="sales.raw.orders", catalog="sales", namespace="raw"), data={})
    out = await disp._spawn(reaction, env)
    assert out is ws
    kw = calls[0]
    assert kw["definition_id"] == did and kw["workspace_ref"] == "acme" and kw["source"] == "reaction" and kw["correlation_id"] == "corr-1"
    assert kw["user"].id == reaction.owner_id and "sales.raw.orders" in kw["input_text"]
    assert kw["user"].email == owner_email  # the real owner: the helper re-checks their membership on every dispatch


def test_dispatch_with_a_definition_id_serializes_to_json_for_the_record():
    import json
    d = ReactionDispatch(prompt_template="x", runtime=ReactionRuntime(agent_definition_id=uuid4(), workspace_ref="acme"))
    stored = json.dumps(d.model_dump(mode="json"))  # the repository stores dispatch as JSON (UUID must be a string)
    assert json.loads(stored)["runtime"]["agent_definition_id"] == str(d.runtime.agent_definition_id)
    assert ReactionDispatch(**json.loads(stored)).runtime.agent_definition_id == d.runtime.agent_definition_id
