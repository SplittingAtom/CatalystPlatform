# Catalyst Code Review - Remediation Todo List

**Generated:** 2026-01-20
**Review Agent:** code-reviewer
**Agent ID:** aa2db46

---

## Summary

| Severity | Count | Pending | Fixed |
|----------|-------|---------|-------|
| CRITICAL | 3 | 0 | 3 |
| HIGH | 6 | 5 | 1 |
| MEDIUM | 9 | 2 | 7 |
| LOW | 7 | 7 | 0 |
| **Total** | **25** | **14** | **11** |

---

## CRITICAL (Must Fix Before Production)

### CR-001: SQL Injection Risk in Dynamic Query Construction
- **File:** `api/routes/service_accounts.py:163-186`
- **Issue:** Direct string interpolation for column names in SQL UPDATE
- **Fix:** Replaced with explicit `_SERVICE_ACCOUNT_UPDATABLE_COLUMNS` whitelist; only whitelisted columns can appear in UPDATE
- **Status:** [x] Fixed (2026-02-15)

### CR-002: Hardcoded Default JWT Secret
- **File:** `config/settings.py:71-73`, `api/main.py` (startup)
- **Issue:** JWT secret has fallback default value that could be used in production
- **Fix:** Startup validation raises `RuntimeError` if auth is enabled and `SUPABASE_JWT_SECRET` is empty; warns on weak/placeholder secrets
- **Status:** [x] Fixed (2026-02-15)

### CR-003: Raw SQL Execution Without Rate Limiting
- **File:** `api/routes/query.py`
- **Issue:** `/query/sql` endpoint allows arbitrary SQL without per-endpoint limits
- **Fix:** Added per-user query rate limiter (20/min, 200/hr via Valkey or in-memory fallback) on `/sql`, `/sql/paginated`, `/ctas`, `/explain`; enforced `max_result_rows` limit on `/sql` results; existing timeout middleware already covers query timeouts (120s)
- **Status:** [x] Fixed (2026-02-15)

---

## HIGH (Should Fix)

### CR-004: Missing Authentication Token Revocation
- **File:** `api/routes/auth.py:287-327`
- **Issue:** Logout does not invalidate JWT tokens
- **Fix:** Implement token blocklist in Redis or database
- **Status:** [ ] Pending

### CR-005: Database Connection String Duplication
- **Files:**
  - `api/middleware/auth.py:125-129`
  - `api/routes/auth.py:247-251`
  - `api/routes/users.py:35-40`
  - `api/routes/service_accounts.py:35-39`
- **Issue:** Connection strings with passwords constructed inline in 4+ places
- **Fix:** Create single factory function in `config/settings.py`
- **Status:** [ ] Pending

### CR-006: No Login Rate Limiting or Account Lockout
- **File:** `api/routes/auth.py:71-109`
- **Issue:** Login endpoint vulnerable to brute force attacks
- **Fix:** Added per-email and per-IP rate limiting (5/min, 60/hr) via SlidingWindowRateLimiter/ValkeyRateLimiter; progressive account lockout (5→1min, 10→5min, 20→1hr) via InMemoryLockoutTracker/ValkeyLockoutTracker; wired existing `log_login_success()`/`log_login_failure()` audit methods
- **Status:** [x] Fixed (2026-02-15)

### CR-007: API Key Timing Attack Vulnerability
- **File:** `core/auth_repository.py:1088-1112`
- **Issue:** API key validation leaks timing information about valid prefixes
- **Fix:** Use constant-time comparison for entire validation flow
- **Status:** [ ] Pending

### CR-008: Large File - auth_repository.py
- **File:** `core/auth_repository.py` (1,256 lines)
- **Issue:** Exceeds 800-line guideline, difficult to maintain
- **Fix:** Split into separate repository files:
  - `repositories/user_repository.py`
  - `repositories/role_repository.py`
  - `repositories/group_repository.py`
  - `repositories/service_account_repository.py`
  - `repositories/audit_repository.py`
- **Status:** [ ] Pending

### CR-009: Missing Input Validation on User Creation
- **File:** `api/routes/users.py:89-132`
- **Issue:** No validation for display name length/format, HTML injection prevention
- **Fix:** Add Pydantic validators or sanitization
- **Status:** [ ] Pending

---

## MEDIUM (Consider Fixing)

### CR-010: Console.log Statements in Production Code
- **Files:**
  - `ui/src/components/domains/tables-sidebar.tsx` (debug console.log removed)
  - `ui/src/lib/supabase/client.ts` (verbose config logging removed)
- **Issue:** Debug console.log statements in production frontend code
- **Fix:** Removed debug console.log and verbose config error logging
- **Status:** [x] Fixed (2026-02-15)

### CR-011: Missing Test Coverage for Authentication
- **File:** `tests/`
- **Issue:** 11,876 lines of auth code with no test coverage
- **Fix:** Add unit, integration, and E2E tests for auth system (target 80%+)
- **Status:** [ ] Pending

### CR-012: Synchronous Database Calls in Async Context
- **Files:** `api/routes/users.py`, `api/routes/service_accounts.py`, `api/routes/roles.py`, `api/routes/groups.py`
- **Issue:** Synchronous psycopg2 calls in `async def` handlers blocking event loop
- **Fix:** Changed `async def` to `def` for all sync-only route handlers (FastAPI auto-threads `def` handlers)
- **Status:** [x] Fixed (2026-02-15)

### CR-013: N+1 Query Pattern in User Retrieval
- **File:** `core/auth_repository.py:_build_user()`
- **Issue:** `_build_user()` called `get_role()` per group (opening new connections)
- **Fix:** Batch-fetch all roles and permissions with IN queries using existing cursor
- **Status:** [x] Fixed (2026-02-15)

### CR-014: CORS Origin Wildcard Risk
- **File:** `config/settings.py`
- **Issue:** CORS allows wildcard which disables credential protection
- **Fix:** CORS wildcard with credentials is now rejected (commit b22f1f0)
- **Status:** [x] Fixed (2026-02-14)

### CR-015: Missing Audit Logging for Critical Operations
- **File:** `api/routes/query.py`
- **Issue:** SQL queries and data access not audit logged
- **Fix:** Added `catalyst.audit.query` logger with user, IP, SQL preview for /sql, /sql/paginated, /ctas
- **Status:** [x] Fixed (2026-02-15)

### CR-016: Error Messages Leak Implementation Details
- **File:** `api/routes/query.py`
- **Issue:** Detailed error messages exposed to users
- **Fix:** Error messages sanitized (commit b22f1f0)
- **Status:** [x] Fixed (2026-02-14)

### CR-017: Large Frontend File - User Management
- **File:** `ui/src/app/user-management/page.tsx` (now 166 lines)
- **Issue:** Previously exceeded 800-line guideline
- **Fix:** Tab components extracted to `user-management/components/` directory
- **Status:** [x] Fixed (previously resolved)

### CR-018: Connection Pooling Not Implemented
- **File:** `core/base_repository.py`, `core/db_pool.py`
- **Issue:** Previously each request created new database connection
- **Fix:** `BaseRepository` uses `ConnectionPoolManager` by default (`use_pool=True`)
- **Status:** [x] Fixed (previously resolved)

---

## LOW (Nice to Have)

### CR-019: Unused Import
- **File:** `core/api_keys.py:5`
- **Issue:** `hashlib` imported but never used
- **Fix:** Remove unused import
- **Status:** [ ] Pending

### CR-020: Magic Numbers
- **File:** `core/api_keys.py:26-27`
- **Issue:** Magic number 32 used without explanation
- **Fix:** Add named constants (e.g., `API_KEY_ENTROPY_BITS = 256`)
- **Status:** [ ] Pending

### CR-021: Inconsistent Error Handling Patterns
- **Files:** Various route files
- **Issue:** Mixed try/except vs letting exceptions propagate
- **Fix:** Standardize with global exception handler
- **Status:** [ ] Pending

### CR-022: Missing JSDoc Documentation
- **File:** `ui/src/lib/api.ts`
- **Issue:** No JSDoc explaining function purposes
- **Fix:** Add JSDoc comments for public functions
- **Status:** [ ] Pending

### CR-023: Consider Caching User Permissions
- **Issue:** Permissions recalculated on every request
- **Fix:** Cache with short TTL, invalidate on role/group changes
- **Status:** [ ] Pending

### CR-024: Duplicate Type Definitions
- **Issue:** Some types defined in multiple places
- **Fix:** Consolidate into shared type files
- **Status:** [ ] Pending

### CR-025: Missing Retry Logic for External Services
- **Issue:** External API calls (Supabase) have no retry logic
- **Fix:** Add exponential backoff retry for transient failures
- **Status:** [ ] Pending

---

## Recommended Sprint Plan

### Sprint 1: Security Critical (Week 1)
- [x] CR-001: SQL Injection Fix (**Fixed**)
- [x] CR-002: JWT Secret Validation (**Fixed**)
- [x] CR-003: Query Rate Limiting (**Fixed**)
- [x] CR-006: Login Rate Limiting (**Fixed**)

### Sprint 2: Security High (Week 2)
- [ ] CR-004: Token Revocation
- [ ] CR-007: Timing Attack Fix
- [ ] CR-009: Input Validation
- [x] CR-014: CORS Validation (**Fixed**)

### Sprint 3: Code Quality (Week 3)
- [ ] CR-005: Connection String Centralization
- [ ] CR-008: Split auth_repository.py
- [x] CR-010: Remove console.log (**Fixed**)
- [x] CR-017: Split user-management/page.tsx (**Fixed**)

### Sprint 4: Testing & Performance (Week 4)
- [ ] CR-011: Add Authentication Tests
- [x] CR-012: Async Database Calls (**Fixed**)
- [x] CR-013: N+1 Query Fix (**Fixed**)
- [x] CR-018: Connection Pooling (**Fixed**)

### Backlog
- [x] CR-015: Audit Logging (**Fixed**)
- [x] CR-016: Error Message Sanitization (**Fixed**)
- [ ] CR-019 through CR-025: Low priority items

---

## Notes

- All security-related issues (CRITICAL, HIGH security) should be addressed before production deployment
- Test coverage for authentication should reach 80% minimum
- Consider security audit by external party before handling sensitive data
