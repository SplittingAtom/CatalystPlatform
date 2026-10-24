package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/config"
)

const (
	validKey       = "pk_live_foundry_wire_test"
	protoLegacy    = "2025-11-25"
	protoStateless = "2026-07-28"
)

// stubUpstream plays both upstreams foundry-mcp talks to, as
// mcp/conformance/stub_api.py does for catalyst-mcp: the compute service's
// GET /healthz (status switchable) and the API's POST /auth/introspect
// (active only for validKey).
type stubUpstream struct {
	healthStatus atomic.Int32
	server       *httptest.Server
}

func newStubUpstream(t *testing.T) *stubUpstream {
	t.Helper()
	s := &stubUpstream{}
	s.healthStatus.Store(http.StatusOK)
	s.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/healthz":
			w.WriteHeader(int(s.healthStatus.Load()))
			_, _ = io.WriteString(w, `{"status":"ok"}`)
		case "/auth/introspect":
			if r.Header.Get("X-API-Key") == validKey {
				_, _ = io.WriteString(w, `{"active":true,"ver":"1","sub":"foundry-ci","principal_type":"service_account","token_type":"service_key"}`)
				return
			}
			_, _ = io.WriteString(w, `{"active":false}`)
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(s.server.Close)
	return s
}

// foundryServer runs the real foundry handler, configured the way run()
// configures it, against the stub.
func foundryServer(t *testing.T, up *stubUpstream) *httptest.Server {
	t.Helper()
	env := map[string]string{"MCP_PROXY_BASE_URL": up.server.URL, "MCP_INTROSPECT_URL": up.server.URL + "/auth/introspect"}
	cfg, err := config.LoadWith(func(k string) string { return env[k] }, config.FoundryDefaults())
	if err != nil {
		t.Fatal(err)
	}
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	ts := httptest.NewServer(newHandler(cfg, logger, prometheus.NewRegistry()))
	t.Cleanup(ts.Close)
	return ts
}

func getStatus(t *testing.T, url string) int {
	t.Helper()
	resp, err := http.Get(url)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	return resp.StatusCode
}

type rpcReply struct {
	Result json.RawMessage `json:"result"`
	Error  *struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
	} `json:"error"`
}

// post sends one JSON-RPC message and returns the HTTP status and the decoded
// reply (the last SSE data frame, or the JSON body).
func post(t *testing.T, url string, headers map[string]string, body any) (int, rpcReply) {
	t.Helper()
	raw, _ := json.Marshal(body)
	req, _ := http.NewRequest(http.MethodPost, url, bytes.NewReader(raw))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(resp.Body)
	payload := data
	if strings.HasPrefix(resp.Header.Get("Content-Type"), "text/event-stream") {
		sc := bufio.NewScanner(bytes.NewReader(data))
		for sc.Scan() {
			if line, ok := strings.CutPrefix(sc.Text(), "data:"); ok {
				payload = []byte(strings.TrimSpace(line))
			}
		}
	}
	var out rpcReply
	if resp.StatusCode == http.StatusOK {
		if err := json.Unmarshal(payload, &out); err != nil {
			t.Fatalf("decode %q: %v", payload, err)
		}
	}
	return resp.StatusCode, out
}

func initializeBody() map[string]any {
	return map[string]any{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": map[string]any{
		"protocolVersion": protoLegacy, "capabilities": map[string]any{}, "clientInfo": map[string]any{"name": "c", "version": "0"}}}
}

func TestFoundryProbes(t *testing.T) {
	up := newStubUpstream(t)
	ts := foundryServer(t, up)
	if code := getStatus(t, ts.URL+"/healthz"); code != http.StatusOK {
		t.Fatalf("/healthz = %d", code)
	}
	if code := getStatus(t, ts.URL+"/readyz"); code != http.StatusOK {
		t.Fatalf("/readyz with compute /healthz 200 = %d", code)
	}
	up.healthStatus.Store(http.StatusServiceUnavailable)
	if code := getStatus(t, ts.URL+"/readyz"); code != http.StatusServiceUnavailable {
		t.Fatalf("/readyz with compute /healthz 503 = %d", code)
	}
	if code := getStatus(t, ts.URL+"/healthz"); code != http.StatusOK {
		t.Fatalf("/healthz must not follow the upstream: %d", code)
	}
}

func TestFoundryRequiresACredential(t *testing.T) {
	ts := foundryServer(t, newStubUpstream(t))
	if code, _ := post(t, ts.URL+"/mcp", nil, initializeBody()); code != http.StatusUnauthorized {
		t.Fatalf("anonymous initialize = %d, want 401", code)
	}
	if code, _ := post(t, ts.URL+"/mcp", map[string]string{"X-API-Key": "pk_live_unknown"}, initializeBody()); code != http.StatusUnauthorized {
		t.Fatalf("inactive key initialize = %d, want 401", code)
	}
}

func TestFoundryInitializeIdentity(t *testing.T) {
	ts := foundryServer(t, newStubUpstream(t))
	code, out := post(t, ts.URL+"/mcp", map[string]string{"X-API-Key": validKey}, initializeBody())
	if code != http.StatusOK || out.Error != nil {
		t.Fatalf("initialize = %d %+v", code, out.Error)
	}
	var res struct {
		ServerInfo struct {
			Name string `json:"name"`
		} `json:"serverInfo"`
		Instructions string                     `json:"instructions"`
		Capabilities map[string]json.RawMessage `json:"capabilities"`
	}
	if err := json.Unmarshal(out.Result, &res); err != nil {
		t.Fatal(err)
	}
	if res.ServerInfo.Name != "foundry" || !strings.HasPrefix(res.Instructions, "Catalyst Foundry.") {
		t.Fatalf("identity = %q / %q", res.ServerInfo.Name, res.Instructions)
	}
	if _, ok := res.Capabilities["tools"]; !ok {
		t.Errorf("no tools capability: %s", out.Result)
	}
	for _, absent := range []string{"resources", "extensions"} {
		if raw, ok := res.Capabilities[absent]; ok {
			t.Errorf("foundry advertises %s: %s", absent, raw)
		}
	}
}

// TestFoundryToolsList: through the real handler, both revisions list
// exactly the F1 stage 1 read tools, each read-only, with no _meta.
func TestFoundryToolsList(t *testing.T) {
	ts := foundryServer(t, newStubUpstream(t))
	legacy := map[string]any{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
	stateless := map[string]any{"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": map[string]any{"_meta": map[string]any{
		"io.modelcontextprotocol/protocolVersion":    protoStateless,
		"io.modelcontextprotocol/clientCapabilities": map[string]any{},
		"io.modelcontextprotocol/clientInfo":         map[string]any{"name": "c", "version": "0"},
	}}}
	cases := map[string]struct {
		headers map[string]string
		body    map[string]any
	}{
		protoLegacy:    {map[string]string{"X-API-Key": validKey, "Mcp-Protocol-Version": protoLegacy}, legacy},
		protoStateless: {map[string]string{"X-API-Key": validKey, "Mcp-Protocol-Version": protoStateless, "Mcp-Method": "tools/list"}, stateless},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			code, out := post(t, ts.URL+"/mcp", tc.headers, tc.body)
			if code != http.StatusOK || out.Error != nil {
				t.Fatalf("tools/list = %d %+v", code, out.Error)
			}
			var res struct {
				Tools []struct {
					Name        string          `json:"name"`
					Meta        json.RawMessage `json:"_meta"`
					Annotations struct {
						ReadOnlyHint bool `json:"readOnlyHint"`
					} `json:"annotations"`
				} `json:"tools"`
			}
			if err := json.Unmarshal(out.Result, &res); err != nil {
				t.Fatal(err)
			}
			var names []string
			for _, tool := range res.Tools {
				names = append(names, tool.Name)
				if !tool.Annotations.ReadOnlyHint || len(tool.Meta) != 0 {
					t.Errorf("%s: readOnlyHint=%v _meta=%s", tool.Name, tool.Annotations.ReadOnlyHint, tool.Meta)
				}
			}
			const want = "get_capacity,get_quota,get_runtime,get_runtime_logs,get_runtime_metrics,list_containers,list_runtimes,list_workspaces"
			if strings.Join(names, ",") != want {
				t.Fatalf("tools = %v, want [%s]", names, want)
			}
		})
	}
}
