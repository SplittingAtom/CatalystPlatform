package server

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const e2eKey = "pk_live_end_to_end_secret"

type headerTransport struct {
	headers map[string]string
	base    http.RoundTripper
}

func (h headerTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	r = r.Clone(r.Context())
	for k, v := range h.headers {
		r.Header.Set(k, v)
	}
	return h.base.RoundTrip(r)
}

func TestTwoCredentialsAreRejectedBeforeJSONRPC(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	resp, data := postRPC(t, ts.URL+"/mcp", map[string]string{
		"X-API-Key":     "sk_live_one",
		"Authorization": "Bearer pk_live_two",
	}, "not even json-rpc")
	if resp.StatusCode != http.StatusBadRequest || !strings.Contains(string(data), "two credentials supplied") {
		t.Fatalf("two credentials = %d %q, want 400 two credentials supplied", resp.StatusCode, data)
	}
}

func TestBearerKeyReachesUpstreamAsXAPIKey(t *testing.T) {
	var gotKey, gotAuth string
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotKey, gotAuth = r.Header.Get("X-API-Key"), r.Header.Get("Authorization")
		_, _ = io.WriteString(w, `{"streams":[]}`)
	}))
	defer api.Close()

	client := proxy.New(proxy.Options{BaseURL: api.URL, Timeout: time.Second, MaxResponseBytes: 1 << 20,
		Logger: discardLogger(), UserAgent: "test"})
	srv := NewMCPServer("test", discardLogger())
	srv.AddTool(&mcp.Tool{Name: "probe", InputSchema: map[string]any{"type": "object"}},
		func(ctx context.Context, req *mcp.CallToolRequest) (*mcp.CallToolResult, error) {
			return client.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/event-hub/streams", Route: "/event-hub/streams"})
		})
	ts := newTestServer(t, HandlerOptions{MCP: srv})

	for _, version := range []string{"", "2025-11-25"} {
		httpClient := &http.Client{Transport: headerTransport{
			headers: map[string]string{"Authorization": "Bearer " + e2eKey},
			base:    http.DefaultTransport,
		}}
		mc := mcp.NewClient(&mcp.Implementation{Name: "t", Version: "0"}, nil)
		var opts *mcp.ClientSessionOptions
		if version != "" {
			opts = &mcp.ClientSessionOptions{ProtocolVersion: version}
		}
		cs, err := mc.Connect(context.Background(), &mcp.StreamableClientTransport{Endpoint: ts.URL + "/mcp", HTTPClient: httpClient}, opts)
		if err != nil {
			t.Fatalf("connect: %v", err)
		}
		res, err := cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "probe", Arguments: map[string]any{}})
		cs.Close()
		if err != nil || res.IsError {
			t.Fatalf("call (%q): %v %+v", version, err, res)
		}
		if gotKey != e2eKey || gotAuth != "" {
			t.Fatalf("(%q) upstream saw X-API-Key=%q Authorization=%q", version, gotKey, gotAuth)
		}
	}
}
