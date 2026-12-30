package main

import (
	"bytes"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/config"
)

// Sign-in on the real foundry-mcp handler (CAT-359). Two stubs, because
// foundry-mcp has two upstreams: its tools call the compute service, while
// introspection and the token exchange happen at the Catalyst API.

const (
	foundryResource  = "https://mcp.foundry.example.test/mcp"
	foundryIssuer    = "https://catalyst-api.example.test"
	foundryDiscovery = "/.well-known/oauth-protected-resource/mcp"
	fReadToken       = "cmcp_at_foundry_read_token_00001"
	fWriteToken      = "cmcp_at_foundry_write_token_0001"
	fCatalystToken   = "cmcp_at_token_for_catalyst_mcp_1"
	fInternalRead    = "cmcp_it_foundry_internal_read_01"
	fInternalWrite   = "cmcp_it_foundry_internal_write_1"
	fServiceKey      = "sk_live_foundry_mcp_service_key"
)

type seen struct {
	method, path, authorization, apiKey string
}

type signInStubs struct {
	mu      sync.Mutex
	compute []seen
	api     *httptest.Server
	comp    *httptest.Server
}

func newSignInStubs(t *testing.T) *signInStubs {
	t.Helper()
	s := &signInStubs{}
	tokens := map[string]struct{ scope, aud, internal string }{
		fReadToken:     {"read", foundryResource, fInternalRead},
		fWriteToken:    {"read write", foundryResource, fInternalWrite},
		fCatalystToken: {"read write", "https://catalyst-api.example.test/mcp", ""},
	}
	s.api = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/auth/introspect":
			secret := r.Header.Get("X-API-Key")
			if secret == "" {
				secret = strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
			}
			if secret == validKey {
				_, _ = io.WriteString(w, `{"active":true,"ver":"1","sub":"foundry-ci","principal_type":"service_account","token_type":"service_key"}`)
				return
			}
			var body struct {
				Resource string `json:"resource"`
			}
			_ = json.Unmarshal(raw, &body)
			if tok, ok := tokens[secret]; ok && body.Resource == tok.aud {
				_, _ = io.WriteString(w, `{"active":true,"ver":"1","token_type":"mcp_oauth","sub":"user-7","principal_type":"user","aud":"`+
					tok.aud+`","client_id":"https://client.example/meta.json","oauth_scope":"`+tok.scope+`","exp":4102444800}`)
				return
			}
			_, _ = io.WriteString(w, `{"active":false}`)
		case "/oauth/token":
			form, _ := url.ParseQuery(string(raw))
			tok, ok := tokens[form.Get("subject_token")]
			switch {
			case r.Header.Get("X-API-Key") != fServiceKey:
				w.WriteHeader(http.StatusUnauthorized)
				_, _ = io.WriteString(w, `{"error":"invalid_client"}`)
			case !ok || tok.aud != foundryResource:
				w.WriteHeader(http.StatusBadRequest)
				_, _ = io.WriteString(w, `{"error":"invalid_target"}`)
			default:
				_, _ = io.WriteString(w, `{"access_token":"`+tok.internal+`","token_type":"Bearer","expires_in":300}`)
			}
		default:
			t.Errorf("the API stub got %s %s: tools must call compute", r.Method, r.URL.Path)
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(s.api.Close)
	s.comp = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path == "/auth/introspect" || r.URL.Path == "/oauth/token" {
			t.Errorf("compute got %s: credentials are checked and exchanged at the API", r.URL.Path)
		}
		if r.URL.Path != "/healthz" {
			s.mu.Lock()
			s.compute = append(s.compute, seen{r.Method, r.URL.Path, r.Header.Get("Authorization"), r.Header.Get("X-API-Key")})
			s.mu.Unlock()
		}
		_, _ = io.WriteString(w, `{"id":"`+stubRuntimeID+`","type":"development","status":"stopped","project_ref":"acme/site"}`)
	}))
	t.Cleanup(s.comp.Close)
	return s
}

func (s *signInStubs) computeCalls() []seen {
	s.mu.Lock()
	defer s.mu.Unlock()
	return slices.Clone(s.compute)
}

func foundrySignInServer(t *testing.T, s *signInStubs, signIn bool) (*httptest.Server, *bytes.Buffer) {
	t.Helper()
	env := map[string]string{"MCP_PROXY_BASE_URL": s.comp.URL, "MCP_INTROSPECT_URL": s.api.URL + "/auth/introspect"}
	if signIn {
		env["MCP_OAUTH_RESOURCE"] = foundryResource
		env["MCP_OAUTH_ISSUER"] = foundryIssuer
		env["MCP_OAUTH_SERVICE_KEY"] = fServiceKey
	}
	cfg, err := config.LoadWith(func(k string) string { return env[k] }, config.FoundryDefaults())
	if err != nil {
		t.Fatal(err)
	}
	logs := &bytes.Buffer{}
	handler, err := buildHandler(cfg, slog.New(slog.NewJSONHandler(logs, &slog.HandlerOptions{Level: slog.LevelDebug})), prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	ts := httptest.NewServer(handler)
	t.Cleanup(ts.Close)
	return ts, logs
}

// send posts one JSON-RPC message with a bearer credential and returns the
// status and the challenge.
func send(t *testing.T, ts *httptest.Server, token string, message any) (int, string) {
	t.Helper()
	raw, _ := json.Marshal(message)
	req, _ := http.NewRequest(http.MethodPost, ts.URL+"/mcp", bytes.NewReader(raw))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	req.Header.Set("Mcp-Protocol-Version", protoLegacy)
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	return resp.StatusCode, resp.Header.Get("WWW-Authenticate")
}

func foundryCall(name string) map[string]any {
	return map[string]any{"jsonrpc": "2.0", "id": 7, "method": "tools/call",
		"params": map[string]any{"name": name, "arguments": map[string]any{"workspace_ref": "acme", "runtime_id": stubRuntimeID}}}
}

func TestFoundrySignInOffIsToday(t *testing.T) {
	s := newSignInStubs(t)
	ts, _ := foundrySignInServer(t, s, false)
	if code := getStatus(t, ts.URL+foundryDiscovery); code != http.StatusNotFound {
		t.Fatalf("discovery = %d with sign-in off, want 404", code)
	}
	for _, token := range []string{"", fWriteToken} {
		if code, challenge := send(t, ts, token, foundryCall("start_runtime")); code != 401 || challenge != `Bearer realm="catalyst"` {
			t.Fatalf("token %.8q: %d %q", token, code, challenge)
		}
	}
	if len(s.computeCalls()) != 0 {
		t.Fatal("compute was called")
	}
}

func TestFoundryDiscoveryDocument(t *testing.T) {
	ts, _ := foundrySignInServer(t, newSignInStubs(t), true)
	for _, path := range []string{foundryDiscovery, "/.well-known/oauth-protected-resource"} {
		resp, err := http.Get(ts.URL + path)
		if err != nil {
			t.Fatal(err)
		}
		raw, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		var doc map[string]any
		if err := json.Unmarshal(raw, &doc); err != nil || resp.StatusCode != 200 {
			t.Fatalf("%s = %d %v", path, resp.StatusCode, err)
		}
		got, _ := json.Marshal(doc)
		want, _ := json.Marshal(map[string]any{
			"resource":                 foundryResource,
			"authorization_servers":    []any{foundryIssuer},
			"scopes_supported":         []any{"read", "write"},
			"bearer_methods_supported": []any{"header"},
			"resource_name":            "Catalyst Foundry",
		})
		if string(got) != string(want) {
			t.Fatalf("%s:\n got %s\nwant %s", path, got, want)
		}
	}
	code, challenge := send(t, ts, "", foundryCall("start_runtime"))
	want := `Bearer realm="catalyst", scope="read", resource_metadata="https://mcp.foundry.example.test` + foundryDiscovery + `"`
	if code != 401 || challenge != want {
		t.Fatalf("challenge = %d %q\nwant %q", code, challenge, want)
	}
}

func TestFoundrySignInEndToEnd(t *testing.T) {
	s := newSignInStubs(t)
	ts, logs := foundrySignInServer(t, s, true)

	// Read connection: a tool that changes a Runtime is refused at the gate.
	code, challenge := send(t, ts, fReadToken, foundryCall("start_runtime"))
	if code != 403 || !strings.Contains(challenge, `error="insufficient_scope"`) || !strings.Contains(challenge, `scope="write"`) {
		t.Fatalf("start_runtime on a read connection: %d %q", code, challenge)
	}
	if n := len(s.computeCalls()); n != 0 {
		t.Fatalf("compute was called %d times for a refused tool", n)
	}
	// A token issued for the Catalyst server is not accepted here.
	if code, _ := send(t, ts, fCatalystToken, foundryCall("start_runtime")); code != 401 {
		t.Fatalf("another server's token: %d", code)
	}
	// Write connection: compute is called with the internal token only.
	if code, _ := send(t, ts, fWriteToken, foundryCall("start_runtime")); code != 200 {
		t.Fatalf("start_runtime on a write connection: %d", code)
	}
	calls := s.computeCalls()
	if len(calls) == 0 {
		t.Fatal("compute was not called")
	}
	for _, c := range calls {
		if c.authorization != "Bearer "+fInternalWrite || c.apiKey != "" {
			t.Fatalf("%s %s did not carry the internal token alone", c.method, c.path)
		}
	}
	// A key is forwarded as itself, as before.
	before := len(calls)
	if code, _ := send(t, ts, validKey, foundryCall("start_runtime")); code != 200 {
		t.Fatalf("key: %d", code)
	}
	for _, c := range s.computeCalls()[before:] {
		if c.apiKey != validKey || c.authorization != "" {
			t.Fatalf("%s %s: the key was not forwarded unchanged", c.method, c.path)
		}
	}
	for _, secret := range []string{fReadToken, fWriteToken, fCatalystToken, fInternalRead, fInternalWrite, fServiceKey, validKey} {
		if strings.Contains(logs.String(), secret) {
			t.Fatalf("a credential (%.10s...) appears in the server's log", secret)
		}
	}
}

// The reviewed set of Foundry tools that change something: a new tool that is
// not annotated read-only fails here until it is added.
func TestFoundryToolsThatNeedWrite(t *testing.T) {
	s := newSignInStubs(t)
	ts, _ := foundrySignInServer(t, s, true)
	names := listToolsBothRevisions(t, ts)[protoLegacy]
	if len(names) == 0 {
		t.Fatal("no tools listed")
	}
	var needWrite []string
	for _, name := range names {
		code, _ := send(t, ts, fReadToken, foundryCall(name))
		switch code {
		case 403:
			needWrite = append(needWrite, name)
		case 200:
		default:
			t.Fatalf("%s: status %d", name, code)
		}
	}
	slices.Sort(needWrite)
	want := []string{"create_project", "create_runtime", "create_workspace", "delete_deployment", "delete_runtime",
		"deploy_app", "deploy_model", "deploy_runtime", "hibernate_runtime", "release_update", "rollback_deployment",
		"rollback_runtime", "share_deployment", "start_runtime", "stop_runtime", "test_model", "update_runtime",
		"upgrade_runtime", "write_project_files"}
	if !slices.Equal(needWrite, want) {
		t.Fatalf("tools that need write = %v, want %v", needWrite, want)
	}
}
