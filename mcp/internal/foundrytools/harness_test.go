package foundrytools

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/guard"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const testKey = "pk_live_foundry_tools_harness"

// upstreamCall is one request the fake compute service saw.
type upstreamCall struct {
	Method, Path, Query, APIKey, Authorization, Body string
}

// fakeCompute is the Foundry compute service as the tools see it. Every
// path answers from a per-path handler (later tools add their own with
// handle or reply); an unknown path is 404 {"detail":"Not Found"}, which
// is what FastAPI answers.
type fakeCompute struct {
	mu       sync.Mutex
	calls    []upstreamCall
	handlers map[string]http.HandlerFunc
	server   *httptest.Server
}

func newFakeCompute(t *testing.T) *fakeCompute {
	t.Helper()
	f := &fakeCompute{handlers: map[string]http.HandlerFunc{}}
	f.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(body))
		f.mu.Lock()
		f.calls = append(f.calls, upstreamCall{Method: r.Method, Path: r.URL.EscapedPath(), Query: r.URL.RawQuery,
			APIKey: r.Header.Get("X-API-Key"), Authorization: r.Header.Get("Authorization"), Body: string(body)})
		h, ok := f.handlers[r.URL.EscapedPath()]
		f.mu.Unlock()
		if !ok {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusNotFound)
			_, _ = io.WriteString(w, `{"detail":"Not Found"}`)
			return
		}
		h(w, r)
	}))
	t.Cleanup(f.server.Close)
	return f
}

// handle installs h for one escaped path.
func (f *fakeCompute) handle(path string, h http.HandlerFunc) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.handlers[path] = h
}

// reply makes path answer status with a JSON body.
func (f *fakeCompute) reply(path string, status int, body string) {
	f.handle(path, func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = io.WriteString(w, body)
	})
}

// replyJSON makes path answer 200 with v encoded.
func (f *fakeCompute) replyJSON(t *testing.T, path string, v any) {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	f.reply(path, http.StatusOK, string(raw))
}

func (f *fakeCompute) requests() []upstreamCall {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]upstreamCall(nil), f.calls...)
}

// session connects an SDK client carrying testKey as a bearer credential to
// a Foundry server whose tools proxy to f, over the same streamable HTTP
// transport and guard production uses.
func session(t *testing.T, f *fakeCompute) *mcp.ClientSession {
	t.Helper()
	return sessionWith(t, f, Deps{LogTailLines: 500, LogMaxBytes: 1 << 18})
}

// sessionWith is session with the given Deps (its Proxy is replaced by one
// pointing at f).
func sessionWith(t *testing.T, f *fakeCompute, d Deps) *mcp.ClientSession {
	t.Helper()
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	client := proxy.New(proxy.Options{BaseURL: f.server.URL, Timeout: 5 * time.Second,
		MaxResponseBytes: 1 << 20, Logger: logger, UserAgent: "t"})
	server := mcp.NewServer(&mcp.Implementation{Name: "foundry", Version: "test"}, nil)
	guard.Install(server, logger)
	// The fake plays both upstreams: compute's routes and Model Serving's
	// (/workspaces/...) do not overlap.
	d.Proxy, d.Serving = client, client
	if d.ServingPublicURL == "" {
		d.ServingPublicURL = "https://serve.example"
	}
	Register(server, d)
	ts := httptest.NewServer(mcp.NewStreamableHTTPHandler(func(*http.Request) *mcp.Server { return server },
		&mcp.StreamableHTTPOptions{Stateless: true}))
	t.Cleanup(ts.Close)
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(),
		&mcp.StreamableClientTransport{Endpoint: ts.URL, HTTPClient: &http.Client{Transport: bearer{}}}, nil)
	if err != nil {
		t.Fatalf("connect: %v", err)
	}
	t.Cleanup(func() { cs.Close() })
	return cs
}

type bearer struct{}

func (bearer) RoundTrip(r *http.Request) (*http.Response, error) {
	r = r.Clone(r.Context())
	r.Header.Set("Authorization", "Bearer "+testKey)
	r.Header.Set(introspect.PrincipalHeader, "test-principal")
	return http.DefaultTransport.RoundTrip(r)
}

func call(t *testing.T, cs *mcp.ClientSession, name string, args map[string]any) (*mcp.CallToolResult, error) {
	t.Helper()
	return cs.CallTool(context.Background(), &mcp.CallToolParams{Name: name, Arguments: args})
}

// structuredOf decodes the result's structuredContent into out.
func structuredOf(t *testing.T, res *mcp.CallToolResult, out any) {
	t.Helper()
	raw, err := json.Marshal(res.StructuredContent)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, out); err != nil {
		t.Fatalf("decode %s: %v", raw, err)
	}
}

// resultText is every text block of res joined.
func resultText(res *mcp.CallToolResult) string {
	out := ""
	for _, c := range res.Content {
		if tc, ok := c.(*mcp.TextContent); ok {
			out += tc.Text + "\n"
		}
	}
	return out
}

// listTools lists the tools Register adds with mutations enabled, through
// an in-memory client.
func listTools(t *testing.T) []*mcp.Tool {
	t.Helper()
	return listToolsWith(t, Deps{EnableMutations: true, LogTailLines: 500, LogMaxBytes: 1 << 18})
}

// listToolsWith is listTools for the given Deps.
func listToolsWith(t *testing.T, d Deps) []*mcp.Tool {
	t.Helper()
	server := mcp.NewServer(&mcp.Implementation{Name: "foundry", Version: "test"},
		&mcp.ServerOptions{Capabilities: &mcp.ServerCapabilities{Tools: &mcp.ToolCapabilities{}}})
	Register(server, d)
	st, ct := mcp.NewInMemoryTransports()
	if _, err := server.Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(), ct, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer cs.Close()
	res, err := cs.ListTools(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	return res.Tools
}

func newBareServer() *mcp.Server {
	return mcp.NewServer(&mcp.Implementation{Name: "foundry", Version: "test"}, nil)
}
