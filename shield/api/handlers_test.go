package api

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/golang-jwt/jwt/v5"

	"github.com/catalyst/shield/engine"
	"github.com/catalyst/shield/models"
)

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// testServer creates a Server suitable for handler unit tests. It uses real
// in-memory caches but nil store/pool — callers must only exercise code paths
// that don't touch the database.
func testServer() *Server {
	return &Server{
		cache:          engine.NewCache(60),
		maskingCache:   engine.NewMaskingCache(60),
		rowFilterCache: engine.NewRowFilterCache(60),
	}
}

// callHandler invokes a handler and returns the status code. If the handler
// panics (e.g. due to nil store), it returns -1. This lets validation tests
// distinguish "passed validation, hit nil store" from "returned 400".
func callHandler(handler func(http.ResponseWriter, *http.Request), rec *httptest.ResponseRecorder, req *http.Request) (statusCode int) {
	defer func() {
		if r := recover(); r != nil {
			statusCode = -1 // panicked past validation
		}
	}()
	handler(rec, req)
	return rec.Code
}

func jsonBody(v interface{}) *bytes.Buffer {
	b, _ := json.Marshal(v)
	return bytes.NewBuffer(b)
}

func decodeJSON(t *testing.T, rec *httptest.ResponseRecorder, v interface{}) {
	t.Helper()
	if err := json.NewDecoder(rec.Body).Decode(v); err != nil {
		t.Fatalf("failed to decode response body: %v", err)
	}
}

func makeToken(t *testing.T, secret string, claims jwt.MapClaims) string {
	t.Helper()
	tok := jwt.NewWithClaims(jwt.SigningMethodHS256, claims)
	s, err := tok.SignedString([]byte(secret))
	if err != nil {
		t.Fatalf("failed to sign token: %v", err)
	}
	return s
}

// chiCtx injects chi URL parameters into the request context.
func chiCtx(r *http.Request, key, value string) *http.Request {
	rctx := chi.NewRouteContext()
	rctx.URLParams.Add(key, value)
	return r.WithContext(context.WithValue(r.Context(), chi.RouteCtxKey, rctx))
}

// ===========================================================================
// JWTAuth Middleware
// ===========================================================================

func TestJWTAuth_SkipsHealthEndpoint(t *testing.T) {
	handler := JWTAuth("my-secret")(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))

	req := httptest.NewRequest(http.MethodGet, "/health", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Errorf("expected 200 for /health, got %d", rec.Code)
	}
}

func TestJWTAuth_SkipsEvaluateEndpoint(t *testing.T) {
	handler := JWTAuth("my-secret")(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))

	req := httptest.NewRequest(http.MethodPost, "/evaluate", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Errorf("expected 200 for /evaluate, got %d", rec.Code)
	}
}

func TestJWTAuth_SkipsWhenNoSecret(t *testing.T) {
	handler := JWTAuth("")(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))

	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Errorf("expected 200 when no secret, got %d", rec.Code)
	}
}

func TestJWTAuth_RejectsMissingHeader(t *testing.T) {
	handler := JWTAuth("secret")(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Fatal("handler should not be called")
	}))

	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusUnauthorized {
		t.Errorf("expected 401, got %d", rec.Code)
	}
}

func TestJWTAuth_RejectsInvalidFormat(t *testing.T) {
	handler := JWTAuth("secret")(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Fatal("handler should not be called")
	}))

	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	req.Header.Set("Authorization", "Basic abc123")
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusUnauthorized {
		t.Errorf("expected 401, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "invalid Authorization header format" {
		t.Errorf("unexpected error message: %s", resp["error"])
	}
}

func TestJWTAuth_RejectsExpiredToken(t *testing.T) {
	secret := "test-secret"
	token := makeToken(t, secret, jwt.MapClaims{
		"sub": "user-1",
		"exp": time.Now().Add(-1 * time.Hour).Unix(),
	})

	handler := JWTAuth(secret)(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Fatal("handler should not be called")
	}))

	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusUnauthorized {
		t.Errorf("expected 401, got %d", rec.Code)
	}
}

func TestJWTAuth_RejectsWrongSignature(t *testing.T) {
	token := makeToken(t, "wrong-secret", jwt.MapClaims{
		"sub": "user-1",
		"exp": time.Now().Add(1 * time.Hour).Unix(),
	})

	handler := JWTAuth("correct-secret")(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Fatal("handler should not be called")
	}))

	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusUnauthorized {
		t.Errorf("expected 401, got %d", rec.Code)
	}
}

func TestJWTAuth_ValidTokenExtractsClaims(t *testing.T) {
	secret := "test-secret"
	token := makeToken(t, secret, jwt.MapClaims{
		"sub":   "user-42",
		"email": "test@example.com",
		"role":  "admin",
		"exp":   time.Now().Add(1 * time.Hour).Unix(),
	})

	var capturedUserID, capturedEmail string
	handler := JWTAuth(secret)(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		capturedUserID = UserIDFromContext(r.Context())
		capturedEmail = UserEmailFromContext(r.Context())
		w.WriteHeader(http.StatusOK)
	}))

	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d", rec.Code)
	}
	if capturedUserID != "user-42" {
		t.Errorf("expected user_id 'user-42', got %q", capturedUserID)
	}
	if capturedEmail != "test@example.com" {
		t.Errorf("expected email 'test@example.com', got %q", capturedEmail)
	}
}

func TestJWTAuth_ValidTokenWithoutOptionalClaims(t *testing.T) {
	secret := "test-secret"
	token := makeToken(t, secret, jwt.MapClaims{
		"exp": time.Now().Add(1 * time.Hour).Unix(),
	})

	var capturedUserID string
	handler := JWTAuth(secret)(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		capturedUserID = UserIDFromContext(r.Context())
		w.WriteHeader(http.StatusOK)
	}))

	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d", rec.Code)
	}
	if capturedUserID != "" {
		t.Errorf("expected empty user_id, got %q", capturedUserID)
	}
}

// ===========================================================================
// Context Helpers
// ===========================================================================

func TestUserIDFromContext_NoValue(t *testing.T) {
	ctx := context.Background()
	if v := UserIDFromContext(ctx); v != "" {
		t.Errorf("expected empty string, got %q", v)
	}
}

func TestUserIDFromContext_WithValue(t *testing.T) {
	ctx := context.WithValue(context.Background(), contextKeyUserID, "user-99")
	if v := UserIDFromContext(ctx); v != "user-99" {
		t.Errorf("expected 'user-99', got %q", v)
	}
}

func TestUserEmailFromContext_NoValue(t *testing.T) {
	ctx := context.Background()
	if v := UserEmailFromContext(ctx); v != "" {
		t.Errorf("expected empty string, got %q", v)
	}
}

func TestUserEmailFromContext_WithValue(t *testing.T) {
	ctx := context.WithValue(context.Background(), contextKeyUserEmail, "a@b.com")
	if v := UserEmailFromContext(ctx); v != "a@b.com" {
		t.Errorf("expected 'a@b.com', got %q", v)
	}
}

// ===========================================================================
// handleEvaluate — Validation
// ===========================================================================

func TestHandleEvaluate_InvalidJSON(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodPost, "/evaluate", bytes.NewBufferString("{bad"))
	rec := httptest.NewRecorder()

	s.handleEvaluate(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleEvaluate_MissingUserID(t *testing.T) {
	s := testServer()
	body := jsonBody(models.EvalRequest{
		Tables: []models.TableRef{{Catalog: "c", Namespace: "n", Table: "t"}},
	})
	req := httptest.NewRequest(http.MethodPost, "/evaluate", body)
	rec := httptest.NewRecorder()

	s.handleEvaluate(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "user_id is required" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleEvaluate_MissingTables(t *testing.T) {
	s := testServer()
	body := jsonBody(models.EvalRequest{UserID: "user-1"})
	req := httptest.NewRequest(http.MethodPost, "/evaluate", body)
	rec := httptest.NewRecorder()

	s.handleEvaluate(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "at least one table is required" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

// ===========================================================================
// handleEvaluate — Super Admin Bypass
// ===========================================================================

func TestHandleEvaluate_SuperAdminBypass(t *testing.T) {
	s := testServer()
	body := jsonBody(models.EvalRequest{
		UserID:       "admin-1",
		IsSuperAdmin: true,
		Tables: []models.TableRef{
			{Catalog: "c", Namespace: "n", Table: "t1"},
			{Catalog: "c", Namespace: "n", Table: "t2"},
		},
	})
	req := httptest.NewRequest(http.MethodPost, "/evaluate", body)
	rec := httptest.NewRecorder()

	s.handleEvaluate(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d", rec.Code)
	}

	var resp models.EvalResponse
	decodeJSON(t, rec, &resp)

	if len(resp.Results) != 2 {
		t.Fatalf("expected 2 results, got %d", len(resp.Results))
	}
	for i, r := range resp.Results {
		if !r.Allowed {
			t.Errorf("result[%d]: expected allowed=true", i)
		}
		if r.MatchedPolicy != "super_admin" {
			t.Errorf("result[%d]: expected matched_policy 'super_admin', got %q", i, r.MatchedPolicy)
		}
	}
	if resp.Masking != nil {
		t.Errorf("expected nil masking for super admin, got %v", resp.Masking)
	}
}

func TestHandleEvaluate_SuperAdminTableIdentifiers(t *testing.T) {
	s := testServer()
	body := jsonBody(models.EvalRequest{
		UserID:       "admin-1",
		IsSuperAdmin: true,
		Tables: []models.TableRef{
			{Catalog: "baseball", Namespace: "mlb", Table: "batting"},
		},
	})
	req := httptest.NewRequest(http.MethodPost, "/evaluate", body)
	rec := httptest.NewRecorder()

	s.handleEvaluate(rec, req)

	var resp models.EvalResponse
	decodeJSON(t, rec, &resp)

	if resp.Results[0].Table != "baseball.mlb.batting" {
		t.Errorf("expected 'baseball.mlb.batting', got %q", resp.Results[0].Table)
	}
}

// ===========================================================================
// handleCreatePolicy — Validation
// ===========================================================================

func TestHandleCreatePolicy_InvalidJSON(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodPost, "/policies", bytes.NewBufferString("{bad"))
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleCreatePolicy_MissingName(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		PolicyType: "access",
		Effect:     "allow",
		Priority:   10,
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "name is required" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleCreatePolicy_MissingPolicyType(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:   "test",
		Effect: "allow",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "policy_type is required" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleCreatePolicy_InvalidEffect(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:       "test",
		PolicyType: "access",
		Effect:     "block",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "effect must be 'allow' or 'deny'" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleCreatePolicy_InvalidPriorityTooLow(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:       "test",
		PolicyType: "access",
		Effect:     "allow",
		Priority:   -1,
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleCreatePolicy_InvalidPriorityTooHigh(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:       "test",
		PolicyType: "access",
		Effect:     "allow",
		Priority:   1000001,
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleCreatePolicy_MaskingMissingColumns(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:            "mask PII",
		PolicyType:      "masking",
		Effect:          "allow",
		Priority:        10,
		MaskingFunction: "redact",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "masking_columns required for masking policies" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleCreatePolicy_MaskingTooManyColumns(t *testing.T) {
	s := testServer()
	cols := make([]string, 101)
	for i := range cols {
		cols[i] = "col"
	}
	body := jsonBody(models.PolicyCreate{
		Name:            "too many",
		PolicyType:      "masking",
		Effect:          "allow",
		Priority:        10,
		MaskingColumns:  cols,
		MaskingFunction: "redact",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "too many masking columns (max 100)" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleCreatePolicy_MaskingInvalidColumnName(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:            "bad col",
		PolicyType:      "masking",
		Effect:          "allow",
		Priority:        10,
		MaskingColumns:  []string{"email", "col with space"},
		MaskingFunction: "redact",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleCreatePolicy_MaskingEmptyColumnName(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:            "empty col",
		PolicyType:      "masking",
		Effect:          "allow",
		Priority:        10,
		MaskingColumns:  []string{""},
		MaskingFunction: "redact",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleCreatePolicy_MaskingInvalidFunction(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:            "bad func",
		PolicyType:      "masking",
		Effect:          "allow",
		Priority:        10,
		MaskingColumns:  []string{"email"},
		MaskingFunction: "encrypt",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	s.handleCreatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "masking_function must be one of: redact, hash, nullify, partial" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleCreatePolicy_MaskingValidFunctions(t *testing.T) {
	for _, fn := range []string{"redact", "hash", "nullify", "partial"} {
		t.Run(fn, func(t *testing.T) {
			s := testServer()
			body := jsonBody(models.PolicyCreate{
				Name:            "mask " + fn,
				PolicyType:      "masking",
				Effect:          "allow",
				Priority:        10,
				MaskingColumns:  []string{"email"},
				MaskingFunction: fn,
			})
			req := httptest.NewRequest(http.MethodPost, "/policies", body)
			rec := httptest.NewRecorder()

			code := callHandler(s.handleCreatePolicy, rec, req)
			if code == http.StatusBadRequest {
				t.Errorf("function %q should pass validation but got 400", fn)
			}
		})
	}
}

func TestHandleCreatePolicy_MaskingColumnNameValidPatterns(t *testing.T) {
	validNames := []string{"email", "first_name", "col123", "_private", "catalog.schema.col"}
	for _, name := range validNames {
		t.Run(name, func(t *testing.T) {
			s := testServer()
			body := jsonBody(models.PolicyCreate{
				Name:            "test",
				PolicyType:      "masking",
				Effect:          "allow",
				Priority:        10,
				MaskingColumns:  []string{name},
				MaskingFunction: "redact",
			})
			req := httptest.NewRequest(http.MethodPost, "/policies", body)
			rec := httptest.NewRecorder()

			code := callHandler(s.handleCreatePolicy, rec, req)
			if code == http.StatusBadRequest {
				t.Errorf("column name %q should be valid but got 400", name)
			}
		})
	}
}

func TestHandleCreatePolicy_MaskingColumnNameInvalidPatterns(t *testing.T) {
	invalidNames := []string{"col with space", "123col", "col@special", "col;drop"}
	for _, name := range invalidNames {
		t.Run(name, func(t *testing.T) {
			s := testServer()
			body := jsonBody(models.PolicyCreate{
				Name:            "test",
				PolicyType:      "masking",
				Effect:          "allow",
				Priority:        10,
				MaskingColumns:  []string{name},
				MaskingFunction: "redact",
			})
			req := httptest.NewRequest(http.MethodPost, "/policies", body)
			rec := httptest.NewRecorder()

			s.handleCreatePolicy(rec, req)

			if rec.Code != http.StatusBadRequest {
				t.Errorf("column name %q should be rejected but got %d", name, rec.Code)
			}
		})
	}
}

func TestHandleCreatePolicy_DefaultsEmptyPatterns(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:       "test",
		PolicyType: "access",
		Effect:     "allow",
		Priority:   10,
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	code := callHandler(s.handleCreatePolicy, rec, req)
	if code == http.StatusBadRequest {
		t.Errorf("expected validation to pass, got 400")
	}
}

// ===========================================================================
// handleUpdatePolicy — Validation
// ===========================================================================

func TestHandleUpdatePolicy_InvalidJSON(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", bytes.NewBufferString("{bad"))
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleUpdatePolicy_InvalidEffect(t *testing.T) {
	s := testServer()
	badEffect := "block"
	body := jsonBody(models.PolicyUpdate{Effect: &badEffect})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "effect must be 'allow' or 'deny'" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleUpdatePolicy_InvalidPriorityTooHigh(t *testing.T) {
	s := testServer()
	high := 1000001
	body := jsonBody(models.PolicyUpdate{Priority: &high})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleUpdatePolicy_InvalidPriorityTooLow(t *testing.T) {
	s := testServer()
	low := -1
	body := jsonBody(models.PolicyUpdate{Priority: &low})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleUpdatePolicy_MaskingTooManyColumns(t *testing.T) {
	s := testServer()
	cols := make([]string, 101)
	for i := range cols {
		cols[i] = "col"
	}
	body := jsonBody(models.PolicyUpdate{MaskingColumns: cols})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleUpdatePolicy_MaskingInvalidColumnName(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyUpdate{MaskingColumns: []string{"col;drop"}})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleUpdatePolicy_MaskingEmptyColumnName(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyUpdate{MaskingColumns: []string{""}})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
}

func TestHandleUpdatePolicy_MaskingInvalidFunction(t *testing.T) {
	s := testServer()
	fn := "encrypt"
	body := jsonBody(models.PolicyUpdate{MaskingFunction: &fn})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	s.handleUpdatePolicy(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "masking_function must be one of: redact, hash, nullify, partial" {
		t.Errorf("unexpected error: %s", resp["error"])
	}
}

func TestHandleUpdatePolicy_MaskingValidFunctions(t *testing.T) {
	for _, fn := range []string{"redact", "hash", "nullify", "partial"} {
		t.Run(fn, func(t *testing.T) {
			s := testServer()
			f := fn
			body := jsonBody(models.PolicyUpdate{MaskingFunction: &f})
			req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
			req = chiCtx(req, "id", "p-1")
			rec := httptest.NewRecorder()

			code := callHandler(s.handleUpdatePolicy, rec, req)
			if code == http.StatusBadRequest {
				t.Errorf("function %q should pass validation but got 400", fn)
			}
		})
	}
}

func TestHandleUpdatePolicy_ValidEffectValues(t *testing.T) {
	for _, effect := range []string{"allow", "deny"} {
		t.Run(effect, func(t *testing.T) {
			s := testServer()
			e := effect
			body := jsonBody(models.PolicyUpdate{Effect: &e})
			req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
			req = chiCtx(req, "id", "p-1")
			rec := httptest.NewRecorder()

			code := callHandler(s.handleUpdatePolicy, rec, req)
			if code == http.StatusBadRequest {
				t.Errorf("effect %q should pass validation but got 400", effect)
			}
		})
	}
}

func TestHandleUpdatePolicy_NoFieldsIsValid(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyUpdate{})
	req := httptest.NewRequest(http.MethodPut, "/policies/p-1", body)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	code := callHandler(s.handleUpdatePolicy, rec, req)
	if code == http.StatusBadRequest {
		t.Error("empty update should pass validation")
	}
}

// ===========================================================================
// handleQueryAudit — Parameter Parsing
// ===========================================================================

func TestHandleQueryAudit_DefaultParams(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodGet, "/audit", nil)
	rec := httptest.NewRecorder()

	code := callHandler(s.handleQueryAudit, rec, req)
	if code == http.StatusBadRequest {
		t.Error("expected no validation error for default params")
	}
}

func TestHandleQueryAudit_CustomParams(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodGet, "/audit?user_id=u1&table=c.n.t&limit=50&offset=10", nil)
	rec := httptest.NewRecorder()

	code := callHandler(s.handleQueryAudit, rec, req)
	if code == http.StatusBadRequest {
		t.Error("expected no validation error for valid params")
	}
}

// ===========================================================================
// handleInvalidateCache
// ===========================================================================

func TestHandleInvalidateCache(t *testing.T) {
	s := testServer()

	// Pre-populate caches to verify they get cleared.
	s.cache.Set("test-key", models.EvalResult{Table: "t", Allowed: true})
	s.maskingCache.Set("test-key", []models.MaskingDirective{{Column: "email"}})

	req := httptest.NewRequest(http.MethodPost, "/cache/invalidate", nil)
	rec := httptest.NewRecorder()

	s.handleInvalidateCache(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d", rec.Code)
	}

	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["status"] != "cache invalidated" {
		t.Errorf("unexpected status: %s", resp["status"])
	}

	// Verify caches are actually cleared.
	if _, ok := s.cache.Get("test-key"); ok {
		t.Error("access cache should be empty after invalidation")
	}
	if _, ok := s.maskingCache.Get("test-key"); ok {
		t.Error("masking cache should be empty after invalidation")
	}
}

// ===========================================================================
// writeJSON / writeError
// ===========================================================================

func TestWriteJSON(t *testing.T) {
	rec := httptest.NewRecorder()
	writeJSON(rec, http.StatusOK, map[string]string{"key": "value"})

	if rec.Code != http.StatusOK {
		t.Errorf("expected 200, got %d", rec.Code)
	}
	if ct := rec.Header().Get("Content-Type"); ct != "application/json" {
		t.Errorf("expected Content-Type 'application/json', got %q", ct)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["key"] != "value" {
		t.Errorf("expected key='value', got %q", resp["key"])
	}
}

func TestWriteError(t *testing.T) {
	rec := httptest.NewRecorder()
	writeError(rec, http.StatusNotFound, "not found")

	if rec.Code != http.StatusNotFound {
		t.Errorf("expected 404, got %d", rec.Code)
	}
	var resp map[string]string
	decodeJSON(t, rec, &resp)
	if resp["error"] != "not found" {
		t.Errorf("expected error 'not found', got %q", resp["error"])
	}
}

// ===========================================================================
// validColumnName regex
// ===========================================================================

func TestValidColumnNameRegex(t *testing.T) {
	valid := []string{
		"email", "first_name", "_private", "col123", "a",
		"catalog.schema.col", "A_B_C",
	}
	for _, name := range valid {
		if !validColumnName.MatchString(name) {
			t.Errorf("expected %q to be valid", name)
		}
	}

	invalid := []string{
		"", "123abc", "col name", "col;drop", "col@special",
		"-dashed", " leading", "trailing ",
	}
	for _, name := range invalid {
		if validColumnName.MatchString(name) {
			t.Errorf("expected %q to be invalid", name)
		}
	}
}

// ===========================================================================
// handleListPolicies — requires store (nil → 500)
// ===========================================================================

func TestHandleListPolicies_NilStorePanics(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodGet, "/policies", nil)
	rec := httptest.NewRecorder()

	code := callHandler(s.handleListPolicies, rec, req)
	if code == http.StatusOK {
		t.Error("expected non-200 with nil store")
	}
}

// ===========================================================================
// handleGetPolicy — chi param extraction
// ===========================================================================

func TestHandleGetPolicy_NilStorePanics(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodGet, "/policies/p-1", nil)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	code := callHandler(s.handleGetPolicy, rec, req)
	if code == http.StatusOK {
		t.Error("expected non-200 with nil store")
	}
}

// ===========================================================================
// handleDeletePolicy — chi param extraction
// ===========================================================================

func TestHandleDeletePolicy_NilStorePanics(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodDelete, "/policies/p-1", nil)
	req = chiCtx(req, "id", "p-1")
	rec := httptest.NewRecorder()

	code := callHandler(s.handleDeletePolicy, rec, req)
	if code == http.StatusOK {
		t.Error("expected non-200 with nil store")
	}
}

// ===========================================================================
// handleEvaluate — Super admin preserves request order
// ===========================================================================

func TestHandleEvaluate_SuperAdminPreservesOrder(t *testing.T) {
	s := testServer()
	tables := []models.TableRef{
		{Catalog: "z", Namespace: "z", Table: "z"},
		{Catalog: "a", Namespace: "a", Table: "a"},
		{Catalog: "m", Namespace: "m", Table: "m"},
	}
	body := jsonBody(models.EvalRequest{
		UserID:       "admin",
		IsSuperAdmin: true,
		Tables:       tables,
	})
	req := httptest.NewRequest(http.MethodPost, "/evaluate", body)
	rec := httptest.NewRecorder()

	s.handleEvaluate(rec, req)

	var resp models.EvalResponse
	decodeJSON(t, rec, &resp)

	expected := []string{"z.z.z", "a.a.a", "m.m.m"}
	for i, r := range resp.Results {
		if r.Table != expected[i] {
			t.Errorf("result[%d]: expected table %q, got %q", i, expected[i], r.Table)
		}
	}
}

// ===========================================================================
// handleEvaluate — Empty body
// ===========================================================================

func TestHandleEvaluate_EmptyBody(t *testing.T) {
	s := testServer()
	req := httptest.NewRequest(http.MethodPost, "/evaluate", bytes.NewBufferString(""))
	rec := httptest.NewRecorder()

	s.handleEvaluate(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Errorf("expected 400 for empty body, got %d", rec.Code)
	}
}

// ===========================================================================
// Masking policy forces effect to allow
// ===========================================================================

func TestHandleCreatePolicy_MaskingForcesEffectToAllow(t *testing.T) {
	s := testServer()
	body := jsonBody(models.PolicyCreate{
		Name:            "mask deny",
		PolicyType:      "masking",
		Effect:          "deny", // Should be overridden to "allow"
		Priority:        10,
		MaskingColumns:  []string{"email"},
		MaskingFunction: "redact",
	})
	req := httptest.NewRequest(http.MethodPost, "/policies", body)
	rec := httptest.NewRecorder()

	code := callHandler(s.handleCreatePolicy, rec, req)
	if code == http.StatusBadRequest {
		t.Error("masking policy with deny effect should pass validation (force to allow)")
	}
}

// ===========================================================================
// Priority boundary values
// ===========================================================================

func TestHandleCreatePolicy_PriorityBoundaryValues(t *testing.T) {
	tests := []struct {
		name     string
		priority int
		wantOK   bool
	}{
		{"zero", 0, true},
		{"one", 1, true},
		{"max", 1000000, true},
		{"max+1", 1000001, false},
		{"negative", -1, false},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			s := testServer()
			body := jsonBody(models.PolicyCreate{
				Name:       "test",
				PolicyType: "access",
				Effect:     "allow",
				Priority:   tt.priority,
			})
			req := httptest.NewRequest(http.MethodPost, "/policies", body)
			rec := httptest.NewRecorder()

			code := callHandler(s.handleCreatePolicy, rec, req)
			if tt.wantOK && code == http.StatusBadRequest {
				t.Errorf("priority %d should be valid", tt.priority)
			}
			if !tt.wantOK && code != http.StatusBadRequest {
				t.Errorf("priority %d should be invalid, got %d", tt.priority, code)
			}
		})
	}
}
