"""GET /auth/directory/*: a read-only directory for services (CAT-367).

Another product's server asks whether a person is still active, which groups
they are in, and searches people and groups by name, when nobody is signed in.
Contract: ``docs/external-integration/service-directory.md``.

* **Caller.** A service account holding ``directory:read`` (or a super admin).
  A person who was given the permission is refused: it is for services.
* **Faults are never an answer.** Introspection turns a fault into "inactive";
  here a consumer would switch a person off because of it. Anything that goes
  wrong is a 503, and only a person the database does not have is a 404.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from typing import Annotated, Callable, Optional, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from api.middleware.permissions import require_permission
from api.middleware.rate_limit import create_rate_limiter
from config.settings import get_app_db_uri
from core.client_ip import get_client_ip
from core.directory_repository import DirectoryCaller, DirectoryRepository, InvalidCursorError
from core.permissions import ANONYMOUS_USER
from models.auth import CurrentUser
from models.directory import GroupsResponse, PeopleResponse, PersonResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/directory", tags=["Service Directory"])

DIRECTORY_PERMISSION = "directory:read"
MAX_GROUP_IDS = 50
_NO_STORE = {"Cache-Control": "no-store"}

# Per-caller budget, on top of the platform-wide limiter.
_RATE_PER_MINUTE = int(os.getenv("DIRECTORY_RATE_LIMIT_PER_MINUTE", "300"))
_RATE_PER_HOUR = int(os.getenv("DIRECTORY_RATE_LIMIT_PER_HOUR", "6000"))
_directory_rate_limiter = None

T = TypeVar("T")

# PostgreSQL text cannot hold NUL, so nothing can match it.
_SEARCH_TEXT = Query(min_length=2, max_length=100, pattern=r"^[^\x00]*$",
                     description="Case-insensitive substring. % and _ stand for themselves.")
Limit = Annotated[int, Query(ge=1, le=50)]
Cursor = Annotated[Optional[str], Query(max_length=4096, description="next_cursor of the page before.")]


def _rate_limiter():
    global _directory_rate_limiter
    if _directory_rate_limiter is None:
        _directory_rate_limiter = create_rate_limiter(_RATE_PER_MINUTE, _RATE_PER_HOUR)
    return _directory_rate_limiter


def _error(status: int, detail: str, headers: Optional[dict] = None) -> HTTPException:
    return HTTPException(status_code=status, detail=detail, headers={**_NO_STORE, **(headers or {})})


def _ip(request: Request) -> Optional[str]:
    try:
        return str(ipaddress.ip_address(get_client_ip(request)))
    except ValueError:  # "unknown": the audit column is inet
        return None


def directory_caller(
    request: Request,
    response: Response,
    user: CurrentUser = Depends(require_permission(DIRECTORY_PERMISSION)),
) -> DirectoryCaller:
    """The authorized, rate-limited caller."""
    if not (user.is_service_account or user.is_super_admin):
        raise _error(403, "Access denied: the directory is for service accounts")
    allowed, retry_after = _rate_limiter().is_allowed(f"directory:caller:{user.id}")
    if not allowed:
        raise _error(429, "Rate limit exceeded", {"Retry-After": str(retry_after or 60)})
    response.headers.update(_NO_STORE)
    if user.is_service_account:
        return DirectoryCaller(service_account_id=user.id, ip_address=_ip(request))
    # The placeholder for "authentication is off" has no users row to point at.
    return DirectoryCaller(user_id=None if user.id == ANONYMOUS_USER.id else user.id, ip_address=_ip(request))


def _get_repository() -> DirectoryRepository:
    conn_string = get_app_db_uri()
    if not conn_string:
        raise RuntimeError("application database not configured")
    return DirectoryRepository(conn_string)


def _answer(read: Callable[[DirectoryRepository], T]) -> T:
    """Run one read. A bad cursor is the caller's mistake; the rest is a 503."""
    try:
        return read(_get_repository())
    except InvalidCursorError:
        raise _error(422, "Invalid cursor") from None
    except Exception as e:  # never echo error text: it can hold the search text or a DSN
        logger.error("Directory read failed: %s", type(e).__name__)
        raise _error(503, "The directory is unavailable") from None


def _uuid(value: str) -> Optional[UUID]:
    try:
        return UUID(value)
    except ValueError:
        return None


@router.get("/people/{person_id}", response_model=PersonResponse)
def get_person(person_id: str, caller: DirectoryCaller = Depends(directory_caller)):
    """One person: active or not, and their groups. A deactivated person is a 200
    with ``active`` false and no groups; 404 means nobody has this id."""
    known = _uuid(person_id)
    person = _answer(lambda repo: repo.find_person(known, caller)) if known else None
    if person is None:
        raise _error(404, "Person not found")
    return PersonResponse(person=person)


@router.get("/people", response_model=PeopleResponse)
def search_people(
    q: Annotated[str, _SEARCH_TEXT],
    limit: Limit = 20,
    cursor: Cursor = None,
    caller: DirectoryCaller = Depends(directory_caller),
):
    """Active people whose display name or email contains ``q``, by name."""
    people, next_cursor = _answer(lambda repo: repo.search_people(q, limit, cursor, caller))
    return PeopleResponse(people=people, next_cursor=next_cursor)


@router.get("/groups", response_model=GroupsResponse)
def search_groups(
    q: Annotated[Optional[str], _SEARCH_TEXT] = None,
    id: Annotated[Optional[list[str]], Query(
        max_length=MAX_GROUP_IDS,
        description="Instead of q: the groups with these ids. Unknown ids are left out.")] = None,
    limit: Limit = 20,
    cursor: Cursor = None,
    caller: DirectoryCaller = Depends(directory_caller),
):
    """Groups whose name contains ``q``, by name; or, with ``id``, the ones that
    exist among up to 50 ids, all on one page (``limit`` and ``cursor`` are for ``q``)."""
    if (q is None) == (id is None):
        raise _error(422, "Send either q or id")
    if id is not None:
        wanted = [known for value in id if (known := _uuid(value))]
        return GroupsResponse(groups=_answer(lambda repo: repo.groups_by_id(wanted, caller)), next_cursor=None)
    groups, next_cursor = _answer(lambda repo: repo.search_groups(q, limit, cursor, caller))
    return GroupsResponse(groups=groups, next_cursor=next_cursor)
