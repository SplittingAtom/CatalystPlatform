# Configuration Fallback System Improvements

## Executive Summary

The Catalyst AI Datalake uses a hybrid configuration system with a three-tier resolution chain: **Database → Environment Variables → Hardcoded Defaults**. While this provides flexibility, the current implementation creates risks of configuration mismatches, silent fallbacks, and debugging difficulties.

This document outlines the issues and proposes changes to make the configuration system more predictable, observable, and maintainable.

---

## Implementation Status

| Phase | Status | Date | Summary |
|-------|--------|------|---------|
| **Phase 1** | Complete | 2026-01-26 | Fixed missing import, added fallback logging |
| **Phase 2** | Complete | 2026-01-26 | Added ConfigSource enum, `get_with_source()`, `/config/v2/status/sources` endpoint |
| **Phase 3** | Complete | 2026-01-26 | Removed S3 credential fallbacks, added strict mode for feature flags |
| **Phase 4** | Pending | - | Replace custom .env loader, deprecate legacy env vars |
| **Phase 5** | Future | - | Optional improvements (drift detection, hot reload, schema validation) |

### Changes Made

#### Phase 1 Changes
- `api/routes/config_v2.py`: Added `import os` (line 4)
- `config/settings.py`: Added logging to `HybridConfigLoader.get()` for fallback detection
- `config/settings.py`: Added logging to `is_feature_enabled()` for env fallback

#### Phase 2 Changes
- `config/settings.py`: Added `ConfigSource` enum and `ConfigValue` dataclass
- `config/settings.py`: Added `get_with_source()` and `get_all_sources()` methods to `HybridConfigLoader`
- `api/routes/config_v2.py`: Added `GET /config/v2/status/sources` endpoint

#### Phase 3 Changes
- `core/storage_repository.py`: Removed env fallback in `test_bucket_connectivity()` - now returns error if no credentials
- `core/storage_repository.py`: Removed env fallback in `browse_bucket()` - now raises `ValueError` if no credentials
- `api/routes/health.py`: Removed env fallback in storage breakdown - now shows error per-bucket
- `config/settings.py`: Added `strict` parameter to `is_feature_enabled()`
- `config/settings.py`: Added `is_feature_enabled_strict()` convenience function

---

## Current State

### Configuration Resolution Flow

```
┌─────────────────────────────────────────────────────────────────┐
│                    Configuration Request                         │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  1. HybridConfigLoader Cache (TTL: 300s)                        │
│     - Check if cached value exists and is not expired           │
└─────────────────────────────────────────────────────────────────┘
                              │ (cache miss)
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  2. Database Query (app_config / feature_flags tables)          │
│     - Query Supabase App DB                                     │
│     - Silent failure → proceeds to fallback                     │
└─────────────────────────────────────────────────────────────────┘
                              │ (not found or error)
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  3. Environment Variable (.env file)                            │
│     - Uses CONFIG_KEY_MAPPING or auto-converts key format       │
│     - No indication that fallback occurred                      │
└─────────────────────────────────────────────────────────────────┘
                              │ (not found)
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  4. Hardcoded Default Value                                     │
│     - Defined in dataclass field defaults                       │
└─────────────────────────────────────────────────────────────────┘
```

### Key Files Involved

| File | Purpose | Lines of Interest |
|------|---------|-------------------|
| `config/settings.py` | Main config loader, HybridConfigLoader | 334-484, 540-560 |
| `api/routes/config_v2.py` | Config API endpoints | 101-128 |
| `api/main.py` | Custom .env loader | 12-24 |
| `core/storage_repository.py` | S3 credential fallback | 794-798, 1027-1028 |

---

## Identified Issues

### Issue 1: Missing Import in config_v2.py

**Severity**: Critical (Runtime Error)
**Location**: `api/routes/config_v2.py:111, 114, 122, 125`

The `/config/v2/status` endpoint uses `os.getenv()` but `os` is not imported at the top of the file.

```python
# Line 111 - Will raise NameError
db_backend=os.getenv("CATALOG_DB_BACKEND", "postgresql"),
```

**Impact**: Calling `GET /config/v2/status` raises `NameError: name 'os' is not defined`.

---

### Issue 2: Silent Fallback to Environment Variables

**Severity**: High
**Location**: `config/settings.py:417-427`

When database lookup fails or returns null, the system silently falls back to `.env` values. There is no logging or indication that a fallback occurred.

```python
# Line 417-427
value = self._get_from_db(key)
if value is not None:
    self._cache[cache_key] = (value, time.time())
    return value

# Fallback to environment - NO LOGGING
value = self._get_from_env(key, default)
```

**Impact**:
- Configuration mismatches go undetected
- Difficult to debug why a config value differs from database
- Production may use stale `.env` values without warning

---

### Issue 3: Credential Fallback in Storage Operations

**Severity**: High
**Location**: `core/storage_repository.py:797-798, 1027-1028`

S3 operations fall back to environment credentials when bucket-specific credentials are empty:

```python
access_key = bucket.access_key_id or os.getenv("S3_ACCESS_KEY", "")
secret_key = bucket.secret_access_key or os.getenv("S3_SECRET_KEY", "")
```

**Impact**:
- Operations may succeed with wrong credentials (masking configuration issues)
- Security risk: fallback credentials may have broader permissions
- Difficult to audit which credentials were actually used

---

### Issue 4: Feature Flag Environment Fallback

**Severity**: High
**Location**: `config/settings.py:540-560`

When the database is unavailable, feature flags fall back to environment variables:

```python
# Line 558-560
env_key = f"FEATURE_{flag_key.upper()}"
return os.getenv(env_key, "false").lower() == "true"
```

**Impact**:
- Auth could be enabled/disabled unexpectedly if database is temporarily unavailable
- Security-critical feature states may not match intended configuration
- Inconsistent behavior during database failovers

---

### Issue 5: Custom .env Loader Instead of Standard Library

**Severity**: Medium
**Location**: `api/main.py:12-24`

A custom `.env` loader is used instead of the standard `python-dotenv` library:

```python
def load_env_file():
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        with open(env_path) as f:
            for line in f:
                # ... custom parsing
                os.environ.setdefault(key.strip(), value.strip())
```

**Impact**:
- Doesn't handle quoted values properly (e.g., `KEY="value with spaces"`)
- No support for multi-line values
- No support for variable interpolation
- Inconsistent with other Python projects

---

### Issue 6: Dual Database Connection String Fallback

**Severity**: Medium
**Location**: `config/settings.py:180-184, 298-303`

AppDbConfig has a nested fallback chain for environment variables:

```python
pg_host = os.getenv("APP_DB_HOST", os.getenv("SUPABASE_DB_HOST", "localhost"))
pg_password = os.getenv("APP_DB_PASSWORD", os.getenv("SUPABASE_DB_PASSWORD", ""))
```

**Impact**:
- Confusing precedence: Which env var should be set?
- Partial configuration (some APP_DB_* set, some SUPABASE_DB_*) leads to unpredictable behavior
- Documentation burden

---

### Issue 7: No Configuration Source Observability

**Severity**: Medium
**Location**: Throughout `config/settings.py`

There is no way to determine where a configuration value came from (database, environment, or default).

**Impact**:
- Cannot audit configuration sources
- Debugging configuration issues requires code tracing
- No visibility in monitoring/logging

---

### Issue 8: Cache Invalidation Gaps

**Severity**: Low
**Location**: `config/settings.py:429-447, 531-537`

The `invalidate_settings_cache()` function clears both the LRU cache and hybrid loader cache, but:
- Does not notify running processes in multi-worker deployments
- 300-second TTL means up to 5 minutes of stale data after database changes

**Impact**:
- Configuration changes may not take effect immediately
- Inconsistent state across workers

---

## Proposed Changes

### Phase 1: Critical Fixes

#### 1.1 Add Missing Import to config_v2.py

**File**: `api/routes/config_v2.py`
**Change**: Add `import os` to imports

```python
# Line 3 - Add this import
import os
```

**Effort**: Minimal
**Risk**: None

---

#### 1.2 Add Fallback Logging to HybridConfigLoader

**File**: `config/settings.py`
**Change**: Log when fallback occurs with source information

```python
def get(self, key: str, default: Any = None, bypass_cache: bool = False) -> Any:
    cache_key = f"{key}:{self._environment}"

    # Check cache
    if not bypass_cache and cache_key in self._cache:
        value, timestamp = self._cache[cache_key]
        if time.time() - timestamp < self._cache_ttl:
            return value

    # Try database first
    value = self._get_from_db(key)
    if value is not None:
        logger.debug(f"Config '{key}' loaded from database")
        self._cache[cache_key] = (value, time.time())
        return value

    # Fallback to environment
    value = self._get_from_env(key, default)
    if value is not None:
        logger.warning(
            f"Config '{key}' not in database, using environment fallback"
        )
        self._cache[cache_key] = (value, time.time())
    else:
        logger.warning(
            f"Config '{key}' not in database or environment, using default: {default}"
        )
    return value
```

**Effort**: Low
**Risk**: Low (logging only)

---

### Phase 2: Observability Improvements

#### 2.1 Add Configuration Source Tracking

**File**: `config/settings.py`
**Change**: Track where each config value came from

```python
from enum import Enum
from dataclasses import dataclass

class ConfigSource(Enum):
    DATABASE = "database"
    ENVIRONMENT = "environment"
    DEFAULT = "default"
    CACHE = "cache"

@dataclass
class ConfigValue:
    value: Any
    source: ConfigSource
    key: str
    cached_at: Optional[float] = None
```

Add method to HybridConfigLoader:

```python
def get_with_source(self, key: str, default: Any = None) -> ConfigValue:
    """Get configuration value with source information."""
    # ... implementation
```

**Effort**: Medium
**Risk**: Low

---

#### 2.2 Add Configuration Audit Endpoint

**File**: `api/routes/config_v2.py`
**Change**: Add endpoint to show config sources

```python
@router.get("/status/sources")
def get_config_sources():
    """Get all config values with their sources (database/env/default)."""
    loader = get_hybrid_loader()

    sources = {}
    for key in CONFIG_KEY_MAPPING.keys():
        config_value = loader.get_with_source(key)
        sources[key] = {
            "value": "********" if "secret" in key or "password" in key else config_value.value,
            "source": config_value.source.value,
        }

    return {"sources": sources}
```

**Effort**: Medium
**Risk**: Low

---

### Phase 3: Eliminate Unnecessary Fallbacks

#### 3.1 Remove Credential Fallback in Storage Operations

**File**: `core/storage_repository.py`
**Change**: Require bucket-specific credentials, fail explicitly

```python
# Replace lines 797-798 and 1027-1028 with:
access_key = bucket.access_key_id
secret_key = bucket.secret_access_key

if not access_key or not secret_key:
    raise ValueError(
        f"Bucket '{bucket.name}' has no credentials configured. "
        "Set access_key_id and secret_access_key in the bucket configuration."
    )
```

**Effort**: Low
**Risk**: Medium (may break existing setups relying on fallback)
**Migration**: Document requirement, add validation in bucket creation

---

#### 3.2 Add Strict Mode for Feature Flags

**File**: `config/settings.py`
**Change**: Add option to fail instead of falling back for critical flags

```python
def is_feature_enabled(flag_key: str, strict: bool = False) -> bool:
    """
    Check if a feature flag is enabled.

    Args:
        flag_key: Feature flag key
        strict: If True, raise error instead of falling back to env

    Returns:
        True if enabled, False otherwise
    """
    loader = get_hybrid_loader()

    if loader.is_db_available() and loader._repository:
        try:
            return loader._repository.is_flag_enabled(flag_key)
        except Exception as e:
            if strict:
                raise RuntimeError(
                    f"Cannot load feature flag '{flag_key}' from database: {e}"
                )
            logger.error(f"Database error for flag '{flag_key}', using env fallback: {e}")

    if strict:
        raise RuntimeError(
            f"Feature flag '{flag_key}' not available in database (strict mode)"
        )

    # Fallback to environment variable
    env_key = f"FEATURE_{flag_key.upper()}"
    return os.getenv(env_key, "false").lower() == "true"
```

Use strict mode for security-critical flags:

```python
def is_auth_enabled() -> bool:
    return is_feature_enabled("auth_enabled", strict=False)  # Keep backwards compatible
```

**Effort**: Medium
**Risk**: Low

---

### Phase 4: Standardization

#### 4.1 Replace Custom .env Loader with python-dotenv

**File**: `api/main.py`
**Change**: Use standard library for .env loading

```python
# Remove custom load_env_file() function
# Replace with:
from dotenv import load_dotenv

env_path = Path(__file__).parent.parent / ".env"
load_dotenv(env_path, override=False)
```

Add to requirements:
```
python-dotenv>=1.0.0
```

**Effort**: Low
**Risk**: Low (python-dotenv is well-tested)

---

#### 4.2 Consolidate Database Connection Environment Variables

**File**: `config/settings.py`
**Change**: Deprecate `SUPABASE_DB_*` in favor of `APP_DB_*`

```python
@dataclass
class AppDbConfig:
    """Application database configuration."""

    pg_host: str = field(default_factory=lambda: _get_db_env("HOST", "localhost"))
    pg_port: int = field(default_factory=lambda: int(_get_db_env("PORT", "5433")))
    # ...

def _get_db_env(suffix: str, default: str) -> str:
    """Get DB config with deprecation warning for old env vars."""
    value = os.getenv(f"APP_DB_{suffix}")
    if value:
        return value

    legacy = os.getenv(f"SUPABASE_DB_{suffix}")
    if legacy:
        logger.warning(
            f"SUPABASE_DB_{suffix} is deprecated, use APP_DB_{suffix} instead"
        )
        return legacy

    return default
```

**Effort**: Medium
**Risk**: Low (backwards compatible with warning)

---

### Phase 5: Future Improvements (Optional)

#### 5.1 Add Configuration Drift Detection

Add scheduled job to compare database config with `.env` file and alert on differences.

#### 5.2 Add Hot Reload Support

Implement configuration change notifications across workers using Redis pub/sub or database triggers.

#### 5.3 Add Configuration Schema Validation

Validate configuration values against expected types and ranges at startup.

---

## Implementation Priority

| Priority | Issue | Effort | Risk | Phase |
|----------|-------|--------|------|-------|
| P0 | Missing `import os` | Minimal | None | 1 |
| P1 | Add fallback logging | Low | Low | 1 |
| P2 | Config source tracking | Medium | Low | 2 |
| P2 | Config audit endpoint | Medium | Low | 2 |
| P3 | Remove credential fallback | Low | Medium | 3 |
| P3 | Strict mode for flags | Medium | Low | 3 |
| P4 | Replace custom .env loader | Low | Low | 4 |
| P4 | Consolidate DB env vars | Medium | Low | 4 |

---

## Testing Requirements

### Unit Tests

1. Test HybridConfigLoader with database unavailable → verify logging
2. Test `get_with_source()` returns correct source enum
3. Test strict mode raises errors when database unavailable
4. Test deprecation warnings for legacy env vars

### Integration Tests

1. Test `/config/v2/status` endpoint returns valid response
2. Test `/config/v2/status/sources` shows correct sources
3. Test bucket operations fail with clear error when no credentials

### Migration Tests

1. Verify existing `.env` files work after python-dotenv switch
2. Verify existing `SUPABASE_DB_*` env vars still work with warning

---

## Rollback Plan

All changes are additive or backwards-compatible:

1. **Logging changes**: Can be reverted by removing log statements
2. **New endpoints**: Can be disabled in router
3. **Strict mode**: Defaults to non-strict (current behavior)
4. **python-dotenv**: Falls back gracefully if package missing
5. **Deprecation warnings**: Only produce warnings, don't break functionality

---

## Success Criteria

1. No configuration values silently fall back without a log entry
2. `/config/v2/status` endpoint works without errors
3. Operators can identify configuration sources via API or logs
4. Storage operations fail fast with clear error when credentials missing
5. All existing deployments continue working without changes
