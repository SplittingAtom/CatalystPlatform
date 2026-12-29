package main

import (
	"bufio"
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

// Sign-in on the real catalyst-mcp handler (CAT-359), against a stub that
// plays Catalyst's API the way the real one behaves: a sign-in token is
// active only for the server named in the introspection request, and the
// exchange needs this server's service key.

const (
	resource      = "https://catalyst-api.example.test/mcp"
	issuer        = "https://catalyst-api.example.test"
	discoveryPath = "/.well-known/oauth-protected-resource/mcp"
	readToken     = "cmcp_at_catalyst_read_token_0001"
	writeToken    = "cmcp_at_catalyst_write_token_001"
	foreignToken  = "cmcp_at_token_for_another_server"
	internalRead  = "cmcp_it_catalyst_internal_read_1"
	internalWrite = "cmcp_it_catalyst_internal_write1"
	serviceKey    = "sk_live_catalyst_mcp_service_key"
	personalKey   = "pk_live_catalyst_wire_test_key"
	protoLegacy   = "2025-11-25"
)

type upstreamCall struct {
	method, path, authorization, apiKey string
}

type stubAPI struct {
	mu     sync.Mutex
	calls  []upstreamCall
	server *httptest.Server
}

func signInAnswer(scope, aud string) string {
	return `{"active":true,"ver":"1","token_type":"mcp_oauth","sub":"user-7","principal_type":"user","aud":"` + aud +
		`","client_id":"https://client.example/meta.json","oauth_scope":"` + scope + `","exp":4102444800}`
}

func newStubAPI(t *testing.T) *stubAPI {
	t.Helper()
	s := &stubAPI{}
	tokens := map[string]struct{ scope, aud, internal string }{
		readToken:    {"read", resource, internalRead},
		writeToken:   {"read write", resource, internalWrite},
		foreignToken: {"read write", "https://mcp.foundry.example.test/mcp", ""},
	}
	s.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/health":
			_, _ = io.WriteString(w, `{"status":"healthy"}`)
		case "/auth/introspect":
			secret := r.Header.Get("X-API-Key")
			if secret == "" {
				secret = strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
			}
			if secret == personalKey {
				_, _ = io.WriteString(w, `{"active":true,"ver":"1","sub":"user-1","principal_type":"user","token_type":"personal_key"}`)
				return
			}
			var body struct {
				Resource string `json:"resource"`
			}
			_ = json.Unmarshal(raw, &body)
			if tok, ok := tokens[secret]; ok && body.Resource == tok.aud {
				_, _ = io.WriteString(w, signInAnswer(tok.scope, tok.aud))
				return
			}
			_, _ = io.WriteString(w, `{"active":false}`)
		case "/oauth/token":
			form, _ := url.ParseQuery(string(raw))
			tok, ok := tokens[form.Get("subject_token")]
			switch {
			case r.Header.Get("X-API-Key") != serviceKey:
				w.WriteHeader(http.StatusUnauthorized)
				_, _ = io.WriteString(w, `{"error":"invalid_client"}`)
			case !ok || tok.aud != resource:
				w.WriteHeader(http.StatusBadRequest)
				_, _ = io.WriteString(w, `{"error":"invalid_target"}`)
			default:
				_, _ = io.WriteString(w, `{"access_token":"`+tok.internal+`","token_type":"Bearer","expires_in":300}`)
			}
		default:
			s.mu.Lock()
			s.calls = append(s.calls, upstreamCall{r.Method, r.URL.Path, r.Header.Get("Authorization"), r.Header.Get("X-API-Key")})
			s.mu.Unlock()
			_, _ = io.WriteString(w, `{"streams":[],"event_id":"1-0"}`)
		}
	}))
	t.Cleanup(s.server.Close)
	return s
}

func (s *stubAPI) toolCalls() []upstreamCall {
	s.mu.Lock()
	defer s.mu.Unlock()
	return slices.Clone(s.calls)
}

func catalystServer(t *testing.T, api *stubAPI, signIn bool) (*httptest.Server, *bytes.Buffer) {
	t.Helper()
	env := map[string]string{"MCP_PROXY_BASE_URL": api.server.URL}
	if signIn {
		env["MCP_OAUTH_RESOURCE"] = resource
		env["MCP_OAUTH_ISSUER"] = issuer
		env["MCP_OAUTH_SERVICE_KEY"] = serviceKey
	}
	cfg, err := config.Load(func(k string) string { return env[k] })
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

type reply struct {
	status    int
	challenge string
	body      string
}

func call(t *testing.T, ts *httptest.Server, token string, message any) reply {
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
	data, _ := io.ReadAll(resp.Body)
	body := string(data)
	if strings.HasPrefix(resp.Header.Get("Content-Type"), "text/event-stream") {
		sc := bufio.NewScanner(bytes.NewReader(data))
		sc.Buffer(make([]byte, 0, 1<<20), 1<<20)
		for sc.Scan() {
			if line, ok := strings.CutPrefix(sc.Text(), "data:"); ok {
				body = strings.TrimSpace(line)
			}
		}
	}
	return reply{resp.StatusCode, resp.Header.Get("WWW-Authenticate"), body}
}

func toolCall(name string, args map[string]any) map[string]any {
	return map[string]any{"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": map[string]any{"name": name, "arguments": args}}
}

var publish = toolCall("publish_message", map[string]any{"topic": "t", "data": map[string]any{"k": "v"}})

func TestCatalystSignInOffIsToday(t *testing.T) {
	api := newStubAPI(t)
	ts, _ := catalystServer(t, api, false)
	for _, path := range []string{discoveryPath, "/.well-known/oauth-protected-resource"} {
		resp, err := http.Get(ts.URL + path)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusNotFound {
			t.Fatalf("%s = %d with sign-in off, want 404", path, resp.StatusCode)
		}
	}
	if got := call(t, ts, "", toolCall("list_streams", nil)); got.status != 401 || got.challenge != `Bearer realm="catalyst"` {
		t.Fatalf("anonymous: %d %q", got.status, got.challenge)
	}
	if got := call(t, ts, writeToken, toolCall("list_streams", nil)); got.status != 401 || got.challenge != `Bearer realm="catalyst"` {
		t.Fatalf("sign-in token with sign-in off: %d %q", got.status, got.challenge)
	}
	if got := call(t, ts, personalKey, toolCall("list_streams", nil)); got.status != 200 {
		t.Fatalf("key: %d %s", got.status, got.body)
	}
	if calls := api.toolCalls(); len(calls) != 1 || calls[0].apiKey != personalKey || calls[0].authorization != "" {
		t.Fatalf("upstream calls = %d", len(calls))
	}
}

func TestCatalystDiscoveryDocument(t *testing.T) {
	ts, _ := catalystServer(t, newStubAPI(t), true)
	for _, path := range []string{discoveryPath, "/.well-known/oauth-protected-resource"} {
		resp, err := http.Get(ts.URL + path) // no credential: the document is public
		if err != nil {
			t.Fatal(err)
		}
		raw, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode != 200 || !strings.HasPrefix(resp.Header.Get("Content-Type"), "application/json") {
			t.Fatalf("%s = %d %s", path, resp.StatusCode, resp.Header.Get("Content-Type"))
		}
		var doc map[string]any
		if err := json.Unmarshal(raw, &doc); err != nil {
			t.Fatal(err)
		}
		want := map[string]any{
			"resource":                 resource,
			"authorization_servers":    []any{issuer},
			"scopes_supported":         []any{"read", "write"},
			"bearer_methods_supported": []any{"header"},
			"resource_name":            "Catalyst",
		}
		got, _ := json.Marshal(doc)
		expected, _ := json.Marshal(want)
		if string(got) != string(expected) {
			t.Fatalf("%s:\n got %s\nwant %s", path, got, expected)
		}
		if bytes.Contains(raw, []byte("null")) || bytes.Contains(raw, []byte(serviceKey)) {
			t.Fatalf("document carries a null or the key: %s", raw)
		}
	}
	// The challenge points at the document on the resource's own origin.
	got := call(t, ts, "", toolCall("list_streams", nil))
	want := `Bearer realm="catalyst", scope="read", resource_metadata="https://catalyst-api.example.test` + discoveryPath + `"`
	if got.status != 401 || got.challenge != want {
		t.Fatalf("challenge = %d %q\nwant %q", got.status, got.challenge, want)
	}
}

func TestCatalystSignInEndToEnd(t *testing.T) {
	api := newStubAPI(t)
	ts, logs := catalystServer(t, api, true)

	// Read connection, read tool: upstream is called with the internal token.
	if got := call(t, ts, readToken, toolCall("list_streams", nil)); got.status != 200 || strings.Contains(got.body, `"isError":true`) {
		t.Fatalf("read tool: %d %s", got.status, got.body)
	}
	// Read connection, tool that changes data: refused before anything is called.
	got := call(t, ts, readToken, publish)
	if got.status != 403 || !strings.Contains(got.challenge, `error="insufficient_scope"`) || !strings.Contains(got.challenge, `scope="write"`) {
		t.Fatalf("write tool on a read connection: %d %q", got.status, got.challenge)
	}
	// The read tool for SQL stays available to it.
	if got := call(t, ts, readToken, toolCall("query_sql_readonly", map[string]any{"sql": "SELECT 1"})); got.status != 200 {
		t.Fatalf("query_sql_readonly on a read connection: %d", got.status)
	}
	// Write connection: the same call goes through.
	if got := call(t, ts, writeToken, publish); got.status != 200 || strings.Contains(got.body, `"isError":true`) {
		t.Fatalf("write tool: %d %s", got.status, got.body)
	}
	// A token issued for the Foundry server is not accepted here.
	if got := call(t, ts, foreignToken, toolCall("list_streams", nil)); got.status != 401 {
		t.Fatalf("another server's token: %d", got.status)
	}
	// A key works exactly as before, forwarded as itself.
	if got := call(t, ts, personalKey, publish); got.status != 200 {
		t.Fatalf("key: %d %s", got.status, got.body)
	}

	want := []upstreamCall{
		{"GET", "/event-hub/streams", "Bearer " + internalRead, ""},
		{"POST", "/query/sql", "Bearer " + internalRead, ""},
		{"POST", "/event-hub/publish", "Bearer " + internalWrite, ""},
		{"POST", "/event-hub/publish", "", personalKey},
	}
	if calls := api.toolCalls(); !slices.Equal(calls, want) {
		for _, c := range calls {
			t.Logf("%s %s internal-read=%v internal-write=%v", c.method, c.path,
				c.authorization == "Bearer "+internalRead, c.authorization == "Bearer "+internalWrite)
		}
		t.Fatalf("upstream saw %d calls, want four: three with internal tokens, one with the key", len(calls))
	}
	for _, secret := range []string{readToken, writeToken, foreignToken, internalRead, internalWrite, serviceKey, personalKey} {
		if strings.Contains(logs.String(), secret) {
			t.Fatalf("a credential (%.10s...) appears in the server's log", secret)
		}
	}
}

// Which tools a read-only connection may call follows from the annotations
// clients already see. This list is the reviewed set of tools that change
// data: a new tool that is not read-only fails here until it is added.
func TestCatalystToolsThatNeedWrite(t *testing.T) {
	ts, _ := catalystServer(t, newStubAPI(t), true)
	listed := call(t, ts, personalKey, map[string]any{"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
	var out struct {
		Result struct {
			Tools []struct {
				Name string `json:"name"`
			} `json:"tools"`
		} `json:"result"`
	}
	if err := json.Unmarshal([]byte(listed.body), &out); err != nil || len(out.Result.Tools) == 0 {
		t.Fatalf("tools/list: %v %s", err, listed.body)
	}
	var needWrite []string
	for _, tool := range out.Result.Tools {
		got := call(t, ts, readToken, toolCall(tool.Name, nil))
		switch got.status {
		case 403:
			needWrite = append(needWrite, tool.Name)
		case 200:
		default:
			t.Fatalf("%s: status %d", tool.Name, got.status)
		}
	}
	slices.Sort(needWrite)
	// query_sql runs any statement; a read-only connection has query_sql_readonly.
	want := []string{"ack_group", "build_training_set", "publish_message", "query_sql", "read_group", "subscribe_webhook"}
	if !slices.Equal(needWrite, want) {
		t.Fatalf("tools that need write = %v, want %v", needWrite, want)
	}
}
