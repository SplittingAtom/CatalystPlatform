"""Pod-authored skills → the record (spec fc2ee8af D6 follow-up).

An agent can write skills on its own pod (e.g. with the skill-creator skill) under
``/home/workspace/.pi/skills/<slug>/``. The PV is only Pi's working copy (D4): a skill
that lives there alone is invisible to the Skills library and would not survive a PV
loss. This module asks the pod for every skill dir with its content digest and brings
the record up to date for the PV's owner:

* unknown slug → a new **personal** skill (source ``agent``), enabled for the owner
* the owner's personal skill whose pod copy differs → a new version
* catalog / shared slugs the agent edited → skipped with a reason (rename to publish)

It runs at wake-time materialization and after every turn (fail-soft: a sync problem
never breaks a conversation) and behind ``POST /agents/{id}/skills/sync``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Optional
from uuid import UUID

from core.compute import agent_sessions as sess
from core.compute import agent_skills as sk
from models.agents import AgentSettings, Scope, Skill, SkillScope

logger = logging.getLogger(__name__)

SOURCE_AGENT = "agent"


@dataclass(frozen=True)
class SyncReport:
    created: tuple[str, ...] = ()
    updated: tuple[str, ...] = ()
    skipped: tuple[tuple[str, str], ...] = field(default_factory=tuple)  # (slug, reason)

    @property
    def changed(self) -> bool:
        return bool(self.created or self.updated)

    def notice(self) -> Optional[str]:
        parts = []
        if self.created:
            parts.append(f"saved to your skills: {', '.join(self.created)}")
        if self.updated:
            parts.append(f"new version of your skill{'s' if len(self.updated) > 1 else ''}: {', '.join(self.updated)}")
        return ("Skills from your agent — " + "; ".join(parts)) if parts else None

    def as_dict(self) -> dict[str, Any]:
        return {"created": list(self.created), "updated": list(self.updated),
                "skipped": [{"slug": s, "reason": r} for s, r in self.skipped]}


def _latest_by_slug(rows: list[Skill]) -> dict[str, Skill]:
    """Finest scope wins per slug (personal > workspace > catalog), latest version within a family."""
    rank = {SkillScope.PERSONAL: 2, SkillScope.WORKSPACE: 1, SkillScope.CATALOG: 0}
    out: dict[str, Skill] = {}
    for r in rows:
        if r.deprecated_at is not None:
            continue
        cur = out.get(r.slug)
        if cur is None or (rank[r.scope], r.version) > (rank[cur.scope], cur.version):
            out[r.slug] = r
    return out


async def _stored_digest(store, row: Skill) -> Optional[str]:
    digest = (row.frontmatter or {}).get("digest")
    if isinstance(digest, str) and digest:
        return digest
    if store is None or not row.bundle_ref:
        return None
    from services.compute.agent_skills_routes import load_bundle
    try:
        return sk.bundle_digest(await load_bundle(store, row))
    except Exception as e:  # a corrupt or missing bundle: treat as unknown → re-publish from the pod
        logger.warning("skill %s v%d: stored bundle unreadable (%s)", row.slug, row.version, e)
        return None


def _enable_for_owner(record, user_id: UUID, row: Skill) -> None:
    """A skill the agent wrote for its owner is on for them at once (user-global level)."""
    if (row.frontmatter or {}).get("default_enabled") is True:
        return
    current = record.get_user_settings(user_id, None) or AgentSettings()
    ids = [str(i) for i in (current.enabled_skills or [])]
    if str(row.id) in ids:
        return
    record.upsert_user_settings(user_id, None, current.model_copy(update={"enabled_skills": [UUID(i) for i in ids] + [row.id]}))


async def sync_pod_skills(record, store, scope: Scope, user_id: UUID, client, base: str) -> SyncReport:
    """Bring the record up to date with the skills on the pod (raises PodError when the pod is unreachable)."""
    from services.compute.agent_skills_routes import _insert, _store_bundle
    listing = await sess.pod_request(client, "GET", f"{base}/skills/authored")
    entries = listing.get("skills") if isinstance(listing, dict) else None
    if not isinstance(entries, list):
        return SyncReport()
    known = _latest_by_slug(await asyncio.to_thread(record.list_skills, scope))
    created: list[str] = []; updated: list[str] = []; skipped: list[tuple[str, str]] = []
    for entry in entries:
        slug = str(entry.get("slug") or "") if isinstance(entry, dict) else ""
        if not sk.SLUG_RE.fullmatch(slug):
            continue
        if entry.get("invalid"):
            skipped.append((slug, str(entry["invalid"])))
            continue
        digest = entry.get("digest")
        existing = known.get(slug)
        if existing is not None:
            if existing.scope != SkillScope.PERSONAL or existing.owner_ref != str(scope.principal.id):
                if not entry.get("managed") or digest != await _stored_digest(store, existing):
                    skipped.append((slug, f"'{slug}' is a {existing.scope.value} skill — give your copy another slug to publish it"))
                continue
            if digest == await _stored_digest(store, existing):
                continue
        try:
            detail = await sess.pod_request(client, "GET", f"{base}/skills/authored/{slug}")
            meta, files = sk.validate_bundle(detail.get("files") if isinstance(detail, dict) else None)
            if store is None:
                skipped.append((slug, "skill bundle store is not configured")); continue
            # versions are immutable and unique per family, deprecated ones included: continue after the newest
            latest = await asyncio.to_thread(record.latest_skill, SkillScope.PERSONAL, str(scope.principal.id), slug)
            version = (latest.version + 1) if latest is not None else 1
            row = await asyncio.to_thread(_insert, record, scope, skill_scope=SkillScope.PERSONAL, slug=slug, meta=meta, files=files,
                                          version=version, created_by=user_id, source=SOURCE_AGENT)
            row = await _store_bundle(record, row, files)
            if existing is None:
                await asyncio.to_thread(_enable_for_owner, record, user_id, row)
                created.append(slug)
            else:
                updated.append(slug)
        except sk.SkillError as e:
            skipped.append((slug, str(e)))
        except sess.PodError as e:
            skipped.append((slug, f"pod: {e.detail}"))
        except Exception as e:  # one bad skill must not stop the others
            logger.warning("skill sync for %s/%s failed: %s", scope.workspace_ref, slug, e)
            skipped.append((slug, str(getattr(e, "detail", e))[:200]))
    report = SyncReport(created=tuple(created), updated=tuple(updated), skipped=tuple(skipped))
    if report.changed:
        logger.info("skills synced from pod for %s/%s: created=%s updated=%s", scope.workspace_ref, user_id, created, updated)
    return report
