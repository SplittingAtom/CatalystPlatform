package server

import (
	"context"
	"io"
	"net/http"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/config"
)

func signInConfig() config.OAuth {
	return config.OAuth{Resource: "https://mcp.example.test/mcp", Issuer: "https://issuer.example.test",
		TokenURL: "http://api.test/oauth/token", ServiceKey: "sk_live_server_test_service_key", ChallengeScope: "read"}
}

func TestDiscoveryDocumentIsPublicButKeepsTheHostPolicy(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{
		MCP:               NewMCPServer("test", discardLogger()),
		ProtectedResource: ProtectedResourceHandler(signInConfig(), "Test"),
		AllowedHosts:      []string{"mcp.example.test"},
	})
	get := func(method, path, host string) *http.Response {
		req, _ := http.NewRequest(method, ts.URL+path, nil)
		req.Host = host
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { resp.Body.Close() })
		return resp
	}
	for _, path := range []string{PathProtectedResource, PathProtectedResourceRoot} {
		resp := get(http.MethodGet, path, "mcp.example.test")
		body, _ := io.ReadAll(resp.Body)
		if resp.StatusCode != 200 || resp.Header.Get("Access-Control-Allow-Origin") != "*" {
			t.Fatalf("%s = %d (CORS %q)", path, resp.StatusCode, resp.Header.Get("Access-Control-Allow-Origin"))
		}
		if len(body) == 0 || resp.Header.Get("WWW-Authenticate") != "" {
			t.Fatalf("%s asked for a credential or was empty", path)
		}
		if resp := get(http.MethodGet, path, "attacker.example"); resp.StatusCode == 200 {
			t.Fatalf("%s served to a Host outside the allow-list", path)
		}
		if resp := get(http.MethodPost, path, "mcp.example.test"); resp.StatusCode != http.StatusMethodNotAllowed {
			t.Fatalf("POST %s = %d, want 405", path, resp.StatusCode)
		}
	}
	// Nothing else under /.well-known is served.
	if resp := get(http.MethodGet, "/.well-known/oauth-authorization-server", "mcp.example.test"); resp.StatusCode != http.StatusNotFound {
		t.Fatalf("authorization server metadata on the MCP server = %d, want 404", resp.StatusCode)
	}
}

func TestReadOnlyToolsFollowTheAnnotations(t *testing.T) {
	srv := NewMCPServer("test", discardLogger())
	noop := func(context.Context, *mcp.CallToolRequest) (*mcp.CallToolResult, error) {
		return &mcp.CallToolResult{}, nil
	}
	schema := map[string]any{"type": "object"}
	srv.AddTool(&mcp.Tool{Name: "reads", InputSchema: schema, Annotations: &mcp.ToolAnnotations{ReadOnlyHint: true}}, noop)
	srv.AddTool(&mcp.Tool{Name: "writes", InputSchema: schema, Annotations: &mcp.ToolAnnotations{ReadOnlyHint: false}}, noop)
	srv.AddTool(&mcp.Tool{Name: "unannotated", InputSchema: schema}, noop)
	got, err := ReadOnlyTools(context.Background(), srv)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 1 || !got["reads"] {
		t.Fatalf("read-only tools = %v, want only \"reads\"", got)
	}
}

func TestNewSignInIsNilWhenOff(t *testing.T) {
	got, err := NewSignIn(context.Background(), config.Config{}, NewMCPServer("test", discardLogger()), "Test", discardLogger())
	if got != nil || err != nil {
		t.Fatalf("NewSignIn = %v, %v with sign-in off", got, err)
	}
}
