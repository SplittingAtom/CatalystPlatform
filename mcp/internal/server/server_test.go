package server

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

func newTestServer(t *testing.T, opts HandlerOptions) *httptest.Server {
	t.Helper()
	if opts.MCP == nil {
		// The production middleware stack, telemetry included, so every wire
		// test exercises what main.go serves.
		opts.MCP = NewMCPServer("test", discardLogger(), productionTelemetry())
	}
	if opts.Authenticate == nil {
		opts.Authenticate = passthrough // wire tests; the real gate is tested in gate_test.go
	}
	ts := httptest.NewServer(NewHandler(opts))
	t.Cleanup(ts.Close)
	return ts
}

func discover(t *testing.T, url, version string) rpcResponse {
	t.Helper()
	resp, data := postRPC(t, url, map[string]string{
		"Mcp-Protocol-Version": version,
		"Mcp-Method":           "server/discover",
	}, map[string]any{
		"jsonrpc": "2.0", "id": 1, "method": "server/discover",
		"params": map[string]any{"_meta": statelessMeta(version)},
	})
	return decodeRPC(t, resp, data)
}

func TestDiscoverListsExactlyTheThreeVersions(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	out := discover(t, ts.URL+"/mcp", "2026-07-28")
	if out.Error != nil {
		t.Fatalf("server/discover error: %+v", out.Error)
	}
	var res struct {
		SupportedVersions []string                   `json:"supportedVersions"`
		Capabilities      map[string]json.RawMessage `json:"capabilities"`
	}
	if err := json.Unmarshal(out.Result, &res); err != nil {
		t.Fatalf("decode result: %v", err)
	}
	want := []string{"2026-07-28", "2025-11-25", "2025-06-18"}
	got := slices.Clone(res.SupportedVersions)
	slices.Sort(got)
	sortedWant := slices.Clone(want)
	slices.Sort(sortedWant)
	if !slices.Equal(got, sortedWant) {
		t.Fatalf("supportedVersions = %v, want exactly %v", res.SupportedVersions, want)
	}
	if _, ok := res.Capabilities["logging"]; ok {
		t.Errorf("capabilities advertise logging: %s", out.Result)
	}
	for _, key := range []string{"tools", "resources"} {
		var c struct {
			ListChanged bool `json:"listChanged"`
			Subscribe   bool `json:"subscribe"`
		}
		raw, ok := res.Capabilities[key]
		if !ok {
			t.Fatalf("capabilities missing %q: %s", key, out.Result)
		}
		if err := json.Unmarshal(raw, &c); err != nil {
			t.Fatalf("decode %s capability: %v", key, err)
		}
		if c.ListChanged || c.Subscribe {
			t.Errorf("%s capability is not static: %s", key, raw)
		}
	}
}

func TestStatelessClientNegotiates20260728(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for _, path := range []string{"/mcp", "/mcp/"} {
		t.Run(path, func(t *testing.T) {
			cs := connectClient(t, ts.URL+path, "")
			if got := cs.InitializeResult().ProtocolVersion; got != "2026-07-28" {
				t.Fatalf("negotiated %q, want 2026-07-28", got)
			}
			if _, err := cs.ListTools(context.Background(), nil); err != nil {
				t.Fatalf("tools/list: %v", err)
			}
		})
	}
}

func TestLegacyClientsCompleteHandshake(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for _, version := range []string{"2025-11-25", "2025-06-18"} {
		t.Run(version, func(t *testing.T) {
			cs := connectClient(t, ts.URL+"/mcp", version)
			if got := cs.InitializeResult().ProtocolVersion; got != version {
				t.Fatalf("negotiated %q, want %q", got, version)
			}
			if _, err := cs.ListTools(context.Background(), nil); err != nil {
				t.Fatalf("tools/list: %v", err)
			}
		})
	}
}

// A 2025-03-26 client is refused the only way the lifecycle spec allows on
// the handshake path: the server answers with a version it does serve, and
// the client, which cannot speak it, disconnects.
func TestOldClientIsNotOfferedItsVersion(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	resp, data := postRPC(t, ts.URL+"/mcp", nil, map[string]any{
		"jsonrpc": "2.0", "id": 1, "method": "initialize",
		"params": map[string]any{
			"protocolVersion": "2025-03-26",
			"capabilities":    map[string]any{},
			"clientInfo":      map[string]any{"name": "old", "version": "0"},
		},
	})
	out := decodeRPC(t, resp, data)
	if out.Error != nil {
		t.Fatalf("initialize error: %+v", out.Error)
	}
	var res struct {
		ProtocolVersion string `json:"protocolVersion"`
	}
	if err := json.Unmarshal(out.Result, &res); err != nil {
		t.Fatalf("decode: %v", err)
	}
	if res.ProtocolVersion == "2025-03-26" {
		t.Fatalf("server agreed to 2025-03-26")
	}
	if res.ProtocolVersion != "2025-11-25" {
		t.Fatalf("counter-offer %q, want 2025-11-25", res.ProtocolVersion)
	}
}

func TestStatelessRequestAtUnservedVersionIsRejected(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	body := map[string]any{
		"jsonrpc": "2.0", "id": 1, "method": "server/discover",
		"params": map[string]any{"_meta": statelessMeta("2025-03-26")},
	}

	// With the version header the transport refuses before JSON-RPC.
	resp, data := postRPC(t, ts.URL+"/mcp", map[string]string{
		"Mcp-Protocol-Version": "2025-03-26", "Mcp-Method": "server/discover",
	}, body)
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("header 2025-03-26 = %d %s, want 400", resp.StatusCode, data)
	}

	// Body-only, the protocol layer refuses with a JSON-RPC error.
	resp, data = postRPC(t, ts.URL+"/mcp", map[string]string{"Mcp-Method": "server/discover"}, body)
	if resp.StatusCode == http.StatusOK {
		if out := decodeRPC(t, resp, data); out.Error == nil {
			t.Fatalf("body 2025-03-26 discover succeeded: %s", out.Result)
		}
	}
}

func TestGetIsNotAllowed(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	resp, err := http.Get(ts.URL + "/mcp")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusMethodNotAllowed {
		t.Fatalf("GET /mcp = %d, want 405", resp.StatusCode)
	}
}

func TestAllowedHosts(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{AllowedHosts: []string{"catalyst-api.example"}})
	body := map[string]any{
		"jsonrpc": "2.0", "id": 1, "method": "server/discover",
		"params": map[string]any{"_meta": statelessMeta("2026-07-28")},
	}
	headers := map[string]string{"Mcp-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"}

	resp, _ := postRPC(t, ts.URL+"/mcp", headers, body)
	if resp.StatusCode != http.StatusMisdirectedRequest {
		t.Fatalf("foreign Host = %d, want 421", resp.StatusCode)
	}

	req, _ := http.NewRequest(http.MethodPost, ts.URL+"/mcp", nil)
	req.Host = "catalyst-api.example"
	if !hostAllowed(req, []string{"catalyst-api.example"}) {
		t.Fatalf("listed host rejected")
	}
	cases := map[string]bool{
		"catalyst-api.example:443":  true,
		"CATALYST-API.example.":     true,
		"evil.example":              false,
		"catalyst-api.example.evil": false,
	}
	for host, want := range cases {
		req.Host = host
		if got := hostAllowed(req, []string{"catalyst-api.example"}); got != want {
			t.Errorf("hostAllowed(%q) = %v, want %v", host, got, want)
		}
	}
	req.Host = "[::1]"
	if !hostAllowed(req, []string{"::1"}) {
		t.Errorf("bracketed IPv6 host rejected")
	}
}

func TestOnlyExactMCPPathsAreServed(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for _, path := range []string{"/mcp/x", "/mcpx", "/"} {
		resp, _ := postRPC(t, ts.URL+path, nil, map[string]any{"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
		if resp.StatusCode != http.StatusNotFound {
			t.Errorf("POST %s = %d, want 404", path, resp.StatusCode)
		}
	}
}

func connectClient(t *testing.T, endpoint, version string) *mcp.ClientSession {
	t.Helper()
	client := mcp.NewClient(&mcp.Implementation{Name: "test-client", Version: "0"}, nil)
	var opts *mcp.ClientSessionOptions
	if version != "" {
		opts = &mcp.ClientSessionOptions{ProtocolVersion: version}
	}
	cs, err := client.Connect(context.Background(), &mcp.StreamableClientTransport{Endpoint: endpoint}, opts)
	if err != nil {
		t.Fatalf("connect %s at %q: %v", endpoint, version, err)
	}
	t.Cleanup(func() { cs.Close() })
	return cs
}

func passthrough(next http.Handler) http.Handler { return next }

func TestHandlerRequiresAnAuthenticator(t *testing.T) {
	defer func() {
		if recover() == nil {
			t.Fatal("NewHandler accepted options without Authenticate")
		}
	}()
	NewHandler(HandlerOptions{MCP: NewMCPServer("test", discardLogger())})
}
