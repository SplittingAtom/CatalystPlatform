"""Shared base for the OAuth query mixins: transaction cursor, clock, audit."""

from __future__ import annotations

import ipaddress
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Callable, Iterator, Optional

from psycopg2.extras import RealDictCursor

from core.auth_events import after_commit, record_audit_event
from core.base_repository import BaseRepository
from models.auth import AuditEventType

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _inet(value: Optional[str]) -> Optional[str]:
    try:
        return str(ipaddress.ip_address(value.strip())) if value else None
    except ValueError:
        return None


class _Base(BaseRepository):
    # Every expiry comparison uses this clock, passed to SQL as a parameter, so
    # lifetimes can be tested without waiting for them.
    _clock: Callable[[], datetime] = staticmethod(utcnow)

    def _now(self) -> datetime:
        return self._clock()

    @contextmanager
    def _cursor(self) -> Iterator[RealDictCursor]:
        """A transaction cursor whose identity events publish after commit."""
        with after_commit(), self._get_cursor() as cursor:
            yield cursor

    @staticmethod
    def _audit(cursor: RealDictCursor, event_type: AuditEventType, *, user_id: Optional[str] = None,
               details: Optional[dict] = None, ip_address: Optional[str] = None,
               user_agent: Optional[str] = None) -> None:
        """Audit row on the caller's transaction. ``details``: ids and codes only.

        The column is ``inet``; the address resolver answers "unknown" when a
        request has no peer, and that must not fail the transaction."""
        ip_address = _inet(ip_address)
        user_agent = user_agent.replace("\x00", "")[:300] if user_agent else None
        cursor.execute(
            "INSERT INTO public.auth_audit_log (event_type, user_id, ip_address, user_agent, details) "
            "VALUES (%s, %s, %s, %s, %s)",
            (event_type.value, user_id, ip_address, user_agent, json.dumps(details) if details else None),
        )
        record_audit_event(event_type, actor_id=user_id, details=details)

    def audit(self, event_type: AuditEventType, *, user_id: Optional[str] = None,
              details: Optional[dict] = None, ip_address: Optional[str] = None,
              user_agent: Optional[str] = None) -> None:
        """Standalone audit row (refusals). Never raises into the caller's flow."""
        try:
            with self._cursor() as cursor:
                self._audit(cursor, event_type, user_id=user_id, details=details,
                            ip_address=ip_address, user_agent=user_agent)
        except Exception as exc:  # audit must not turn a refusal into a 500
            logger.error("OAuth audit write failed (%s): %s", event_type.value, type(exc).__name__)
