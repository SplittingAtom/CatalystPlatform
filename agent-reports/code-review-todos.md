# Catalyst Code Review - Remediation Todo List

**Generated:** 2026-01-20
**Review Agent:** code-reviewer
**Agent ID:** aa2db46

---

## Summary

| Severity | Count | Status |
|----------|-------|--------|
| CRITICAL | 3 | Pending |
| HIGH | 6 | Pending |
| MEDIUM | 9 | Pending |
| LOW | 7 | Pending |
| **Total** | **25** | **Pending** |

---

## CRITICAL (Must Fix Before Production)

### CR-001: SQL Injection Risk in Dynamic Query Construction
- **File:** `api/routes/service_accounts.py:163-186`
- **Issue:** Direct string interpolation for column names in SQL UPDATE
- **Fix:** Use explicit column names or whitelist allowed columns
- **Status:** [ ] Pending

### CR-002: Hardcoded Default JWT Secret
- **File:** `config/settings.py:71-73`
- **Issue:** JWT secret has fallback default value that could be used in production
- **Fix:** Raise error if `SUPABASE_JWT_SECRET` not set when auth is enabled
- **Status:** [ ] Pending

### CR-003: Raw SQL Execution Without Rate Limiting
- **File:** `api/routes/query.py:51-67`
- **Issue:** `/query/sql` endpoint allows arbitrary SQL without limits
- **Fix:** Implement query timeout, rate limiting, complexity analysis, result size limits
- **Status:** [ ] Pending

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
- **Fix:** Implement rate limiting (5 attempts/min), account lockout, exponential backoff
- **Status:** [ ] Pending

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
  - `ui/src/components/auth/auth-provider.tsx` (5 occurrences)
  - `ui/src/lib/supabase/client.ts` (8 occurrences)
  - `ui/src/lib/notebook-api.ts` (4 occurrences)
- **Issue:** 17+ console.log statements in production frontend code
- **Fix:** Remove or replace with proper logging
- **Status:** [ ] Pending

### CR-011: Missing Test Coverage for Authentication
- **File:** `tests/`
- **Issue:** 11,876 lines of auth code with no test coverage
- **Fix:** Add unit, integration, and E2E tests for auth system (target 80%+)
- **Status:** [ ] Pending

### CR-012: Synchronous Database Calls in Async Context
- **File:** `core/auth_repository.py`
- **Issue:** Synchronous psycopg2 calls blocking event loop
- **Fix:** Use asyncpg, run_in_executor(), or consistent sync endpoints
- **Status:** [ ] Pending

### CR-013: N+1 Query Pattern in User Retrieval
- **File:** `core/auth_repository.py:378-434`
- **Issue:** `_build_user()` makes multiple separate queries instead of JOINs
- **Fix:** Use single query with JOINs to fetch all related data
- **Status:** [ ] Pending

### CR-014: CORS Origin Wildcard Risk
- **File:** `config/settings.py:54-56`
- **Issue:** CORS allows wildcard which disables credential protection
- **Fix:** Add validation to prevent wildcard with credentials enabled
- **Status:** [ ] Pending

### CR-015: Missing Audit Logging for Critical Operations
- **Files:** `api/routes/query.py`, `api/routes/data.py`
- **Issue:** SQL queries and data access not audit logged
- **Fix:** Add audit logging for query execution, exports, bulk operations
- **Status:** [ ] Pending

### CR-016: Error Messages Leak Implementation Details
- **File:** `api/routes/query.py:67`
- **Issue:** Detailed error messages exposed to users
- **Fix:** Log details internally, return generic messages to users
- **Status:** [ ] Pending

### CR-017: Large Frontend File - User Management
- **File:** `ui/src/app/user-management/page.tsx` (1,307 lines)
- **Issue:** Exceeds 800-line guideline
- **Fix:** Extract tab components to separate files
- **Status:** [ ] Pending

### CR-018: Connection Pooling Not Implemented
- **File:** `core/auth_repository.py`
- **Issue:** Each request creates new database connection
- **Fix:** Use psycopg2.pool.ThreadedConnectionPool or asyncpg with pooling
- **Status:** [ ] Pending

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
- [ ] CR-001: SQL Injection Fix
- [ ] CR-002: JWT Secret Validation
- [ ] CR-003: Query Rate Limiting
- [ ] CR-006: Login Rate Limiting

### Sprint 2: Security High (Week 2)
- [ ] CR-004: Token Revocation
- [ ] CR-007: Timing Attack Fix
- [ ] CR-009: Input Validation
- [ ] CR-014: CORS Validation

### Sprint 3: Code Quality (Week 3)
- [ ] CR-005: Connection String Centralization
- [ ] CR-008: Split auth_repository.py
- [ ] CR-010: Remove console.log
- [ ] CR-017: Split user-management/page.tsx

### Sprint 4: Testing & Performance (Week 4)
- [ ] CR-011: Add Authentication Tests
- [ ] CR-012: Async Database Calls
- [ ] CR-013: N+1 Query Fix
- [ ] CR-018: Connection Pooling

### Backlog
- [ ] CR-015: Audit Logging
- [ ] CR-016: Error Message Sanitization
- [ ] CR-019 through CR-025: Low priority items

---

## Notes

- All security-related issues (CRITICAL, HIGH security) should be addressed before production deployment
- Test coverage for authentication should reach 80% minimum
- Consider security audit by external party before handling sensitive data
