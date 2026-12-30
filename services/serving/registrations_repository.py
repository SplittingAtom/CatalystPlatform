"""Persistence for registrations: "register this file of a project commit and
deploy it", done after the request returns (CAT-392).

One row is one such request and holds the single status a client polls:

    validating -> deploying -> healthy
                \\-> registered            (deploy was not asked for)
    validating | deploying -> failed     (``failed_step`` says which)

``updated_at`` is a heartbeat while the row is ``validating``: the task that
does the work refreshes it, so a row whose heartbeat stopped belongs to a
process that is gone. Every write here is conditional on the row still being
in flight, so a late writer never overwrites a final status.

Like the rest of the ``serving`` schema, the table is created at service
startup (idempotent DDL).
"""

from __future__ import annotations

from typing import Any, Optional
from uuid import uuid4

import psycopg2

from core.base_repository import BaseRepository

_DDL = """
CREATE TABLE IF NOT EXISTS serving.registrations (
    id               UUID PRIMARY KEY,
    model_id         UUID NOT NULL REFERENCES serving.models(id) ON DELETE CASCADE,
    path             TEXT NOT NULL,
    ref              TEXT NOT NULL DEFAULT '',
    commit_sha       TEXT NOT NULL,
    deploy           BOOLEAN NOT NULL DEFAULT TRUE,
    resource_profile TEXT NOT NULL DEFAULT 'small',
    status           TEXT NOT NULL DEFAULT 'validating',
    message          TEXT NOT NULL DEFAULT '',
    failed_step      TEXT,
    version_id       UUID REFERENCES serving.model_versions(id) ON DELETE SET NULL,
    version          INT,
    deployment_id    UUID REFERENCES serving.deployments(id) ON DELETE SET NULL,
    history_id       UUID REFERENCES serving.deploy_history(id) ON DELETE SET NULL,
    created_by       TEXT NOT NULL,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ
);
-- One registration in flight per model: two at once would race for the
-- model's single deployment.
CREATE UNIQUE INDEX IF NOT EXISTS idx_serving_registrations_in_flight
    ON serving.registrations (model_id) WHERE status IN ('validating', 'deploying');
CREATE INDEX IF NOT EXISTS idx_serving_registrations_model
    ON serving.registrations (model_id, created_at DESC);
"""

IN_FLIGHT = ("validating", "deploying")
FINAL = ("healthy", "registered", "failed")


class RegistrationInFlightError(Exception):
    """The model already has a registration in flight."""


class RegistrationsRepository(BaseRepository):

    def ensure_schema(self) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(_DDL)

    def create(
        self, *, model_id: str, path: str, ref: str, commit_sha: str,
        deploy: bool, resource_profile: str, created_by: str, created_by_email: str,
    ) -> dict[str, Any]:
        try:
            with self._get_cursor() as cursor:
                cursor.execute(
                    """INSERT INTO serving.registrations
                       (id, model_id, path, ref, commit_sha, deploy,
                        resource_profile, created_by, created_by_email)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       RETURNING *""",
                    (str(uuid4()), model_id, path, ref, commit_sha, deploy,
                     resource_profile, created_by, created_by_email),
                )
                return dict(cursor.fetchone())
        except psycopg2.errors.UniqueViolation as e:
            raise RegistrationInFlightError() from e

    def get(self, registration_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM serving.registrations WHERE id = %s", (registration_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def in_flight_for_model(self, model_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.registrations
                   WHERE model_id = %s AND status IN ('validating', 'deploying')""",
                (model_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_in_flight(self) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.registrations
                   WHERE status IN ('validating', 'deploying') ORDER BY created_at""")
            return [dict(r) for r in cursor.fetchall()]

    def list_for_model(self, model_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT * FROM serving.registrations
                   WHERE model_id = %s ORDER BY created_at DESC LIMIT %s""",
                (model_id, limit))
            return [dict(r) for r in cursor.fetchall()]

    # -- writes by the task that does the work ------------------------------

    def heartbeat(self, registration_id: str) -> bool:
        """False once the row is no longer ``validating`` (the task stops)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.registrations SET updated_at = now()
                   WHERE id = %s AND status = 'validating'""", (registration_id,))
            return cursor.rowcount == 1

    def set_version(self, registration_id: str, *, version_id: str, version: int) -> None:
        """The version row exists (it may still be rejected)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.registrations
                   SET version_id = %s, version = %s, updated_at = now()
                   WHERE id = %s""", (version_id, version, registration_id))

    def start_deploying(
        self, registration_id: str, *, deployment_id: str, history_id: str,
    ) -> bool:
        """validating -> deploying. False when the row was ended meanwhile."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.registrations
                   SET status = 'deploying', message = '', deployment_id = %s,
                       history_id = %s, updated_at = now()
                   WHERE id = %s AND status = 'validating'""",
                (deployment_id, history_id, registration_id))
            return cursor.rowcount == 1

    def finish(
        self, registration_id: str, *, expect: str, status: str, message: str = "",
    ) -> bool:
        """Final status, only if the row is still in ``expect``. A failure
        records the step it happened in."""
        if expect not in IN_FLIGHT or status not in FINAL:
            raise ValueError(f"invalid registration transition: {expect} -> {status}")
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.registrations
                   SET status = %s, message = %s,
                       failed_step = CASE WHEN %s = 'failed' THEN %s END,
                       updated_at = now(), finished_at = now()
                   WHERE id = %s AND status = %s""",
                (status, message, status, expect, registration_id, expect))
            return cursor.rowcount == 1

    def fail_if_silent(self, registration_id: str, *, seconds: int, message: str) -> bool:
        """End a ``validating`` row whose heartbeat stopped ``seconds`` ago."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.registrations
                   SET status = 'failed', message = %s, failed_step = 'validating',
                       updated_at = now(), finished_at = now()
                   WHERE id = %s AND status = 'validating'
                     AND updated_at < now() - make_interval(secs => %s)""",
                (message, registration_id, seconds))
            return cursor.rowcount == 1

    # -- what a deploy came to ----------------------------------------------

    def deploy_outcome(self, history_id: str) -> Optional[dict[str, Any]]:
        """The deploy-history row of a registration's deploy, and whether its
        deployment still exists. None when the row is gone."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT h.status, h.message, d.deleted_at IS NOT NULL AS deleted
                   FROM serving.deploy_history h
                   JOIN serving.deployments d ON d.id = h.deployment_id
                   WHERE h.id = %s""", (history_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
