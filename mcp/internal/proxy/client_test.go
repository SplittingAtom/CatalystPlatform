package proxy

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

const secretKey = "pk_live_never_log_this_value"

func testCredential(t *testing.T) auth.Credential {
	t.Helper()
	cred, ok, err := auth.FromHeader(http.Header{"Authorization": {"Bearer " + secretKey}})
	if err != nil || !ok {
		t.Fatalf("credential: %v", err)
	}
	return cred
}

func newClient(t *testing.T, base string, timeout time.Duration, maxBytes int64) (*Client, *bytes.Buffer) {
	t.Helper()
	var logs bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&logs, &slog.HandlerOptions{Level: slog.LevelDebug}))
	return New(Options{BaseURL: base, Timeout: timeout, MaxResponseBytes: maxBytes, Logger: logger, UserAgent: "catalyst-mcp/test"}), &logs
}

func TestDoForwardsOneNormalizedCredentialAndBody(t *testing.T) {
	var got *http.Request
	var gotBody []byte
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = r.Clone(context.Background())
		gotBody, _ = io.ReadAll(r.Body)
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"ok":true}`)
	}))
	defer api.Close()

	c, logs := newClient(t, api.URL, time.Second, 1<<20)
	resp, err := c.Do(context.Background(), testCredential(t), Request{
		Method: http.MethodPost,
		Path:   mustPath(t, "query", "sql"),
		Query:  url.Values{"limit": {"5"}},
		JSON:   map[string]any{"sql": "SELECT 1", "read_only": true},
	})
	if err != nil {
		t.Fatalf("Do: %v", err)
	}
	if resp.Status != http.StatusOK || string(resp.Body) != `{"ok":true}` {
		t.Fatalf("resp = %d %s", resp.Status, resp.Body)
	}
	if got.Method != http.MethodPost || got.URL.Path != "/query/sql" || got.URL.Query().Get("limit") != "5" {
		t.Fatalf("upstream got %s %s", got.Method, got.URL)
	}
	if got.Header.Get("X-API-Key") != secretKey || got.Header.Get("Authorization") != "" {
		t.Fatalf("forwarded headers: x-api-key=%q authorization=%q", got.Header.Get("X-API-Key"), got.Header.Get("Authorization"))
	}
	if got.Header.Get("Content-Type") != "application/json" {
		t.Fatalf("content-type = %q", got.Header.Get("Content-Type"))
	}
	var body map[string]any
	if err := json.Unmarshal(gotBody, &body); err != nil || body["sql"] != "SELECT 1" {
		t.Fatalf("body = %s (%v)", gotBody, err)
	}
	if strings.Contains(logs.String(), secretKey) {
		t.Fatalf("log contains the credential: %s", logs.String())
	}
}

func TestDoWithoutCredentialSendsNone(t *testing.T) {
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-API-Key") != "" || r.Header.Get("Authorization") != "" {
			t.Errorf("credential headers sent: %v", r.Header)
		}
		w.WriteHeader(http.StatusUnauthorized)
		_, _ = io.WriteString(w, `{"detail":"Not authenticated"}`)
	}))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1<<20)
	resp, err := c.Do(context.Background(), auth.Credential{}, Request{Method: http.MethodGet, Path: "/event-hub/streams"})
	if err != nil || resp.Status != http.StatusUnauthorized {
		t.Fatalf("Do = %+v, %v", resp, err)
	}
}

func TestDoMapsTimeout(t *testing.T) {
	release := make(chan struct{})
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-release:
		case <-r.Context().Done():
		}
	}))
	defer api.Close()
	defer close(release)

	c, _ := newClient(t, api.URL, 50*time.Millisecond, 1<<20)
	_, err := c.Do(context.Background(), testCredential(t), Request{Method: http.MethodGet, Path: "/slow"})
	assertProxyError(t, err, CodeUpstreamTimeout, "upstream_timeout")
}

func TestDoMapsUnavailable(t *testing.T) {
	api := httptest.NewServer(http.NotFoundHandler())
	base := api.URL
	api.Close()
	c, _ := newClient(t, base, time.Second, 1<<20)
	_, err := c.Do(context.Background(), testCredential(t), Request{Method: http.MethodGet, Path: "/x"})
	assertProxyError(t, err, CodeUpstreamUnavailable, "upstream_unavailable")
}

func TestDoMapsOversizedBody(t *testing.T) {
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write(bytes.Repeat([]byte("a"), 2048))
	}))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1024)
	_, err := c.Do(context.Background(), testCredential(t), Request{Method: http.MethodGet, Path: "/big"})
	assertProxyError(t, err, CodeResponseTooLarge, "response_too_large")
}

func TestDoAcceptsBodyExactlyAtLimit(t *testing.T) {
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write(bytes.Repeat([]byte("a"), 1024))
	}))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1024)
	if _, err := c.Do(context.Background(), testCredential(t), Request{Method: http.MethodGet, Path: "/edge"}); err != nil {
		t.Fatalf("body at limit rejected: %v", err)
	}
}

func TestDoNeverFollowsRedirects(t *testing.T) {
	var followed bool
	other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { followed = true }))
	defer other.Close()
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, other.URL+"/steal", http.StatusTemporaryRedirect)
	}))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1<<20)
	_, err := c.Do(context.Background(), testCredential(t), Request{Method: http.MethodGet, Path: "/r"})
	assertProxyError(t, err, CodeUpstreamUnavailable, "upstream_unavailable")
	if followed {
		t.Fatalf("redirect was followed with the credential")
	}
}

func TestDoRejectsBadPath(t *testing.T) {
	c, _ := newClient(t, "http://127.0.0.1:1", time.Second, 1<<20)
	for _, p := range []string{"", "relative", "//evil.example/x", "/a/../b", "/t?x=1", "/t#f", "/a/%2e%2e/b",
		"/a/%2F", "/a/b%zz", "/a//b", "/a\\b", "/a b"} {
		if _, err := c.Do(context.Background(), auth.Credential{}, Request{Method: http.MethodGet, Path: p}); err == nil {
			t.Errorf("path %q accepted", p)
		}
	}
}

func mustPath(t *testing.T, segments ...string) string {
	t.Helper()
	p, err := Path(segments...)
	if err != nil {
		t.Fatalf("Path(%q): %v", segments, err)
	}
	return p
}

func TestPathEscapesSegments(t *testing.T) {
	if got, want := mustPath(t, "tables", "baseball.mlb", "a b", "ü"), "/tables/baseball.mlb/a%20b/%C3%BC"; got != want {
		t.Fatalf("Path = %q, want %q", got, want)
	}
	if !validPath(mustPath(t, "tables", "a b", "ü", "x:y")) {
		t.Fatalf("Path output rejected by validPath")
	}
}

func TestPathRejectsSegmentsThatChangeTheRoute(t *testing.T) {
	for _, seg := range []string{"", ".", "..", "x/y", "a/../b", `a\b`, "50%", "a\x00b", "a?b", "a#b"} {
		if p, err := Path("tables", seg); err == nil {
			t.Errorf("Path(%q) = %q, want error", seg, p)
		}
	}
}

func TestDoMapsDialFailureToUnavailableNotTimeout(t *testing.T) {
	// 192.0.2.0/24 (TEST-NET-1) is unroutable: the dial itself times out.
	c := New(Options{BaseURL: "http://192.0.2.1:9", Timeout: 200 * time.Millisecond, MaxResponseBytes: 1 << 20,
		Logger: slog.New(slog.NewTextHandler(io.Discard, nil)), UserAgent: "t", DialTimeout: 50 * time.Millisecond})
	_, err := c.Do(context.Background(), auth.Credential{}, Request{Method: http.MethodGet, Path: "/x"})
	assertProxyError(t, err, CodeUpstreamUnavailable, "upstream_unavailable")
}

func TestDoTreatsAny3xxAsUnavailable(t *testing.T) {
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(http.StatusNotModified) }))
	defer api.Close()
	c, _ := newClient(t, api.URL, time.Second, 1<<20)
	_, err := c.Do(context.Background(), auth.Credential{}, Request{Method: http.MethodGet, Path: "/x"})
	assertProxyError(t, err, CodeUpstreamUnavailable, "upstream_unavailable")
}

func assertProxyError(t *testing.T, err error, code int64, name string) {
	t.Helper()
	var pe *Error
	if !errors.As(err, &pe) {
		t.Fatalf("err = %v (%T), want *proxy.Error", err, err)
	}
	if pe.Code != code || pe.Name != name {
		t.Fatalf("proxy error = %d %s, want %d %s", pe.Code, pe.Name, code, name)
	}
	if strings.Contains(pe.Error(), secretKey) {
		t.Fatalf("error message leaks the credential")
	}
}

// countConns serves 200 OK and records every distinct client connection.
func countConns(t *testing.T) (*httptest.Server, func() int) {
	t.Helper()
	var mu sync.Mutex
	seen := map[string]bool{}
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.WriteString(w, `{}`)
	}))
	srv.Config.ConnState = func(c net.Conn, s http.ConnState) {
		if s == http.StateNew {
			mu.Lock()
			seen[c.RemoteAddr().String()] = true
			mu.Unlock()
		}
	}
	srv.Start()
	return srv, func() int { mu.Lock(); defer mu.Unlock(); return len(seen) }
}

// CAT-258: with keep-alives off every request gets its own connection, so a
// ClusterIP Service balances each request across rust-flight replicas.
func TestDisableKeepAlivesOpensConnectionPerRequest(t *testing.T) {
	for _, tc := range []struct {
		disable bool
		want    func(int) bool
	}{
		{disable: true, want: func(n int) bool { return n == 5 }},
		{disable: false, want: func(n int) bool { return n == 1 }},
	} {
		srv, conns := countConns(t)
		c := New(Options{BaseURL: srv.URL, Timeout: time.Second, MaxResponseBytes: 1 << 20,
			Logger: slog.New(slog.NewTextHandler(io.Discard, nil)), DisableKeepAlives: tc.disable})
		for i := 0; i < 5; i++ {
			if _, err := c.Do(context.Background(), auth.Credential{}, Request{Method: http.MethodGet, Path: "/health"}); err != nil {
				t.Fatalf("Do: %v", err)
			}
		}
		if got := conns(); !tc.want(got) {
			t.Errorf("DisableKeepAlives=%v: %d connections for 5 sequential requests", tc.disable, got)
		}
		srv.Close()
	}
}
