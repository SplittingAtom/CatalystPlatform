package server

import (
	"bufio"
	"bytes"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"testing"
)

// rpcResponse is the subset of a JSON-RPC response the tests inspect.
type rpcResponse struct {
	ID     json.RawMessage `json:"id"`
	Result json.RawMessage `json:"result"`
	Error  *struct {
		Code    int             `json:"code"`
		Message string          `json:"message"`
		Data    json.RawMessage `json:"data"`
	} `json:"error"`
}

// postRPC sends one raw JSON-RPC message and returns the HTTP response with
// its body already read. Headers are applied verbatim so tests can model any
// client, including broken ones.
func postRPC(t *testing.T, url string, headers map[string]string, body any) (*http.Response, []byte) {
	t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	req, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(raw))
	if err != nil {
		t.Fatalf("new request: %v", err)
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("post: %v", err)
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatalf("read body: %v", err)
	}
	return resp, data
}

// decodeRPC parses a JSON or single-event SSE response body.
func decodeRPC(t *testing.T, resp *http.Response, data []byte) rpcResponse {
	t.Helper()
	payload := data
	if strings.HasPrefix(resp.Header.Get("Content-Type"), "text/event-stream") {
		payload = nil
		sc := bufio.NewScanner(bytes.NewReader(data))
		sc.Buffer(nil, 4<<20) // the ui:// template is one ~260 KB data line
		for sc.Scan() {
			if line, ok := strings.CutPrefix(sc.Text(), "data:"); ok {
				payload = []byte(strings.TrimSpace(line))
			}
		}
		if err := sc.Err(); err != nil {
			t.Fatalf("scan SSE: %v", err)
		}
	}
	var out rpcResponse
	if err := json.Unmarshal(payload, &out); err != nil {
		t.Fatalf("decode %q: %v", data, err)
	}
	return out
}

// statelessMeta is the per-request _meta a 2026-07-28 client sends.
func statelessMeta(version string) map[string]any {
	return map[string]any{
		"io.modelcontextprotocol/protocolVersion":    version,
		"io.modelcontextprotocol/clientCapabilities": map[string]any{},
		"io.modelcontextprotocol/clientInfo":         map[string]any{"name": "test", "version": "0"},
	}
}

func discardLogger() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }
