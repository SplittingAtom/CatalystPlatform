"""Response models of the service directory (CAT-367).

The wire contract is ``docs/external-integration/service-directory.md``.
Adding a field here shows more about people to every caller: change the
document and ``CONTRACT_VERSION`` rules with it.
"""

from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel

CONTRACT_VERSION = "1"


class DirectoryGroup(BaseModel):
    id: UUID
    name: str


class DirectoryPerson(BaseModel):
    id: UUID
    display_name: Optional[str]
    email: str
    active: bool
    groups: list[DirectoryGroup]


class PersonResponse(BaseModel):
    ver: Literal["1"] = CONTRACT_VERSION
    person: DirectoryPerson


class PeopleResponse(BaseModel):
    ver: Literal["1"] = CONTRACT_VERSION
    people: list[DirectoryPerson]
    next_cursor: Optional[str]


class GroupsResponse(BaseModel):
    ver: Literal["1"] = CONTRACT_VERSION
    groups: list[DirectoryGroup]
    next_cursor: Optional[str]
