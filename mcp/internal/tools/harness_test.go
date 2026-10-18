package tools

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/guard"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// recorded is one upstream request as the stub API saw it.
type recorded struct {
	Method string
	Path   string // escaped
	Query  string // raw query, sorted by url.Values.Encode on our side
	Body   string
	APIKey string
}

// stubAPI records every request and answers with a configurable status.
type stubAPI struct {
	mu       sync.Mutex
	requests []recorded
	status   int
	body     string
	server   *httptest.Server
}

func newStubAPI(t *testing.T) *stubAPI {
	t.Helper()
	s := &stubAPI{status: http.StatusOK, body: `{"ok":true}`}
	s.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		s.mu.Lock()
		s.requests = append(s.requests, recorded{
			Method: r.Method, Path: r.URL.EscapedPath(), Query: r.URL.RawQuery,
			Body: string(body), APIKey: r.Header.Get("X-API-Key"),
		})
		status, respBody := s.status, s.body
		s.mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = io.WriteString(w, respBody)
	}))
	t.Cleanup(s.server.Close)
	return s
}

func (s *stubAPI) respond(status int, body string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.status, s.body = status, body
}

func (s *stubAPI) last(t *testing.T) recorded {
	t.Helper()
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.requests) == 0 {
		t.Fatalf("upstream was not called")
	}
	return s.requests[len(s.requests)-1]
}

func (s *stubAPI) count() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.requests)
}

const testKey = "pk_live_tools_harness"

// errRefused is what the fake classifier returns for SQL containing "DROP".
var errRefused = errors.New("only a single SELECT statement is allowed")

func fakeCheckSelect(sql string) error {
	if strings.Contains(strings.ToUpper(sql), "DROP") {
		return errRefused
	}
	return nil
}

// session connects an SDK client, carrying testKey as a bearer credential,
// to a server whose tools proxy to api.
func session(t *testing.T, api *stubAPI) *mcp.ClientSession {
	t.Helper()
	return sessionWith(t, api, fakeCheckSelect)
}

// sessionWith is session with an explicit read-only classifier.
func sessionWith(t *testing.T, api *stubAPI, checkSelect func(string) error) *mcp.ClientSession {
	t.Helper()
	client := proxy.New(proxy.Options{BaseURL: api.server.URL, Timeout: 5 * time.Second,
		MaxResponseBytes: 1 << 20, Logger: slog.New(slog.NewTextHandler(io.Discard, nil)), UserAgent: "t"})
	server := mcp.NewServer(&mcp.Implementation{Name: "catalyst", Version: "test"}, nil)
	guard.Install(server, slog.New(slog.NewTextHandler(io.Discard, nil)))
	Register(server, Deps{Proxy: client, CheckSelect: checkSelect})
	ts := httptest.NewServer(mcp.NewStreamableHTTPHandler(func(*http.Request) *mcp.Server { return server },
		&mcp.StreamableHTTPOptions{Stateless: true}))
	t.Cleanup(ts.Close)
	httpClient := &http.Client{Transport: bearer{key: testKey}}
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(),
		&mcp.StreamableClientTransport{Endpoint: ts.URL, HTTPClient: httpClient}, nil)
	if err != nil {
		t.Fatalf("connect: %v", err)
	}
	t.Cleanup(func() { cs.Close() })
	return cs
}

type bearer struct{ key string }

func (b bearer) RoundTrip(r *http.Request) (*http.Response, error) {
	r = r.Clone(r.Context())
	r.Header.Set("Authorization", "Bearer "+b.key)
	return http.DefaultTransport.RoundTrip(r)
}

func call(t *testing.T, cs *mcp.ClientSession, name string, args map[string]any) (*mcp.CallToolResult, error) {
	t.Helper()
	return cs.CallTool(context.Background(), &mcp.CallToolParams{Name: name, Arguments: args})
}

// structuredJSON is the result's structuredContent in canonical (sorted-key)
// form: the SDK client decodes it into a map, so wire key order is asserted
// on raw bytes in the proxy package instead.
func structuredJSON(t *testing.T, r *mcp.CallToolResult) string {
	t.Helper()
	raw, err := json.Marshal(r.StructuredContent)
	if err != nil {
		t.Fatal(err)
	}
	return canonical(t, raw)
}

// canon canonicalizes an expected JSON literal for comparison with structuredJSON.
func canon(t *testing.T, s string) string {
	t.Helper()
	return canonical(t, []byte(s))
}

// rawJSON passes an argument through the client without re-encoding it.
func rawJSON(s string) json.RawMessage { return json.RawMessage(s) }

func argsFrom(t *testing.T, m map[string]any) queryEventLogArgs {
	t.Helper()
	raw, _ := json.Marshal(m)
	in := queryEventLogArgs{Limit: eventLogDefaultLimit}
	if err := json.Unmarshal(raw, &in); err != nil {
		t.Fatal(err)
	}
	return in
}
