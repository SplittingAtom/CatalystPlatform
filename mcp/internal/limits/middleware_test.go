package limits

import (
	"bytes"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
)

func TestRateLimitMiddleware(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	rl := NewRateLimiter(10, 2, 100, c.Now)
	h := RateLimit(rl, slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)))(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {}))
	do := func(sub string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, "/mcp", nil)
		req = req.WithContext(introspect.WithPrincipal(req.Context(), introspect.Principal{Sub: sub}))
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}
	do("alice")
	do("alice")
	rec := do("alice")
	if rec.Code != http.StatusTooManyRequests || rec.Header().Get("Retry-After") != "1" {
		t.Fatalf("3rd request = %d Retry-After %q, want 429 / 1", rec.Code, rec.Header().Get("Retry-After"))
	}
	if got := do("bob").Code; got != http.StatusOK {
		t.Fatalf("other principal = %d", got)
	}
}

func TestRateLimitWithoutPrincipalFailsClosed(t *testing.T) {
	rl := NewRateLimiter(10, 2, 100, time.Now)
	h := RateLimit(rl, slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)))(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {}))
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/mcp", nil))
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("no principal = %d, want 401", rec.Code)
	}
}
