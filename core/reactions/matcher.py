"""Match an EventEnvelope against a Reaction's match rules (spec 0caa3c5e P2).

Stream membership is decided by *which stream the dispatcher read from*; this
module applies the finer filters: event_types, subject_glob, actor_filter.
"""

from __future__ import annotations

from fnmatch import fnmatch

from models.events import EventEnvelope
from models.reactions import ReactionMatch


def matches(envelope: EventEnvelope, rule: ReactionMatch) -> bool:
    # event_types: empty = any
    if rule.event_types and envelope.event_type not in rule.event_types:
        return False

    # subject_glob: fnmatch over the subject identifier
    if rule.subject_glob and not fnmatch(envelope.subject.identifier or "", rule.subject_glob):
        return False

    # actor_filter: match the actor TYPE (user|agent|system|service_account) or
    # an exact actor id. Lets a Reaction fire only on human actions, or only on
    # agent-authored results (for cascades).
    if rule.actor_filter:
        af = rule.actor_filter
        actor_type = getattr(envelope.actor.type, "value", envelope.actor.type)
        if af != actor_type and af != envelope.actor.id:
            return False

    # data_equals: every key must equal the event's data[key] (string-compared).
    # Enables deterministic cascade chaining — a stage matches ONLY the previous
    # stage's output, e.g. data_equals={"reaction_id": "<prev reaction id>"} on
    # agents:results/agent.result. No match on the final stage's output → the
    # chain terminates (no loop).
    if rule.data_equals:
        data = envelope.data or {}
        for k, v in rule.data_equals.items():
            if str(data.get(k)) != str(v):
                return False

    return True
