"""Unit tests for core/module_registry.py — the dynamic module registry."""

import pytest

from core.module_registry import (
    MODULE_KEY_PATTERN,
    SEED_MODULES,
    ModuleDef,
    ModuleRegistry,
    ProtectedModuleError,
    is_valid_module_key,
)


class FakeRepository:
    """In-memory stand-in for ModuleRegistryRepository."""

    def __init__(self, modules=None, fail=False):
        self.modules = list(modules) if modules is not None else list(SEED_MODULES)
        self.fail = fail
        self.list_calls = 0

    def list_modules(self):
        self.list_calls += 1
        if self.fail:
            raise RuntimeError("db down")
        return list(self.modules)

    def upsert_module(self, module):
        if self.fail:
            raise RuntimeError("db down")
        # Mirror the SQL upsert: ON CONFLICT ... WHERE NOT modules.is_protected
        existing = next((m for m in self.modules if m.key == module.key), None)
        if existing is not None and existing.is_protected:
            raise ProtectedModuleError(module.key)
        self.modules = [m for m in self.modules if m.key != module.key] + [module]
        return module


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


DEMO = ModuleDef(key="demo", display_name="Demo", description="A demo module")


class TestSeedModules:
    def test_contains_all_current_modules(self):
        keys = {m.key for m in SEED_MODULES}
        assert keys == {
            "catalog", "ingestion", "query", "logs", "scheduler",
            "configurations", "user_management", "shield", "workspaces",
            "compute", "agents", "features", "directory",
        }

    def test_seed_modules_are_protected(self):
        assert all(m.is_protected for m in SEED_MODULES)


class TestModuleKeyValidation:
    @pytest.mark.parametrize("key", ["catalog", "user_management", "a1", "demo_v2"])
    def test_valid_keys(self, key):
        assert is_valid_module_key(key)

    @pytest.mark.parametrize("key", ["", "A", "1abc", "has space", "has-dash", "x", "_x"])
    def test_invalid_keys(self, key):
        assert not is_valid_module_key(key)

    def test_moduledef_rejects_invalid_key(self):
        with pytest.raises(ValueError):
            ModuleDef(key="Bad Key", display_name="Bad")


class TestModuleRegistry:
    def test_lists_modules_from_repository(self):
        repo = FakeRepository(modules=[*SEED_MODULES, DEMO])
        registry = ModuleRegistry(repository=repo)
        assert "demo" in registry.module_keys()
        assert len(registry.list_modules()) == len(SEED_MODULES) + 1

    def test_falls_back_to_seeds_without_repository(self):
        registry = ModuleRegistry(repository=None)
        assert registry.module_keys() == {m.key for m in SEED_MODULES}

    def test_caches_within_ttl(self):
        clock = FakeClock()
        repo = FakeRepository()
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        registry.list_modules()
        registry.list_modules()
        assert repo.list_calls == 1

    def test_refreshes_after_ttl(self):
        clock = FakeClock()
        repo = FakeRepository()
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        registry.list_modules()
        clock.advance(61)
        registry.list_modules()
        assert repo.list_calls == 2

    def test_register_invalidates_cache(self):
        clock = FakeClock()
        repo = FakeRepository()
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        assert "demo" not in registry.module_keys()
        registry.register(DEMO)
        assert "demo" in registry.module_keys()

    def test_register_without_repository_raises(self):
        registry = ModuleRegistry(repository=None)
        with pytest.raises(RuntimeError):
            registry.register(DEMO)

    def test_serves_stale_cache_when_repository_fails(self):
        clock = FakeClock()
        repo = FakeRepository(modules=[*SEED_MODULES, DEMO])
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        registry.list_modules()
        repo.fail = True
        clock.advance(61)
        # DB down after a successful load: keep serving the last good data.
        assert "demo" in registry.module_keys()

    def test_falls_back_to_seeds_when_repository_fails_cold(self):
        repo = FakeRepository(fail=True)
        registry = ModuleRegistry(repository=repo)
        assert registry.module_keys() == {m.key for m in SEED_MODULES}

    def test_list_modules_returns_immutable_tuple(self):
        registry = ModuleRegistry(repository=None)
        assert isinstance(registry.list_modules(), tuple)


class TestFallbackRetryThrottling:
    """Failed reads cache the served fallback so the hot path is not charged
    a failing DB round-trip per request — retries happen once per TTL."""

    def test_failed_cold_read_is_throttled(self):
        clock = FakeClock()
        repo = FakeRepository(fail=True)
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        assert registry.module_keys() == {m.key for m in SEED_MODULES}
        registry.list_modules()
        assert repo.list_calls == 1

    def test_failed_refresh_serves_stale_and_throttles(self):
        clock = FakeClock()
        repo = FakeRepository(modules=[*SEED_MODULES, DEMO])
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        registry.list_modules()
        repo.fail = True
        clock.advance(61)
        assert "demo" in registry.module_keys()
        registry.list_modules()
        assert repo.list_calls == 2  # one good load + one failed retry

    def test_retries_after_ttl_and_recovers(self):
        clock = FakeClock()
        repo = FakeRepository(modules=[*SEED_MODULES, DEMO], fail=True)
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        assert "demo" not in registry.module_keys()  # seed fallback
        repo.fail = False
        clock.advance(61)
        assert "demo" in registry.module_keys()


class TestProtectedModuleEnforcement:
    def test_register_over_protected_module_raises(self):
        # FakeRepository mirrors the SQL upsert's WHERE NOT is_protected guard.
        repo = FakeRepository()
        registry = ModuleRegistry(repository=repo)
        with pytest.raises(ProtectedModuleError):
            registry.register(ModuleDef(key="catalog", display_name="Hijacked"))

    def test_register_new_module_still_works(self):
        repo = FakeRepository()
        registry = ModuleRegistry(repository=repo)
        registered = registry.register(DEMO)
        assert registered.key == "demo"


class TestEmptyTableFallback:
    """An empty modules table is invalid (the seed migration always inserts
    the core modules) — treat it like a failed read, never cache it."""

    def test_empty_table_serves_seed_fallback(self):
        repo = FakeRepository(modules=[])
        registry = ModuleRegistry(repository=repo)
        assert registry.module_keys() == {m.key for m in SEED_MODULES}

    def test_empty_table_is_not_cached(self):
        clock = FakeClock()
        repo = FakeRepository(modules=[])
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        registry.list_modules()
        # Table is repopulated; the next read must see it immediately rather
        # than serving a cached empty result for the rest of the TTL.
        repo.modules = [*SEED_MODULES, DEMO]
        assert "demo" in registry.module_keys()

    def test_empty_table_serves_stale_cache_when_available(self):
        clock = FakeClock()
        repo = FakeRepository(modules=[*SEED_MODULES, DEMO])
        registry = ModuleRegistry(repository=repo, ttl_seconds=60, clock=clock)
        registry.list_modules()
        repo.modules = []
        clock.advance(61)
        assert "demo" in registry.module_keys()
