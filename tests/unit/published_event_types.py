"""Which event types does the platform publish? Read from the source (CAT-398).

Every event is an ``EventEnvelope``. This module finds each place in the
Python source that builds one, and works out from the syntax tree which event
types it can carry and which stream it goes to. A type that comes in as a
function parameter is followed to the callers, so ``publish_runtime_event``
yields one type per verb anybody passes to it.

Nothing is skipped quietly. An expression this module cannot follow raises
:class:`Unresolved`, which fails the catalog test: write the event type at the
call as a literal or an ``event_types`` constant, or add a rule to
``_SPECIAL`` that reads it from the source.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import product
from pathlib import Path
from typing import Callable, Iterator, Optional

from core import event_types
from core.event_hub import FIREHOSE_STREAM, STREAM_RETENTION

ROOT = Path(__file__).resolve().parents[2]
_SOURCE_DIRS = ("api", "config", "core", "mcp_server", "models", "services")
_SKIP_PARTS = {"tests", "node_modules", "__pycache__", ".venv"}

# The endpoint through which others publish: the type is theirs, not ours.
_OPEN_PUBLISHERS = {("api/routes/event_hub.py", "publish_event")}
# Not publishers: one reads an entry back, the other makes the catalog's sample.
_NOT_PUBLISHERS = {("models/events.py", "from_stream_dict"),
                   ("core/event_catalog/model.py", "sample_envelope")}
_PUBLISH_CALLS = {"_safe_publish", "publish_and_fanout", "publish"}

FuncNode = ast.FunctionDef | ast.AsyncFunctionDef


class Unresolved(AssertionError):
    """The event type of a publish call cannot be read from the source."""


@dataclass
class Func:
    module: "Module"
    node: Optional[FuncNode]

    @property
    def name(self) -> str:
        return self.node.name if self.node else "<module>"

    def params(self) -> dict[str, Optional[ast.expr]]:
        """Parameter name -> default expression (None when there is none)."""
        if self.node is None:
            return {}
        a = self.node.args
        positional = [*a.posonlyargs, *a.args]
        defaults = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
        out = {p.arg: d for p, d in zip(positional, defaults)}
        out.update({p.arg: d for p, d in zip(a.kwonlyargs, a.kw_defaults)})
        return out

    def positional(self) -> list[str]:
        if self.node is None:
            return []
        names = [p.arg for p in [*self.node.args.posonlyargs, *self.node.args.args]]
        return names[1:] if names[:1] in (["self"], ["cls"]) else names


@dataclass
class Module:
    path: str
    tree: ast.Module
    calls: list[tuple[str, ast.Call, Func]] = field(default_factory=list)
    imports: dict[str, str] = field(default_factory=dict)  # local name -> original name
    imported: set[tuple[str, str]] = field(default_factory=set)  # (file, original name)


def _callee(call: ast.Call) -> str:
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _walk(node: ast.AST, func: Func) -> Iterator[tuple[ast.AST, Func]]:
    for child in ast.iter_child_nodes(node):
        inner = Func(func.module, child) if isinstance(child, FuncNode) else func
        yield child, inner
        yield from _walk(child, inner)


def load(files: dict[str, str]) -> dict[str, Module]:
    modules = {}
    for path, source in files.items():
        module = Module(path, ast.parse(source))
        for node, func in _walk(module.tree, Func(module, None)):
            if isinstance(node, ast.ImportFrom):
                source_file = (node.module or "").replace(".", "/") + ".py"
                module.imports.update({a.asname or a.name: a.name for a in node.names})
                module.imported |= {(source_file, a.name) for a in node.names}
            elif isinstance(node, ast.Call):
                name = _callee(node)
                # A publisher handed in as a default argument is called by the
                # parameter's name (core/compute/agent_wake.py).
                default = func.params().get(name) if isinstance(node.func, ast.Name) else None
                if isinstance(default, ast.Name):
                    name = default.id
                module.calls.append((module.imports.get(name, name), node, func))
        modules[path] = module
    return modules


def platform_files() -> dict[str, str]:
    out = {}
    for top in _SOURCE_DIRS:
        for path in sorted((ROOT / top).rglob("*.py")):
            rel = path.relative_to(ROOT)
            if not _SKIP_PARTS & set(rel.parts):
                out[str(rel)] = path.read_text()
    return out


class Scanner:
    def __init__(self, modules: dict[str, Module]):
        self.modules = modules

    # -- following an expression -------------------------------------------

    def values(self, expr: ast.expr, func: Func, seen: frozenset = frozenset()) -> set[str]:
        """Every string ``expr`` can be. None (an optional argument) is no value."""
        rule = _SPECIAL.get((func.module.path, ast.unparse(expr)))
        if rule is not None:
            return rule(func.module)
        if isinstance(expr, ast.Constant) and (expr.value is None or isinstance(expr.value, str)):
            return set() if expr.value is None else {expr.value}
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            value = getattr(event_types, expr.attr, None)
            if expr.value.id in ("event_types", "et") and isinstance(value, str):
                return {value}
        if isinstance(expr, ast.IfExp):
            return self.values(expr.body, func, seen) | self.values(expr.orelse, func, seen)
        if isinstance(expr, ast.JoinedStr):
            parts = [self.values(p.value if isinstance(p, ast.FormattedValue) else p, func, seen)
                     for p in expr.values]
            return {"".join(p) for p in product(*parts)}
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute)
                and expr.func.attr == "replace" and len(expr.args) == 2
                and all(isinstance(a, ast.Constant) for a in expr.args)):
            old, new = (a.value for a in expr.args)
            return {v.replace(old, new) for v in self.values(expr.func.value, func, seen)}
        if isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Dict):
            return set().union(*(self.values(v, func, seen) for v in expr.value.values))
        if isinstance(expr, ast.Name):
            return self._name(expr, func, seen)
        raise Unresolved(self._where(expr, func))

    def _name(self, expr: ast.Name, func: Func, seen: frozenset) -> set[str]:
        key = (func.module.path, func.name, expr.id)
        if key in seen:
            return set()
        seen = seen | {key}
        scope = func.node or func.module.tree
        assigned = list(self._assigned(scope, expr.id))
        if assigned:
            return set().union(*(self.values(v, func, seen) for v in assigned))
        if expr.id in func.params():
            return self._parameter(expr.id, func, seen)
        if func.node is not None:  # a module-level constant
            return self._name(expr, Func(func.module, None), seen)
        raise Unresolved(self._where(expr, func))

    @staticmethod
    def _assigned(scope: ast.AST, name: str) -> Iterator[ast.expr]:
        for node, inner in _walk(scope, Func(None, None)):  # type: ignore[arg-type]
            if inner.node is not None or not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name) and target.id == name and node.value is not None:
                    yield node.value
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    for t, v in zip(target.elts, node.value.elts):
                        if isinstance(t, ast.Name) and t.id == name:
                            yield v

    def _parameter(self, param: str, func: Func, seen: frozenset) -> set[str]:
        out: set[str] = set()
        for call, caller in self.callers(func):
            given = {k.arg: k.value for k in call.keywords}
            positional = func.positional()
            index = positional.index(param) if param in positional else None
            if param in given:
                expr = given[param]
            elif index is not None and index < len(call.args):
                expr = call.args[index]
            else:
                expr = func.params()[param]
                if expr is None:
                    raise Unresolved(f"{self._where(call, caller)}: {param!r} is not passed by name")
                out |= self.values(expr, func, seen)
                continue
            out |= self.values(expr, caller, seen)
        return out

    def callers(self, func: Func) -> Iterator[tuple[ast.Call, Func]]:
        """Calls of ``func``. A private name is looked up in its own module and
        in the modules that import it by name; a public one everywhere."""
        for module in self.modules.values():
            if (module is func.module or not func.name.startswith("_")
                    or (func.module.path, func.name) in module.imported):
                yield from ((c, f) for name, c, f in module.calls if name == func.name)

    @staticmethod
    def _where(node: ast.AST, func: Func) -> str:
        return (f"{func.module.path}:{getattr(node, 'lineno', '?')} in {func.name}: cannot tell "
                f"which event types {ast.unparse(node)!r} can be")

    # -- the publishers -----------------------------------------------------

    def published(self) -> dict[str, set[str]]:
        """Stream -> the event types published on it."""
        out: dict[str, set[str]] = {}
        for module in self.modules.values():
            for name, call, func in module.calls:
                if name not in ("EventEnvelope", "_build_envelope"):
                    continue
                if (module.path, func.name) in _OPEN_PUBLISHERS | _NOT_PUBLISHERS or (
                        func.name == "_build_envelope"):
                    continue
                expr = next((k.value for k in call.keywords if k.arg == "event_type"), None)
                if expr is None:
                    raise Unresolved(self._where(call, func))
                out.setdefault(self._stream(call, func), set()).update(self.values(expr, func))
        return out

    def _stream(self, call: ast.Call, func: Func) -> str:
        streams = set()
        for name, publish, inner in func.module.calls:
            if name in _PUBLISH_CALLS and inner.node is func.node and publish.args:
                rule = _STREAM_SPECIAL.get((func.module.path, ast.unparse(publish.args[0])))
                streams |= {rule} if rule else self.values(publish.args[0], func)
        if len(streams) != 1:
            raise Unresolved(f"{self._where(call, func)}: published to {sorted(streams) or 'no stream'}")
        return streams.pop()


# ---------------------------------------------------------------------------
# Tables the type is looked up in, each read from the source it lives in
# ---------------------------------------------------------------------------

CATALOG_OPERATIONS = "<by operation>"


def _catalog_operations(module: Module) -> set[str]:
    """core/catalog.py looks the type up by the audited operation: the
    operations that module names, through CATALOG_EVENT_MAP."""
    from core.event_type_mapping import CATALOG_EVENT_MAP

    named = {n.attr for n in ast.walk(module.tree) if isinstance(n, ast.Attribute)
             and isinstance(n.value, ast.Name) and n.value.id == "CatalogOperationType"}
    return {event_type for op, (_, event_type) in CATALOG_EVENT_MAP.items() if op.name in named}


def _identity_events(module: Module) -> set[str]:
    """core/auth_events.py: every ``et.X`` its mappers use. The summary tuple
    PUBLISHED_EVENT_TYPES at the end of the mapping does not count."""
    out = set()
    for node in module.tree.body:
        target = getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id == "PUBLISHED_EVENT_TYPES":
            continue
        out |= {getattr(event_types, n.attr) for n in ast.walk(node) if isinstance(n, ast.Attribute)
                and isinstance(n.value, ast.Name) and n.value.id == "et"}
    return out


def _agent_terminal_states(module: Module) -> set[str]:
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "_AGENT_TERMINAL":
            return set(ast.literal_eval(node.value))
    raise Unresolved("core/compute/provisioner.py: _AGENT_TERMINAL not found")


_SPECIAL: dict[tuple[str, str], Callable[[Module], set[str]]] = {
    ("core/catalog.py", "event_type"): _catalog_operations,
    ("core/auth_events.py", "event.event_type"): _identity_events,
    # ``if phase in self._AGENT_TERMINAL: finalize_agent_run(workspace, phase)``
    ("core/compute/provisioner.py", "phase"): _agent_terminal_states,
}
_STREAM_SPECIAL = {("core/catalog.py", "stream_key"): CATALOG_OPERATIONS}


# ---------------------------------------------------------------------------
# Everything
# ---------------------------------------------------------------------------

def _other_languages() -> dict[str, set[str]]:
    """Events the Rust data plane and the MCP server publish through the REST
    endpoint. Both write the stream and the type as literals."""
    out: dict[str, set[str]] = {}
    rust = "\n".join(p.read_text() for p in (ROOT / "rust-flight/src").rglob("*.rs"))
    for stream, event_type in re.findall(
            r'"stream":\s*"([^"]+)",\s*"event_type":\s*"([^"]+)"', rust):
        out.setdefault(stream, set()).add(event_type)
    topics = (ROOT / "mcp/internal/tools/topics.go").read_text()
    stream = re.search(r'defaultTopicStream\s*=\s*"([^"]+)"', topics)
    event_type = re.search(r'defaultTopicEventType\s*=\s*"([^"]+)"', topics)
    out.setdefault(stream[1], set()).add(event_type[1])
    return out


@lru_cache(maxsize=1)
def published_event_types() -> dict[str, frozenset[str]]:
    """Stream -> every event type the platform publishes on it."""
    from core.event_type_mapping import CATALOG_EVENT_MAP

    found = Scanner(load(platform_files())).published()
    stream_of = {event_type: stream for stream, event_type in CATALOG_EVENT_MAP.values()}
    for event_type in found.pop(CATALOG_OPERATIONS, set()):
        found.setdefault(stream_of[event_type], set()).add(event_type)
    for stream, types in _other_languages().items():
        found.setdefault(stream, set()).update(types)
    unknown = set(found) - (set(STREAM_RETENTION) - {FIREHOSE_STREAM})
    assert not unknown, f"events published to streams that are not declared: {sorted(unknown)}"
    return {stream: frozenset(types) for stream, types in found.items()}
