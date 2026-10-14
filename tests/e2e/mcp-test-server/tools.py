"""Tools shared by the OAuth and API-key mounts, plus their mutable descriptions.

``TOOL_DESCRIPTIONS`` is the module-level dict the admin endpoints change at
runtime so an E2E can simulate an upstream tool change. The SDK copies the
description into its registered ``Tool`` object, so ``set_tool_description``
updates both the dict and every server's ``Tool``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Iterable

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

DEFAULT_TOOL_DESCRIPTIONS: Final[dict[str, str]] = {
    "echo_read": "Echo text back (read-only)",
    "write_note": "Store a note (write)",
    "list_notes": "List stored notes (read-only)",
}

# Mutable on purpose: the admin API rewrites entries at runtime.
TOOL_DESCRIPTIONS: dict[str, str] = dict(DEFAULT_TOOL_DESCRIPTIONS)

# Scope a tool needs on the OAuth mount (unlisted tools need none beyond a valid token).
TOOL_REQUIRED_SCOPES: Final[dict[str, str]] = {"write_note": "write"}

READ_ONLY: Final = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITE: Final = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)


@dataclass(frozen=True)
class Note:
    title: str
    body: str


class NoteStore:
    """Append-only in-memory note list shared by both mounts."""

    def __init__(self) -> None:
        self._notes: tuple[Note, ...] = ()

    @property
    def notes(self) -> tuple[Note, ...]:
        return self._notes

    def add(self, title: str, body: str) -> Note:
        note = Note(title=title, body=body)
        self._notes = (*self._notes, note)
        return note

    def clear(self) -> None:
        self._notes = ()

    def __len__(self) -> int:
        return len(self._notes)


def insufficient_scope_message(scope: str) -> str:
    return f'insufficient_scope: this tool requires scope="{scope}"'


def require_scope(scope: str) -> None:
    """In-tool fallback: the SDK has no per-tool scopes, so the tool checks itself."""
    token = get_access_token()
    if token is None or scope not in token.scopes:
        raise ToolError(insufficient_scope_message(scope))


def register_tools(server: MCPServer, notes: NoteStore, *, enforce_scopes: bool) -> None:
    """Register echo_read / write_note / list_notes on ``server``."""

    @server.tool(name="echo_read", description=TOOL_DESCRIPTIONS["echo_read"], annotations=READ_ONLY)
    def echo_read(text: str) -> str:
        return text

    @server.tool(name="write_note", description=TOOL_DESCRIPTIONS["write_note"], annotations=WRITE)
    def write_note(title: str, body: str) -> str:
        if enforce_scopes:
            require_scope(TOOL_REQUIRED_SCOPES["write_note"])
        if not title.strip():
            raise ToolError("title must not be empty")
        notes.add(title, body)
        return f"stored note #{len(notes)}: {title}"

    @server.tool(name="list_notes", description=TOOL_DESCRIPTIONS["list_notes"], annotations=READ_ONLY)
    def list_notes() -> str:
        if not notes.notes:
            return "no notes"
        return "\n".join(f"{i + 1}. {n.title}: {n.body}" for i, n in enumerate(notes.notes))


def set_tool_description(servers: Iterable[MCPServer], name: str, description: str) -> bool:
    """Change a tool's description everywhere; False when the tool is unknown."""
    if name not in TOOL_DESCRIPTIONS:
        return False
    TOOL_DESCRIPTIONS[name] = description
    for server in servers:
        tool = server._tool_manager.get_tool(name)  # noqa: SLF001 - the SDK exposes no public setter
        if tool is not None:
            tool.description = description
    return True


def reset_tool_descriptions(servers: Iterable[MCPServer]) -> None:
    server_list = list(servers)
    for name, description in DEFAULT_TOOL_DESCRIPTIONS.items():
        set_tool_description(server_list, name, description)
