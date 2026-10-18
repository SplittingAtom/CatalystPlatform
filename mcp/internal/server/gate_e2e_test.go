package server

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/observe"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const (
	gateKey  = "pk_live_gate_e2e_secret"
	gateKey2 = "pk_live_gate_e2e_second"
)

// fakeAPI serves /auth/introspect and one tool route, counting both.
type fakeAPI struct {
	introspectStatus atomic.Int32
	introspectCalls  atomic.Int32
	toolCalls        atomic.Int32
	server           *httptest.Server
}

func newFakeAPI(t *testing.T) *fakeAPI {
	t.Helper()
	f := &fakeAPI{}
	f.introspectStatus.Store(http.StatusOK)
	f.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/auth/introspect":
			f.introspectCalls.Add(1)
			w.WriteHeader(int(f.introspectStatus.Load()))
			switch r.Header.Get("X-API-Key") {
			case gateKey:
				_, _ = io.WriteString(w, `{"active":true,"ver":"1","sub":"user-9","principal_type":"user","token_type":"personal_key"}`)
				return
			case gateKey2:
				_, _ = io.WriteString(w, `{"active":true,"ver":"1","sub":"user-10","principal_type":"user","token_type":"personal_key"}`)
				return
			}
			_, _ = io.WriteString(w, `{"active":false}`)
		default:
			f.toolCalls.Add(1)
			_, _ = io.WriteString(w, `{"streams":[]}`)
		}
	}))
	t.Cleanup(f.server.Close)
	return f
}

func gatedServer(t *testing.T, api *fakeAPI) *httptest.Server {
	t.Helper()
	return gatedServerWith(t, api, nil)
}

func gatedServerWith(t *testing.T, api *fakeAPI, rateLimit func(http.Handler) http.Handler) *httptest.Server {
	t.Helper()
	srv := NewMCPServer("test", discardLogger())
	client := proxy.New(proxy.Options{BaseURL: api.server.URL, Timeout: time.Second, MaxResponseBytes: 1 << 20, Logger: discardLogger(), UserAgent: "t"})
	srv.AddTool(&mcp.Tool{Name: "list_streams", InputSchema: map[string]any{"type": "object"}},
		func(ctx context.Context, req *mcp.CallToolRequest) (*mcp.CallToolResult, error) {
			return client.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/event-hub/streams", Route: "/event-hub/streams"})
		})
	gate := introspect.NewGate(introspect.NewClient(api.server.Client(), api.server.URL+"/auth/introspect", 200*time.Millisecond),
		introspect.NewCache(60*time.Second, 100, time.Now), discardLogger())
	return newTestServer(t, HandlerOptions{MCP: srv, Authenticate: gate.Wrap, RateLimit: rateLimit})
}

func toolsListHeaders(extra map[string]string) map[string]string {
	h := map[string]string{"Mcp-Protocol-Version": ProtocolStateless, "Mcp-Method": "tools/list"}
	for k, v := range extra {
		h[k] = v
	}
	return h
}

var toolsListBody = map[string]any{"jsonrpc": "2.0", "id": 1, "method": "tools/list",
	"params": map[string]any{"_meta": statelessMeta(ProtocolStateless)}}

// CAT-224 ac-1 through the whole HTTP stack.
func TestGatedEndpoint401ThenAuthenticated(t *testing.T) {
	api := newFakeAPI(t)
	ts := gatedServer(t, api)
	resp, _ := postRPC(t, ts.URL+"/mcp", toolsListHeaders(nil), toolsListBody)
	if resp.StatusCode != http.StatusUnauthorized || resp.Header.Get("WWW-Authenticate") != `Bearer realm="catalyst"` {
		t.Fatalf("anonymous tools/list = %d %q", resp.StatusCode, resp.Header.Get("WWW-Authenticate"))
	}
	resp, data := postRPC(t, ts.URL+"/mcp", toolsListHeaders(map[string]string{"Authorization": "Bearer " + gateKey}), toolsListBody)
	if resp.StatusCode != http.StatusOK || !strings.Contains(string(data), "list_streams") {
		t.Fatalf("authenticated tools/list = %d %s", resp.StatusCode, data)
	}
	if api.introspectCalls.Load() != 1 {
		t.Fatalf("introspect calls = %d, want 1 (anonymous never reaches it)", api.introspectCalls.Load())
	}
}

// CAT-224 ac-2: introspect down -> 503 and zero upstream tool calls.
func TestIntrospectDownMeansNoUpstreamCall(t *testing.T) {
	api := newFakeAPI(t)
	api.introspectStatus.Store(http.StatusInternalServerError)
	ts := gatedServer(t, api)
	call := map[string]any{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": map[string]any{
		"name": "list_streams", "arguments": map[string]any{}, "_meta": statelessMeta(ProtocolStateless)}}
	resp, _ := postRPC(t, ts.URL+"/mcp", map[string]string{"Mcp-Protocol-Version": ProtocolStateless, "Mcp-Method": "tools/call",
		"Mcp-Name": "list_streams", "X-API-Key": gateKey}, call)
	if resp.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("status = %d, want 503", resp.StatusCode)
	}
	if api.toolCalls.Load() != 0 {
		t.Fatalf("upstream tool route called %d times while introspect was down", api.toolCalls.Load())
	}
}

func TestHealthEndpointsAreExemptFromTheGate(t *testing.T) {
	api := newFakeAPI(t)
	ts := gatedServer(t, api)
	for _, path := range []string{"/healthz", "/readyz"} {
		resp, err := http.Get(ts.URL + path)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			t.Errorf("%s = %d without a credential", path, resp.StatusCode)
		}
	}
}

// CAT-225 ac-2 through the whole stack: the principal's burst is spent, the
// next request is 429 with Retry-After, another principal is unaffected.
func TestRateLimitPerPrincipal(t *testing.T) {
	api := newFakeAPI(t)
	rl := limits.NewRateLimiter(10, 3, 100, time.Now)
	ts := gatedServerWith(t, api, limits.RateLimit(rl, discardLogger()))
	hdr := func(key string) map[string]string { return toolsListHeaders(map[string]string{"X-API-Key": key}) }
	for i := range 3 {
		if resp, _ := postRPC(t, ts.URL+"/mcp", hdr(gateKey), toolsListBody); resp.StatusCode != http.StatusOK {
			t.Fatalf("request %d = %d inside the burst", i+1, resp.StatusCode)
		}
	}
	resp, _ := postRPC(t, ts.URL+"/mcp", hdr(gateKey), toolsListBody)
	if resp.StatusCode != http.StatusTooManyRequests || resp.Header.Get("Retry-After") == "" {
		t.Fatalf("over-burst request = %d Retry-After %q, want 429 with Retry-After", resp.StatusCode, resp.Header.Get("Retry-After"))
	}
	if resp, _ := postRPC(t, ts.URL+"/mcp", hdr(gateKey2), toolsListBody); resp.StatusCode != http.StatusOK {
		t.Fatalf("other principal = %d", resp.StatusCode)
	}
}

// CAT-226 ac-1: /metrics answers without a credential (it sits outside the
// gate; only /mcp is ever routed by the ingress) and rejections are counted.
func TestMetricsEndpointAndRejectionCounter(t *testing.T) {
	api := newFakeAPI(t)
	reg := prometheus.NewRegistry()
	m := observe.NewMetrics(reg)
	gate := introspect.NewGate(introspect.NewClient(api.server.Client(), api.server.URL+"/auth/introspect", time.Second),
		introspect.NewCache(time.Minute, 10, time.Now), discardLogger())
	ts := newTestServer(t, HandlerOptions{Authenticate: gate.Wrap, Metrics: promhttp.HandlerFor(reg, promhttp.HandlerOpts{}),
		CountRejections: observe.CountRejections(m)})

	resp, _ := postRPC(t, ts.URL+"/mcp", toolsListHeaders(nil), toolsListBody)
	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("anonymous = %d", resp.StatusCode)
	}
	resp, err := http.Get(ts.URL + "/metrics")
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK || !strings.Contains(string(body), `catalyst_mcp_http_rejections_total{code="401"} 1`) {
		t.Fatalf("/metrics = %d\n%s", resp.StatusCode, body)
	}
}
