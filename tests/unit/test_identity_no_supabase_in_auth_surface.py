"""CAT-196 AC-2: the auth middleware and auth routes never touch Supabase.

Enforced by AST inspection, so comments and docstrings are ignored while every
import (top-level or function-local), identifier, attribute and string literal
is checked. The only provider-flavoured names allowed are wire/DB contracts
that this ticket deliberately keeps (the ``supabase_id`` column, the public
``AuthStatus.supabase_url`` field, the documented ``/auth/supabase/health``
path) and one deprecated alias in the middleware that is bound to the
provider-neutral factory.
"""

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# Any dotted module path containing these is a provider import.
_PROVIDER_PATTERN = re.compile(r"supabase|gotrue", re.IGNORECASE)
# Direct GoTrue HTTP or local JWT decoding belongs in the provider, not here.
_FORBIDDEN_IMPORT_ROOTS = frozenset({"httpx", "jwt", "requests", "aiohttp"})

_SHARED_ALLOWED = frozenset({"supabase_id", "get_user_by_supabase_id"})
GUARDED = {
    "api/middleware/auth.py": _SHARED_ALLOWED | {"get_supabase_client"},
    "api/routes/auth.py": _SHARED_ALLOWED | {"supabase_url", "/supabase/health"},
}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def imported_modules(tree: ast.AST) -> list[str]:
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            modules.append(base)
            modules.extend(f"{base}.{alias.name}" for alias in node.names)
    return modules


def provider_tokens(tree: ast.AST) -> list[str]:
    """Every identifier / attribute / literal that mentions the provider."""
    skip = _docstring_nodes(tree)
    found = []
    for node in ast.walk(tree):
        values = []
        if isinstance(node, ast.Name):
            values = [node.id]
        elif isinstance(node, ast.Attribute):
            values = [node.attr]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            values = [node.name]
        elif isinstance(node, ast.arg):
            values = [node.arg]
        elif isinstance(node, ast.keyword) and node.arg:
            values = [node.arg]
        elif isinstance(node, ast.alias):
            values = [node.name, node.asname or ""]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            values = [node.value]
        found.extend(v for v in values if v and _PROVIDER_PATTERN.search(v))
    return found


def violations(source: str, allowed: frozenset) -> list[str]:
    tree = ast.parse(source)
    problems = []
    for module in imported_modules(tree):
        if _PROVIDER_PATTERN.search(module):
            problems.append(f"imports provider module {module!r}")
        if module.split(".")[0] in _FORBIDDEN_IMPORT_ROOTS:
            problems.append(f"imports {module!r} (direct IdP HTTP/JWT belongs in core.identity)")
    problems.extend(
        f"references {token!r}" for token in provider_tokens(tree) if token not in allowed
    )
    return problems


@pytest.mark.parametrize("relpath", sorted(GUARDED))
def test_auth_surface_has_no_supabase_coupling(relpath):
    source = (REPO / relpath).read_text()
    assert violations(source, GUARDED[relpath]) == []


def test_middleware_legacy_alias_is_the_neutral_factory():
    import api.middleware.auth as authmod
    from core.identity import get_identity_provider

    assert authmod.get_supabase_client is get_identity_provider


def test_routes_use_identity_package():
    tree = ast.parse((REPO / "api/routes/auth.py").read_text())
    assert any(m.startswith("core.identity") for m in imported_modules(tree))


# -- the scanner itself must catch what it claims to ------------------------

@pytest.mark.parametrize("snippet", [
    "from core.supabase_client import get_supabase_client",
    "import core.supabase_client",
    "from core.identity.supabase_provider import SupabaseClient",
    "def f():\n    from core.supabase_client import SupabaseClient\n",
    "import httpx",
    "import jwt",
    "client = SupabaseClient()",
    "x = settings.auth.supabase_anon_key",
    "url = f'{base}/gotrue/token'",
    "m = importlib.import_module('core.supabase_client')",
])
def test_scanner_flags_coupling(snippet):
    assert violations(snippet, _SHARED_ALLOWED)


@pytest.mark.parametrize("snippet", [
    "# talks to supabase in a comment only\nx = 1",
    'def f():\n    """Docstring mentioning Supabase GoTrue."""\n    return 1',
    "y = user.supabase_id",
    "u = repo.get_user_by_supabase_id(sid)",
    "from core.identity import get_identity_provider",
])
def test_scanner_ignores_allowed_and_non_code(snippet):
    assert violations(snippet, _SHARED_ALLOWED) == []
