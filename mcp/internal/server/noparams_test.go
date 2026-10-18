package server

import (
	"net/http"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/observe"
)

func productionTelemetry() mcp.Middleware {
	return observe.Middleware(observe.NewMetrics(prometheus.NewRegistry()), discardLogger())
}

// Requests whose params member is absent reach middleware as a typed-nil
// params pointer. The TypeScript SDK client (ext-apps basic-host) sends
// tools/list that way; with the production middleware stack every such
// method must answer normally, not as a recovered panic (found in CAT-231).
func TestRequestsWithoutParamsThroughTheProductionStack(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for _, method := range []string{"tools/list", "resources/list", "resources/templates/list", "ping"} {
		t.Run(method, func(t *testing.T) {
			out := callLegacy(t, ts.URL+"/mcp", method, nil)
			if out.Error != nil {
				t.Fatalf("%s without params: %+v", method, out.Error)
			}
		})
	}
	// Methods that require params are refused by the SDK's transport with a
	// 400 before any middleware runs.
	for _, method := range []string{"tools/call", "resources/read"} {
		resp, body := postRPC(t, ts.URL+"/mcp", map[string]string{"Mcp-Protocol-Version": ProtocolNov2025},
			map[string]any{"jsonrpc": "2.0", "id": 9, "method": method})
		if resp.StatusCode != http.StatusBadRequest {
			t.Fatalf("%s without params: %d %s", method, resp.StatusCode, body)
		}
	}
	// Undeclared methods keep their -32601, params or not.
	if out := callLegacy(t, ts.URL+"/mcp", "prompts/list", nil); out.Error == nil || out.Error.Code != codeMethodNotFound {
		t.Fatalf("prompts/list without params: %+v", out)
	}
}
