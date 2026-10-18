package server

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"time"
)

const (
	codeMethodNotFound     = -32601
	codeInvalidParams      = -32602
	codeHeaderMismatch     = -32020
	codeUnsupportedVersion = -32022
)

// call07 sends one 2026-07-28 request with the headers a compliant client
// mirrors from the body; override replaces or removes (empty value) headers.
func call07(t *testing.T, url, method string, params map[string]any, override map[string]string) (*http.Response, rpcResponse) {
	t.Helper()
	params = withDefaultMeta(params)
	headers := map[string]string{"Mcp-Protocol-Version": ProtocolStateless, "Mcp-Method": method}
	if name, ok := params["name"].(string); ok {
		headers["Mcp-Name"] = name
	}
	if uri, ok := params["uri"].(string); ok {
		headers["Mcp-Name"] = uri
	}
	for k, v := range override {
		headers[k] = v
	}
	resp, data := postRPC(t, url, dropEmpty(headers), map[string]any{"jsonrpc": "2.0", "id": 7, "method": method, "params": params})
	return resp, decodeRPC(t, resp, data)
}

// callLegacy sends one request as a 2025-11-25 client after the handshake.
func callLegacy(t *testing.T, url, method string, params map[string]any) rpcResponse {
	t.Helper()
	body := map[string]any{"jsonrpc": "2.0", "id": 9, "method": method}
	if params != nil {
		body["params"] = params
	}
	resp, data := postRPC(t, url, map[string]string{"Mcp-Protocol-Version": ProtocolNov2025}, body)
	return decodeRPC(t, resp, data)
}

// withDefaultMeta returns a copy of params with the 2026-07-28 _meta added
// unless one is present; the caller's map is never modified.
func withDefaultMeta(params map[string]any) map[string]any {
	out := map[string]any{"_meta": statelessMeta(ProtocolStateless)}
	for k, v := range params {
		out[k] = v
	}
	return out
}

func dropEmpty(m map[string]string) map[string]string {
	out := map[string]string{}
	for k, v := range m {
		if v != "" {
			out[k] = v
		}
	}
	return out
}

func errCode(r rpcResponse) int {
	if r.Error == nil {
		return 0
	}
	return r.Error.Code
}

// CAT-223 ac-2: header/body mismatch -> -32020.
func TestHeaderBodyMismatchIs32020(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	cases := map[string]struct {
		method   string
		params   map[string]any
		override map[string]string
	}{
		"Mcp-Method differs":           {"tools/list", nil, map[string]string{"Mcp-Method": "tools/call"}},
		"Mcp-Name differs":             {"tools/call", map[string]any{"name": "list_streams", "arguments": map[string]any{}}, map[string]string{"Mcp-Name": "query_sql"}},
		"Mcp-Protocol-Version differs": {"tools/list", nil, map[string]string{"Mcp-Protocol-Version": ProtocolNov2025}},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			resp, out := call07(t, ts.URL+"/mcp", tc.method, tc.params, tc.override)
			if errCode(out) != codeHeaderMismatch {
				t.Fatalf("got HTTP %d, error %+v; want -32020", resp.StatusCode, out.Error)
			}
			if resp.StatusCode != http.StatusBadRequest {
				t.Errorf("HTTP status = %d, want 400", resp.StatusCode)
			}
		})
	}
}

// CAT-223 ac-2: a version this server does not serve -> -32022 with the supported list.
func TestUnsupportedVersionIs32022(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	params := map[string]any{"_meta": statelessMeta("2099-01-01")}
	resp, out := call07(t, ts.URL+"/mcp", "tools/list", params, map[string]string{"Mcp-Protocol-Version": "2099-01-01"})
	if resp.StatusCode == http.StatusOK && errCode(out) != codeUnsupportedVersion {
		t.Fatalf("got %+v, want -32022", out.Error)
	}
	if resp.StatusCode != http.StatusOK && resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("HTTP %d", resp.StatusCode)
	}
	if errCode(out) == codeUnsupportedVersion && !strings.Contains(string(out.Error.Data), ProtocolStateless) {
		t.Errorf("error data does not list the supported versions: %s", out.Error.Data)
	}
}

// CAT-223 ac-2: unknown tool -> -32602, on both protocol eras.
func TestUnknownToolIs32602(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	_, out := call07(t, ts.URL+"/mcp", "tools/call", map[string]any{"name": "no_such_tool", "arguments": map[string]any{}}, nil)
	if errCode(out) != codeInvalidParams {
		t.Errorf("2026-07-28 unknown tool: %+v, want -32602", out.Error)
	}
	legacy := callLegacy(t, ts.URL+"/mcp", "tools/call", map[string]any{"name": "no_such_tool", "arguments": map[string]any{}})
	if errCode(legacy) != codeInvalidParams {
		t.Errorf("2025-11-25 unknown tool: %+v, want -32602", legacy.Error)
	}
}

// Spec M8/M4: resultType "complete" and serverInfo in _meta on every 2026-07-28 result.
func TestEveryStatelessResultCarriesResultTypeAndServerInfo(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for _, method := range []string{"server/discover", "tools/list", "resources/list"} {
		_, out := call07(t, ts.URL+"/mcp", method, nil, nil)
		if out.Error != nil {
			t.Fatalf("%s: %+v", method, out.Error)
		}
		var res struct {
			ResultType string `json:"resultType"`
			Meta       struct {
				ServerInfo *struct {
					Name string `json:"name"`
				} `json:"io.modelcontextprotocol/serverInfo"`
			} `json:"_meta"`
		}
		if err := json.Unmarshal(out.Result, &res); err != nil {
			t.Fatal(err)
		}
		if res.ResultType != "complete" {
			t.Errorf("%s resultType = %q", method, res.ResultType)
		}
		if res.Meta.ServerInfo == nil || res.Meta.ServerInfo.Name != ServerName {
			t.Errorf("%s _meta.serverInfo = %+v", method, res.Meta.ServerInfo)
		}
	}
}

// CAT-223 ac-4 (as decided 2026-10-18): deprecated and undeclared-capability
// methods are -32601; legacy clients still get ping.
func TestDeprecatedAndUndeclaredMethodsAreNotFound(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	refused := map[string]map[string]any{
		"ping":                   nil,
		"logging/setLevel":       {"level": "debug"},
		"prompts/list":           nil,
		"prompts/get":            {"name": "x"},
		"completion/complete":    {"ref": map[string]any{"type": "ref/prompt", "name": "x"}, "argument": map[string]any{"name": "a", "value": "b"}},
		"roots/list":             nil,
		"sampling/createMessage": {"messages": []any{}, "maxTokens": 1},
		"resources/subscribe":    {"uri": "ui://catalyst/lakehouse-explorer"},
	}
	for method, params := range refused {
		_, out := call07(t, ts.URL+"/mcp", method, params, nil)
		if errCode(out) != codeMethodNotFound {
			t.Errorf("2026-07-28 %s -> %+v, want -32601", method, out.Error)
		}
	}
	for _, method := range []string{"logging/setLevel", "prompts/list", "prompts/get", "completion/complete"} {
		if out := callLegacy(t, ts.URL+"/mcp", method, refused[method]); errCode(out) != codeMethodNotFound {
			t.Errorf("2025-11-25 %s -> %+v, want -32601", method, out.Error)
		}
	}
	if out := callLegacy(t, ts.URL+"/mcp", "ping", nil); out.Error != nil {
		t.Errorf("2025-11-25 ping -> %+v, want an empty result", out.Error)
	}
}

// CAT-223 ac-3: subscriptions/listen is acknowledged honoring nothing, then closes.
func TestSubscriptionsListenHonorsNothingAndCloses(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	params := map[string]any{
		"_meta": statelessMeta(ProtocolStateless),
		"notifications": map[string]any{
			"toolsListChanged": true, "resourcesListChanged": true, "promptsListChanged": true,
			"resourceSubscriptions": []string{"ui://catalyst/lakehouse-explorer"},
		},
	}
	raw, _ := json.Marshal(map[string]any{"jsonrpc": "2.0", "id": 11, "method": "subscriptions/listen", "params": params})
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, http.MethodPost, ts.URL+"/mcp", bytes.NewReader(raw))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	req.Header.Set("Mcp-Protocol-Version", ProtocolStateless)
	req.Header.Set("Mcp-Method", "subscriptions/listen")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()

	var messages []map[string]json.RawMessage
	sc := bufio.NewScanner(resp.Body)
	for sc.Scan() {
		line, ok := strings.CutPrefix(sc.Text(), "data:")
		if !ok {
			continue
		}
		var m map[string]json.RawMessage
		if err := json.Unmarshal([]byte(strings.TrimSpace(line)), &m); err != nil {
			t.Fatalf("bad frame %q: %v", line, err)
		}
		messages = append(messages, m)
	}
	if ctx.Err() != nil {
		t.Fatalf("stream did not close within 5s (got %d messages)", len(messages))
	}
	if len(messages) < 2 {
		t.Fatalf("got %d messages, want acknowledgement then result: %v", len(messages), messages)
	}
	var method string
	_ = json.Unmarshal(messages[0]["method"], &method)
	if method != "notifications/subscriptions/acknowledged" {
		t.Fatalf("first message method = %q", method)
	}
	var ack struct {
		Notifications map[string]json.RawMessage `json:"notifications"`
	}
	_ = json.Unmarshal(messages[0]["params"], &ack)
	for key, v := range ack.Notifications {
		if s := string(v); s != "false" && s != "[]" && s != "null" {
			t.Errorf("honored %s = %s, want nothing honored", key, s)
		}
	}
	if _, ok := messages[len(messages)-1]["result"]; !ok {
		t.Fatalf("stream did not end with a result: %v", messages[len(messages)-1])
	}
}
