"""Env-var service: orchestrates validation, envelope encryption, the
resolver, and persistence (WS spec 2e20b90c).

This is the single seam shared by the API routes and the provisioner:
  * ``build_effective`` powers ``GET /api/v1/env/effective`` (secrets masked,
    system tier by name); and
  * ``resolve_for_injection`` powers spin-up injection (real values, admin
    tiers only — the system tier is layered structurally at the pod level).
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

import logging

from core.compute import env_crypto, env_validation, reserved_env
from core.compute.config import ComputeSettings
from core.compute.env_errors import (
    CapExceededError,
    EnvNotFoundError,
    SecretStorageDisabledError,
)
from core.compute.env_repository import EnvVarRepository, RawChainRow
from core.compute.env_resolver import ResolvedEntry, resolve, to_env_maps
from models.env_vars import (
    EffectiveEnvSet,
    EffectiveEnvVar,
    EnvScopeLevel,
    EnvSource,
    EnvTier,
    EnvVar,
    EnvVarCreate,
    EnvVarType,
    EnvVarUpdate,
)

logger = logging.getLogger(__name__)

# Shown in place of a secret value in the effective / This-level views.
SECRET_MASK = "••••••"


def build_injected_view(
    instance_id: str,
    plain: "dict[str, str] | None",
    secret_keys: "list[str] | None",
    system_names: "list[str] | None",
):
    """Assemble the per-instance injected-env view from the live k8s objects.
    Plain admin vars carry values; secret and system vars are masked (None) so
    no secret material or system credential is ever returned.
    """
    from models.env_vars import InjectedEnvEntry, InjectedEnvView

    entries: list[InjectedEnvEntry] = []
    for key in sorted(plain or {}):
        entries.append(InjectedEnvEntry(key=key, type="plain", value=(plain or {})[key]))
    for key in secret_keys or []:
        entries.append(InjectedEnvEntry(key=key, type="secret", value=None))
    for key in sorted(set(system_names or [])):
        entries.append(InjectedEnvEntry(key=key, type="system", value=None))
    return InjectedEnvView(
        instance_id=instance_id, injected=bool(entries), entries=entries
    )


def env_block_size(*blocks: "dict[str, str]") -> int:
    """Approximate byte size of one or more env blocks (keys + values). Used
    for the total merged env-size guard at spin-up."""
    total = 0
    for block in blocks:
        for key, value in block.items():
            total += len(key.encode("utf-8")) + len((value or "").encode("utf-8"))
    return total


class EnvVarService:
    """Business logic over :class:`EnvVarRepository`."""

    def __init__(self, repo: EnvVarRepository, settings: ComputeSettings):
        self._repo = repo
        self._settings = settings

    # ------------------------------------------------------------------
    # Audit + events (metadata only — never the value)
    # ------------------------------------------------------------------

    def _record_mutation(
        self,
        action: str,
        row: EnvVar,
        *,
        actor_id: Optional[UUID],
        actor_email: Optional[str],
    ) -> None:
        """Write the DB audit row and emit the events:compute event. Both are
        best-effort: an audit/event failure must never fail the mutation."""
        try:
            self._repo.log_audit(
                actor_id=actor_id,
                action=action,
                scope_level=row.scope_level,
                scope_ref=row.scope_ref,
                key=row.key,
                var_type=row.type,
            )
        except Exception as e:  # pragma: no cover - defensive
            logger.warning("env-var audit write failed (%s %s): %s", action, row.key, e)
        try:
            from core.event_publishers import publish_envvar_event

            publish_envvar_event(
                f"compute.envvar.{action}",
                scope_level=row.scope_level.value,
                scope_ref=row.scope_ref,
                key=row.key,
                var_type=row.type.value,
                user_id=str(actor_id) if actor_id else "system",
                user_email=actor_email or "system",
            )
        except Exception as e:  # pragma: no cover - publisher already fail-safe
            logger.warning("env-var event publish failed (%s %s): %s", action, row.key, e)

    # ------------------------------------------------------------------
    # Wrapping key
    # ------------------------------------------------------------------

    def _wrapping_key(self) -> bytes:
        try:
            return env_crypto.normalize_key(self._settings.env_wrapping_key)
        except env_crypto.WrappingKeyUnset as e:
            raise SecretStorageDisabledError(
                "secret storage is disabled: no wrapping key configured "
                "(COMPUTE_ENV_WRAPPING_KEY)"
            ) from e

    # ------------------------------------------------------------------
    # This-level reads
    # ------------------------------------------------------------------

    def list_owned(self, scope_level: EnvScopeLevel, scope_ref: Optional[str]) -> list[EnvVar]:
        ref = env_validation.normalize_scope_ref(scope_level, scope_ref)
        return self._repo.list_owned(scope_level, ref)

    def get(self, env_id: UUID) -> EnvVar:
        row = self._repo.get(env_id)
        if row is None:
            raise EnvNotFoundError(f"env var {env_id} not found")
        return row

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------

    def create(
        self,
        payload: EnvVarCreate,
        *,
        actor_id: Optional[UUID],
        actor_email: Optional[str] = None,
    ) -> EnvVar:
        scope_ref = env_validation.normalize_scope_ref(
            payload.scope_level, payload.scope_ref
        )
        env_validation.validate_key(
            payload.key, max_len=self._settings.env_key_max_len
        )
        env_validation.validate_value(
            payload.value, max_bytes=self._settings.env_value_max_bytes
        )

        # Per-level count cap (uniqueness is a DB-level 409, enforced in repo).
        if self._repo.count_in_scope(payload.scope_level, scope_ref) >= self._settings.env_per_level_cap:
            raise CapExceededError(
                f"per-level cap of {self._settings.env_per_level_cap} env vars "
                "reached for this scope"
            )

        ciphertext: Optional[str] = None
        stored_value: Optional[str] = payload.value
        if payload.type == EnvVarType.SECRET:
            ciphertext = env_crypto.encrypt(payload.value, self._wrapping_key())
            stored_value = None

        created = self._repo.create(
            scope_level=payload.scope_level,
            scope_ref=scope_ref,
            key=payload.key,
            var_type=payload.type,
            value=stored_value,
            ciphertext=ciphertext,
            description=payload.description,
            actor_id=actor_id,
        )
        self._record_mutation("created", created, actor_id=actor_id, actor_email=actor_email)
        return created

    def update(
        self,
        env_id: UUID,
        payload: EnvVarUpdate,
        *,
        actor_id: Optional[UUID],
        actor_email: Optional[str] = None,
    ) -> EnvVar:
        existing = self.get(env_id)  # 404 if missing

        value: Optional[str] = None
        ciphertext: Optional[str] = None
        set_value = payload.value is not None
        if set_value:
            env_validation.validate_value(
                payload.value, max_bytes=self._settings.env_value_max_bytes
            )
            if existing.type == EnvVarType.SECRET:
                ciphertext = env_crypto.encrypt(payload.value, self._wrapping_key())
            else:
                value = payload.value

        updated = self._repo.update(
            env_id,
            value=value,
            ciphertext=ciphertext,
            enabled=payload.enabled,
            description=payload.description,
            set_value=set_value,
            actor_id=actor_id,
        )
        self._record_mutation("updated", updated, actor_id=actor_id, actor_email=actor_email)
        return updated

    def delete(
        self,
        env_id: UUID,
        *,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
    ) -> None:
        existing = self.get(env_id)  # 404 if missing
        if not self._repo.delete(env_id):
            raise EnvNotFoundError(f"env var {env_id} not found")
        self._record_mutation("deleted", existing, actor_id=actor_id, actor_email=actor_email)

    # ------------------------------------------------------------------
    # Resolution (shared by /env/effective and spin-up injection)
    # ------------------------------------------------------------------

    def build_effective(self, workspace: Optional[str], project_ref: Optional[str]) -> EffectiveEnvSet:
        rows = self._repo.fetch_chain(workspace, project_ref)
        entries = [
            ResolvedEntry(
                tier=r.scope_level,
                scope_ref=r.scope_ref,
                key=r.key,
                type=r.type,
                value=(SECRET_MASK if r.type == EnvVarType.SECRET.value else r.value),
                enabled=r.enabled,
            )
            for r in rows
        ]
        # Append the system tier BY NAME (no values), so admins can see what
        # the platform manages and that it wins.
        for name in reserved_env.system_tier_names():
            entries.append(
                ResolvedEntry(
                    tier=EnvTier.SYSTEM.value,
                    scope_ref=None,
                    key=name,
                    type="system",
                    value=None,
                    enabled=True,
                )
            )

        merged = resolve(entries)
        out = [
            EffectiveEnvVar(
                key=m.key,
                type=("system-managed" if m.source.tier == EnvTier.SYSTEM.value else m.type),
                value=m.value,
                source=EnvSource(level=EnvTier(m.source.tier), scope_ref=m.source.scope_ref),
                shadows=[EnvSource(level=EnvTier(s.tier), scope_ref=s.scope_ref) for s in m.shadows],
                system_managed=(m.source.tier == EnvTier.SYSTEM.value),
            )
            for m in merged
        ]
        return EffectiveEnvSet(
            project=project_ref or workspace or "platform", entries=out
        )

    def resolve_for_injection(
        self, workspace: Optional[str], project_ref: Optional[str]
    ) -> "tuple[dict[str, str], dict[str, str]]":
        """(plain, secret) env maps for a container spin-up. Admin tiers only;
        the system tier is layered structurally by the provisioner."""
        rows = self._repo.fetch_chain(workspace, project_ref)
        key: Optional[bytes] = None
        entries: list[ResolvedEntry] = []
        for r in rows:
            if r.type == EnvVarType.SECRET.value:
                if key is None:
                    key = self._wrapping_key()
                value = env_crypto.decrypt(r.ciphertext or "", key)
            else:
                value = r.value
            entries.append(
                ResolvedEntry(
                    tier=r.scope_level,
                    scope_ref=r.scope_ref,
                    key=r.key,
                    type=r.type,
                    value=value,
                    enabled=r.enabled,
                )
            )
        return to_env_maps(resolve(entries))
