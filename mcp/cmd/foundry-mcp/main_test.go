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

const stubRuntimeID = "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f60"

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
	starts       atomic.Int32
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
		case "/foundry/workspaces/acme/runtimes/" + stubRuntimeID:
			_, _ = io.WriteString(w, `{"id":"`+stubRuntimeID+`","type":"development","status":"stopped","project_ref":"acme/site"}`)
		case "/runtimes/" + stubRuntimeID + "/start":
			if r.Method != http.MethodPost {
				w.WriteHeader(http.StatusMethodNotAllowed)
				return
			}
			s.starts.Add(1)
			_, _ = io.WriteString(w, `{"id":"`+stubRuntimeID+`","type":"development","status":"starting","project_ref":"acme/site"}`)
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
	return foundryServerEnv(t, up, nil)
}

// foundryServerEnv is foundryServer with extra environment variables.
func foundryServerEnv(t *testing.T, up *stubUpstream, extra map[string]string) *httptest.Server {
	t.Helper()
	env := map[string]string{"MCP_PROXY_BASE_URL": up.server.URL, "MCP_INTROSPECT_URL": up.server.URL + "/auth/introspect"}
	for k, v := range extra {
		env[k] = v
	}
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
		sc.Buffer(make([]byte, 0, 1<<20), 1<<20) // tools/list with 38 tools is one data: line well over the 64 KB default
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
	// WS 79b07e43: the Workspace Picker MCP App brings the resources
	// capability and the ui extension to this server too.
	for _, present := range []string{"resources", "extensions"} {
		if _, ok := res.Capabilities[present]; !ok {
			t.Errorf("foundry does not advertise %s: %s", present, out.Result)
		}
	}
	if !strings.Contains(string(res.Capabilities["extensions"]), "io.modelcontextprotocol/ui") {
		t.Errorf("ui extension missing: %s", res.Capabilities["extensions"])
	}
}

// Tool sets per MCP_FOUNDRY_ENABLE_MUTATIONS: the 19 read tools always, the
// 19 mutation tools only when it is true (its default).
const (
	readTools     = "get_app_icons,get_app_url,get_capacity,get_deployment,get_quota,get_runtime,get_runtime_logs,get_runtime_metrics,get_runtimes_metrics,list_containers,list_deploys,list_projects,list_runtimes,list_workspaces,open_application_picker,open_cluster_stats,open_containers,open_runtimes,open_workspace_picker"
	allTools      = "create_project,create_runtime,create_workspace,delete_deployment,delete_runtime,deploy_app,deploy_model,deploy_runtime,get_app_icons,get_app_url,get_capacity,get_deployment,get_quota,get_runtime,get_runtime_logs,get_runtime_metrics,get_runtimes_metrics,hibernate_runtime,list_containers,list_deploys,list_projects,list_runtimes,list_workspaces,open_application_picker,open_cluster_stats,open_containers,open_runtimes,open_workspace_picker,release_update,rollback_deployment,rollback_runtime,share_deployment,start_runtime,stop_runtime,test_model,update_runtime,upgrade_runtime,write_project_files"
	mutationNames = "create_project,create_runtime,create_workspace,delete_deployment,delete_runtime,deploy_app,deploy_model,deploy_runtime,hibernate_runtime,release_update,rollback_deployment,rollback_runtime,share_deployment,start_runtime,stop_runtime,test_model,update_runtime,upgrade_runtime,write_project_files"
	// uiTools are the tools with a _meta (each MCP App launch tool's
	// ui.resourceUri): the Workspace Picker, Cluster Stats, Containers, Runtimes and the
	// Application Picker, plus get_app_icons (app-only visibility, no template).
	uiTools = ",open_workspace_picker,open_cluster_stats,open_containers,open_runtimes,open_application_picker,get_app_icons,"
)

// TestFoundryToolsList: through the real handler, both revisions list the
// read tools (read-only; _meta only on the MCP App launch tool), plus the
// mutation tools (not read-only) unless the kill switch is off.
func TestFoundryToolsList(t *testing.T) {
	for setting, want := range map[string]string{"": allTools, "true": allTools, "false": readTools} {
		t.Run("mutations="+setting, func(t *testing.T) {
			ts := foundryServerEnv(t, newStubUpstream(t), map[string]string{"MCP_FOUNDRY_ENABLE_MUTATIONS": setting})
			for rev, names := range listToolsBothRevisions(t, ts) {
				if got := strings.Join(names, ","); got != want {
					t.Fatalf("%s: tools = [%s], want [%s]", rev, got, want)
				}
			}
		})
	}
}

// listToolsBothRevisions lists the tools under each protocol revision and
// checks every tool's annotations on the way.
func listToolsBothRevisions(t *testing.T, ts *httptest.Server) map[string][]string {
	t.Helper()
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
	out := map[string][]string{}
	for rev, tc := range cases {
		code, reply := post(t, ts.URL+"/mcp", tc.headers, tc.body)
		if code != http.StatusOK || reply.Error != nil {
			t.Fatalf("%s tools/list = %d %+v", rev, code, reply.Error)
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
		if err := json.Unmarshal(reply.Result, &res); err != nil {
			t.Fatal(err)
		}
		for _, tool := range res.Tools {
			out[rev] = append(out[rev], tool.Name)
			mutation := strings.Contains(","+mutationNames+",", ","+tool.Name+",")
			if tool.Annotations.ReadOnlyHint == mutation || (len(tool.Meta) != 0) != strings.Contains(uiTools, ","+tool.Name+",") {
				t.Errorf("%s %s: readOnlyHint=%v _meta=%s", rev, tool.Name, tool.Annotations.ReadOnlyHint, tool.Meta)
			}
		}
	}
	return out
}

// MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE reaches the tools: with 1 per minute
// the second start_runtime is refused (-32014) before it goes upstream.
func TestFoundryMutationRateIsWired(t *testing.T) {
	up := newStubUpstream(t)
	ts := foundryServerEnv(t, up, map[string]string{"MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE": "1"})
	headers := map[string]string{"X-API-Key": validKey, "Mcp-Protocol-Version": protoLegacy}
	callStart := func(id int) rpcReply {
		code, reply := post(t, ts.URL+"/mcp", headers, map[string]any{"jsonrpc": "2.0", "id": id, "method": "tools/call",
			"params": map[string]any{"name": "start_runtime", "arguments": map[string]any{"workspace_ref": "acme", "runtime_id": stubRuntimeID}}})
		if code != http.StatusOK {
			t.Fatalf("tools/call = %d", code)
		}
		return reply
	}
	if reply := callStart(10); reply.Error != nil || strings.Contains(string(reply.Result), `"isError":true`) {
		t.Fatalf("first start: %+v %s", reply.Error, reply.Result)
	}
	if reply := callStart(11); reply.Error == nil || reply.Error.Code != -32014 {
		t.Fatalf("second start = %+v %s, want error -32014", reply.Error, reply.Result)
	}
	if n := up.starts.Load(); n != 1 {
		t.Fatalf("%d upstream starts, want 1", n)
	}
}
