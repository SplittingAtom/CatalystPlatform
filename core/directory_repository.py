"""Read-only directory of people and groups for services (CAT-367).

Every answer is read from the database, never from a cache, so a deactivation
or a group change shows on the next request. The audit row is written in the
same transaction as the read: an answer that cannot be recorded is not given.

The search text never reaches the audit row, an exception raised here or a log
line written here.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from typing import Any, Optional, Sequence
from uuid import UUID

from core.auth_repository import AuthRepository
from models.auth import AuditEventType
from models.directory import DirectoryGroup, DirectoryPerson

_PEOPLE, _GROUPS = "people", "groups"

# Sorted by code point, so the order does not depend on the database's locale;
# the id breaks ties. Both are in the cursor, so a page can continue after its
# last row was renamed or deleted.
_PERSON_SORT = "lower(COALESCE(NULLIF(u.display_name, ''), u.email)) COLLATE \"C\""
_GROUP_SORT = "lower(g.name) COLLATE \"C\""

_PERSON_COLUMNS = f"""
    u.id, u.display_name, u.email, u.is_active IS TRUE AS active, {_PERSON_SORT} AS sort_key,
    CASE WHEN u.is_active IS TRUE THEN COALESCE(
        (SELECT json_agg(json_build_object('id', g.id, 'name', g.name) ORDER BY {_GROUP_SORT}, g.id)
         FROM public.user_groups ug JOIN public.groups g ON g.id = ug.group_id
         WHERE ug.user_id = u.id), '[]'::json)
    ELSE '[]'::json END AS groups
"""


class InvalidCursorError(ValueError):
    """The cursor was not issued by this search."""


@dataclass(frozen=True)
class DirectoryCaller:
    """Who is asking, for the audit row. Exactly one id is set, or neither
    when authentication is off for the whole platform."""

    service_account_id: Optional[UUID] = None
    user_id: Optional[UUID] = None
    ip_address: Optional[str] = None


def encode_cursor(kind: str, sort_key: str, row_id: Any) -> str:
    raw = json.dumps([kind, sort_key, str(row_id)], ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(kind: str, cursor: str) -> tuple[str, str]:
    """The (sort key, id) a cursor stands for, or InvalidCursorError."""
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        found_kind, sort_key, row_id = json.loads(raw.decode())
        if found_kind != kind or not isinstance(sort_key, str) or "\x00" in sort_key:
            raise ValueError
        sort_key.encode()  # refuses lone surrogates
        return sort_key, str(UUID(row_id))
    except (ValueError, TypeError, AttributeError, RecursionError, binascii.Error):
        raise InvalidCursorError("invalid cursor") from None


def _next_cursor(kind: str, rows: list[dict], limit: int) -> Optional[str]:
    """The cursor after the last row shown, when one row more was found."""
    if len(rows) <= limit:
        return None
    last = rows[limit - 1]
    return encode_cursor(kind, last["sort_key"], last["id"])


def _person(row: dict) -> DirectoryPerson:
    return DirectoryPerson(id=row["id"], display_name=row["display_name"], email=row["email"],
                           active=row["active"], groups=row["groups"])


class DirectoryRepository(AuthRepository):
    """The directory's reads, each with its audit row."""

    def _record(self, cursor, event: AuditEventType, caller: DirectoryCaller, details: dict) -> None:
        # The id is repeated in details: the foreign keys are ON DELETE SET NULL.
        caller_id = caller.service_account_id or caller.user_id
        self._log_audit(
            cursor, event, user_id=caller.user_id, service_account_id=caller.service_account_id,
            ip_address=caller.ip_address,
            details={**details, "caller_id": str(caller_id) if caller_id else None},
        )

    def find_person(self, person_id: UUID, caller: DirectoryCaller) -> Optional[DirectoryPerson]:
        """One person, active or not, or None when nobody has this id."""
        with self._get_cursor() as cursor:
            cursor.execute(f"SELECT {_PERSON_COLUMNS} FROM public.users u WHERE u.id = %s", (str(person_id),))
            row = cursor.fetchone()
            self._record(cursor, AuditEventType.DIRECTORY_PERSON_READ, caller,
                         {"person_id": str(person_id), "found": row is not None})
        return _person(row) if row else None

    def search_people(
        self, text: str, limit: int, cursor_value: Optional[str], caller: DirectoryCaller
    ) -> tuple[list[DirectoryPerson], Optional[str]]:
        """Active people whose display name or email contains ``text``.

        strpos, not LIKE: every character of the text stands for itself.
        """
        after, params = "", [text, text]
        if cursor_value is not None:
            after = f"AND ({_PERSON_SORT}, u.id) > (%s, %s::uuid)"
            params += decode_cursor(_PEOPLE, cursor_value)
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT {_PERSON_COLUMNS}
                FROM public.users u
                WHERE u.is_active IS TRUE
                  AND (strpos(lower(u.display_name), lower(%s)) > 0 OR strpos(lower(u.email), lower(%s)) > 0)
                  {after}
                ORDER BY sort_key, u.id
                LIMIT %s
                """,
                (*params, limit + 1),
            )
            rows = cursor.fetchall()
            people = [_person(row) for row in rows[:limit]]
            self._record(cursor, AuditEventType.DIRECTORY_SEARCH, caller,
                         {"kind": _PEOPLE, "by": "text", "results": len(people)})
        return people, _next_cursor(_PEOPLE, rows, limit)

    def search_groups(
        self, text: str, limit: int, cursor_value: Optional[str], caller: DirectoryCaller
    ) -> tuple[list[DirectoryGroup], Optional[str]]:
        """Groups whose name contains ``text``."""
        after, params = "", [text]
        if cursor_value is not None:
            after = f"AND ({_GROUP_SORT}, g.id) > (%s, %s::uuid)"
            params += decode_cursor(_GROUPS, cursor_value)
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT g.id, g.name, {_GROUP_SORT} AS sort_key
                FROM public.groups g
                WHERE strpos(lower(g.name), lower(%s)) > 0
                  {after}
                ORDER BY sort_key, g.id
                LIMIT %s
                """,
                (*params, limit + 1),
            )
            rows = cursor.fetchall()
            groups = [DirectoryGroup(id=row["id"], name=row["name"]) for row in rows[:limit]]
            self._record(cursor, AuditEventType.DIRECTORY_SEARCH, caller,
                         {"kind": _GROUPS, "by": "text", "results": len(groups)})
        return groups, _next_cursor(_GROUPS, rows, limit)

    def groups_by_id(self, group_ids: Sequence[UUID], caller: DirectoryCaller) -> list[DirectoryGroup]:
        """The groups that exist among ``group_ids``."""
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT g.id, g.name FROM public.groups g
                WHERE g.id = ANY(%s::uuid[])
                ORDER BY {_GROUP_SORT}, g.id
                """,
                ([str(group_id) for group_id in group_ids],),
            )
            groups = [DirectoryGroup(id=row["id"], name=row["name"]) for row in cursor.fetchall()]
            self._record(cursor, AuditEventType.DIRECTORY_SEARCH, caller,
                         {"kind": _GROUPS, "by": "id", "results": len(groups)})
        return groups
