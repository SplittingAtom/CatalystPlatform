"""Registry-declared actions (CAT-195, ADR 0001 section 2).

ModuleDef validates its declared actions; a repository row whose actions
are invalid stays registered but declares none (inert) instead of failing
the whole registry read; the registry exposes per-module lookups that
authorize() resolves bundles from.
"""

from contextlib import contextmanager
from unittest.mock import patch

import pytest

from core.module_registry import (
    ACTION_PATTERN,
    DEFAULT_ACTIONS,
    RESERVED_ACTION_NAMES,
    SEED_MODULES,
    ModuleDef,
    ModuleRegistry,
    ModuleRegistryRepository,
    is_valid_action,
    is_valid_module_key,
    validate_actions,
)
from models.auth import AccessLevel


class TestActionGrammar:
    @pytest.mark.parametrize("name", ["read", "write", "manage", "run_job", "x", "a1"])
    def test_valid(self, name):
        assert is_valid_action(name)

    @pytest.mark.parametrize(
        "name",
        ["", "Read", "1run", "_run", "run-job", "run job", "run:job", "*", "read\n", "a" * 33],
    )
    def test_invalid(self, name):
        assert not is_valid_action(name)

    def test_non_string_invalid(self):
        assert not is_valid_action(None)  # type: ignore[arg-type]

    def test_pattern_is_exported(self):
        assert ACTION_PATTERN.startswith("^") and ACTION_PATTERN.endswith("$")

    def test_module_key_rejects_trailing_newline(self):
        # re.match + "$" accepts a trailing newline; the key check must not.
        assert not is_valid_module_key("catalog\n")


class TestReservedActionNames:
    def test_bundle_names_are_reserved(self):
        assert RESERVED_ACTION_NAMES == {level.value for level in AccessLevel}

    @pytest.mark.parametrize("name", ["none", "reader", "contributor", "admin"])
    def test_reserved_name_rejected(self, name):
        with pytest.raises(ValueError):
            validate_actions(("read", name))


class TestValidateActions:
    def test_default_actions_valid(self):
        assert validate_actions(DEFAULT_ACTIONS) == DEFAULT_ACTIONS

    def test_returns_tuple(self):
        assert validate_actions(["read", "run"]) == ("read", "run")

    def test_empty_rejected(self):
        with pytest.raises(ValueError):
            validate_actions(())

    def test_empty_allowed_only_on_request(self):
        assert validate_actions((), allow_empty=True) == ()

    def test_duplicates_rejected(self):
        with pytest.raises(ValueError):
            validate_actions(("read", "read"))

    def test_invalid_name_rejected(self):
        with pytest.raises(ValueError):
            validate_actions(("read", "Write"))

    def test_bare_string_rejected(self):
        # A str is iterable; "read" must not become ("r", "e", "a", "d").
        with pytest.raises(ValueError):
            validate_actions("read")  # type: ignore[arg-type]


class TestModuleDefActions:
    def test_seed_modules_declare_default_actions(self):
        for module in SEED_MODULES:
            if module.key != "directory":  # read-only by design (CAT-367)
                assert module.actions == DEFAULT_ACTIONS

    def test_directory_declares_read_only(self):
        assert next(m.actions for m in SEED_MODULES if m.key == "directory") == ("read",)

    def test_custom_actions_accepted(self):
        module = ModuleDef(key="pipelines", display_name="P", actions=("read", "run"))
        assert module.actions == ("read", "run")

    def test_list_actions_normalised_to_tuple(self):
        module = ModuleDef(key="pipelines", display_name="P", actions=["read", "run"])  # type: ignore[arg-type]
        assert module.actions == ("read", "run")

    @pytest.mark.parametrize("actions", [("read", "read"), ("read", "admin"), ("Read",), "read"])
    def test_invalid_actions_rejected(self, actions):
        with pytest.raises(ValueError):
            ModuleDef(key="pipelines", display_name="P", actions=actions)

    def test_empty_actions_is_the_inert_form(self):
        assert ModuleDef(key="pipelines", display_name="P", actions=()).actions == ()


class _Repo:
    def __init__(self, modules):
        self.modules = list(modules)

    def list_modules(self):
        return list(self.modules)

    def upsert_module(self, module):  # pragma: no cover
        raise NotImplementedError


class TestRegistryLookup:
    def test_get_module(self):
        demo = ModuleDef(key="demo", display_name="Demo", actions=("read", "run"))
        registry = ModuleRegistry(repository=_Repo([*SEED_MODULES, demo]))
        assert registry.get_module("demo") == demo
        assert registry.get_module("catalog").actions == DEFAULT_ACTIONS

    def test_get_module_unknown_is_none(self):
        registry = ModuleRegistry(repository=None)
        assert registry.get_module("ghost") is None


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, *_args, **_kwargs):
        pass

    def fetchall(self):
        return self._rows


class TestRepositoryInvalidRowsAreInert:
    def _repo(self, rows):
        repo = ModuleRegistryRepository.__new__(ModuleRegistryRepository)

        @contextmanager
        def cursor():
            yield _FakeCursor(rows)

        return repo, cursor

    def _row(self, key, actions):
        return {
            "key": key,
            "display_name": key.title(),
            "description": None,
            "actions": actions,
            "is_protected": False,
        }

    def _list(self, rows):
        repo, cursor = self._repo(rows)
        with patch.object(ModuleRegistryRepository, "_get_cursor", lambda self: cursor()):
            return repo.list_modules()

    def test_invalid_row_kept_with_no_actions(self, caplog):
        modules = self._list(
            [
                self._row("catalog", ["read", "write", "manage"]),
                self._row("broken", ["read", "Bad Action"]),
                self._row("demo", '["read", "run"]'),
            ]
        )
        assert [m.key for m in modules] == ["catalog", "broken", "demo"]
        assert modules[0].actions == DEFAULT_ACTIONS
        assert modules[1].actions == ()
        assert modules[2].actions == ("read", "run")
        assert "broken" in caplog.text

    @pytest.mark.parametrize("actions", [[], {"read": 1}, "not json", '"read"', [1, 2], ["read", "read"], [{"x": 1}], [["read"]]])
    def test_corrupt_actions_become_inert(self, actions):
        (module,) = self._list([self._row("odd", actions)])
        assert module.key == "odd"
        assert module.actions == ()
