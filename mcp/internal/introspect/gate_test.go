package introspect

import (
	"bytes"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

type recorder struct {
	called    int
	principal Principal
	ok        bool
}

func (r *recorder) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		r.called++
		r.principal, r.ok = FromContext(req.Context())
		w.WriteHeader(http.StatusOK)
	})
}

func newGateStack(t *testing.T, f *fakeIntrospect) (http.Handler, *recorder, *bytes.Buffer) {
	t.Helper()
	var logs bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&logs, &slog.HandlerOptions{Level: slog.LevelDebug}))
	rec := &recorder{}
	gate := NewGate(f.client(200*time.Millisecond), NewCache(60*time.Second, 100, time.Now), logger)
	// In production auth.RequireSingleCredential runs first and fills the context.
	return auth.RequireSingleCredential(logger, gate.Wrap(rec.handler())), rec, &logs
}

func serve(h http.Handler, headers map[string]string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodPost, "/mcp", strings.NewReader(`{"jsonrpc":"2.0"}`))
	req.RemoteAddr = "10.42.0.5:41234"
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func assertUnauthorized(t *testing.T, rec *httptest.ResponseRecorder) {
	t.Helper()
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("status = %d, want 401", rec.Code)
	}
	if got := rec.Header().Get("WWW-Authenticate"); got != `Bearer realm="catalyst"` {
		t.Fatalf("WWW-Authenticate = %q", got)
	}
	if strings.Contains(rec.Header().Get("WWW-Authenticate"), "resource_metadata") {
		t.Fatalf("resource_metadata must not be advertised (spec M22)")
	}
}

// ac-1: anonymous -> 401 before anything else; valid key -> through.
func TestAnonymousIs401AndValidKeyPasses(t *testing.T) {
	f := newFake(t)
	h, rec, _ := newGateStack(t, f)
	assertUnauthorized(t, serve(h, nil))
	if f.calls.Load() != 0 || rec.called != 0 {
		t.Fatalf("anonymous request reached introspect (%d) or the handler (%d)", f.calls.Load(), rec.called)
	}
	if got := serve(h, map[string]string{"Authorization": "Bearer " + testKey}); got.Code != http.StatusOK {
		t.Fatalf("valid key = %d", got.Code)
	}
	want := Principal{Sub: "user-1", PrincipalType: "user", TokenType: "personal_key"}
	if rec.called != 1 || !rec.ok || rec.principal != want {
		t.Fatalf("handler saw %+v ok=%v (called %d)", rec.principal, rec.ok, rec.called)
	}
}

// ac-3: active results are cached; inactive ones are not (contract §5).
func TestActiveIsCachedInactiveIsNot(t *testing.T) {
	f := newFake(t)
	h, _, _ := newGateStack(t, f)
	for range 3 {
		serve(h, map[string]string{"X-API-Key": testKey})
	}
	if n := f.calls.Load(); n != 1 {
		t.Fatalf("introspect called %d times for one active key, want 1", n)
	}

	f2 := newFake(t)
	f2.body = `{"active":false}`
	h2, rec2, _ := newGateStack(t, f2)
	for range 2 {
		assertUnauthorized(t, serve(h2, map[string]string{"X-API-Key": "pk_live_revoked"}))
	}
	if n := f2.calls.Load(); n != 2 {
		t.Fatalf("inactive result was cached: %d introspect calls, want 2", n)
	}
	if rec2.called != 0 {
		t.Fatalf("inactive credential reached the handler")
	}
}

// ac-2: introspect failure -> 503, nothing behind the gate runs.
func TestIntrospectFailureIs503(t *testing.T) {
	for name, setup := range map[string]func(*fakeIntrospect){
		"500":         func(f *fakeIntrospect) { f.status = 500 },
		"unknown ver": func(f *fakeIntrospect) { f.body = `{"active":true,"ver":"9","sub":"u"}` },
		"timeout":     func(f *fakeIntrospect) { f.delay = time.Second },
	} {
		t.Run(name, func(t *testing.T) {
			f := newFake(t)
			setup(f)
			h, rec, _ := newGateStack(t, f)
			got := serve(h, map[string]string{"X-API-Key": testKey})
			if got.Code != http.StatusServiceUnavailable || rec.called != 0 {
				t.Fatalf("status %d, handler called %d; want 503 and 0", got.Code, rec.called)
			}
		})
	}
}

// Owner decision 2026-10-18: introspect 429 -> 429 with its Retry-After.
func TestIntrospectRateLimitIs429(t *testing.T) {
	f := newFake(t)
	f.status, f.body, f.header = 429, `{"error":"rate_limited"}`, http.Header{"Retry-After": {"30"}}
	h, rec, _ := newGateStack(t, f)
	got := serve(h, map[string]string{"X-API-Key": testKey})
	if got.Code != http.StatusTooManyRequests || got.Header().Get("Retry-After") != "30" || rec.called != 0 {
		t.Fatalf("status %d Retry-After %q handler %d", got.Code, got.Header().Get("Retry-After"), rec.called)
	}
}

const testEdgeSecret = "edge-secret-value"

func newEdgeGate(t *testing.T, f *fakeIntrospect, secret string) http.Handler {
	t.Helper()
	logger := slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil))
	rec := &recorder{}
	gate := NewGate(f.client(200*time.Millisecond).WithEdgeSecret(secret), NewCache(60*time.Second, 100, time.Now), logger)
	return auth.RequireSingleCredential(logger, gate.Wrap(rec.handler()))
}

func TestForwardedForUsesRightmostHopOnlyWhenEdgeAttested(t *testing.T) {
	cases := []struct {
		name, secret string
		headers      map[string]string
		wantXFF      string
		wantEdge     string
	}{
		{"attested picks right-most, never the forgeable left-most", testEdgeSecret,
			map[string]string{"X-Forwarded-For": "198.51.100.1, 203.0.113.7", "X-Catalyst-Edge": testEdgeSecret},
			"203.0.113.7", testEdgeSecret},
		{"missing edge header ignores XFF", testEdgeSecret,
			map[string]string{"X-Forwarded-For": "203.0.113.7"}, "10.42.0.5", testEdgeSecret},
		{"wrong edge header ignores XFF", testEdgeSecret,
			map[string]string{"X-Forwarded-For": "203.0.113.7", "X-Catalyst-Edge": "nope"}, "10.42.0.5", testEdgeSecret},
		{"no configured secret ignores XFF and sends no edge header", "",
			map[string]string{"X-Forwarded-For": "203.0.113.7", "X-Catalyst-Edge": testEdgeSecret}, "10.42.0.5", ""},
		{"garbled chain falls back to the peer", testEdgeSecret,
			map[string]string{"X-Forwarded-For": "1.2.3.4, junk", "X-Catalyst-Edge": testEdgeSecret}, "10.42.0.5", testEdgeSecret},
		{"attested without XFF uses the peer", testEdgeSecret,
			map[string]string{"X-Catalyst-Edge": testEdgeSecret}, "10.42.0.5", testEdgeSecret},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			f := newFake(t)
			h := newEdgeGate(t, f, c.secret)
			headers := map[string]string{"X-API-Key": testKey}
			for k, v := range c.headers {
				headers[k] = v
			}
			serve(h, headers)
			seen := f.seen.Load().(http.Header)
			if got := seen.Get("X-Forwarded-For"); got != c.wantXFF {
				t.Fatalf("X-Forwarded-For = %q, want %q", got, c.wantXFF)
			}
			if got := seen.Get("X-Catalyst-Edge"); got != c.wantEdge {
				t.Fatalf("X-Catalyst-Edge = %q, want %q", got, c.wantEdge)
			}
		})
	}
}

// ac-4: only sub reaches the logs; never the credential or other principal fields.
func TestLogsCarryOnlySub(t *testing.T) {
	f := newFake(t)
	h, _, logs := newGateStack(t, f)
	serve(h, map[string]string{"Authorization": "Bearer " + testKey})
	f.body = `{"active":false}`
	serve(h, map[string]string{"X-API-Key": "pk_live_inactive_secret"})
	out := logs.String()
	for _, banned := range []string{testKey, "pk_live_inactive_secret", "a@b.c", "principal_type", "token_type", "personal_key"} {
		if strings.Contains(out, banned) {
			t.Fatalf("log contains %q: %s", banned, out)
		}
	}
	if !strings.Contains(out, "user-1") {
		t.Fatalf("sub not logged: %s", out)
	}
}

// Security review (CAT-224 M2): concurrent introspections are capped; beyond
// the cap requests fail closed with 503 instead of piling onto the API.
func TestInflightIntrospectionsAreCapped(t *testing.T) {
	f := newFake(t)
	f.delay = 300 * time.Millisecond
	gate := NewGate(f.client(time.Second), NewCache(60*time.Second, 100, time.Now), slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil))).
		WithMaxInflight(1)
	h := auth.RequireSingleCredential(slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)), gate.Wrap(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {})))
	done := make(chan int, 1)
	go func() { done <- serve(h, map[string]string{"X-API-Key": "pk_live_first"}).Code }()
	time.Sleep(50 * time.Millisecond) // the first introspection is now in flight
	if got := serve(h, map[string]string{"X-API-Key": "pk_live_second"}).Code; got != http.StatusServiceUnavailable {
		t.Fatalf("second concurrent introspection = %d, want 503", got)
	}
	if got := <-done; got != http.StatusOK {
		t.Fatalf("first introspection = %d, want 200", got)
	}
}

// CAT-225: the gate hands the principal to tool handlers in an internal
// header, and never lets a client supply that header itself.
func TestPrincipalHeaderIsStampedAndCannotBeForged(t *testing.T) {
	f := newFake(t)
	var seen []string
	gate := NewGate(f.client(time.Second), NewCache(60*time.Second, 10, time.Now), slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)))
	h := auth.RequireSingleCredential(slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)), gate.Wrap(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen = r.Header.Values(PrincipalHeader)
	})))
	serve(h, map[string]string{"X-API-Key": testKey, PrincipalHeader: "admin-forged"})
	if len(seen) != 1 || seen[0] != "user-1" {
		t.Fatalf("principal header = %v, want exactly [user-1]", seen)
	}
}
