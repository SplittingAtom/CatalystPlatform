package server

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"
)

type cacheFields struct {
	TTLMs      *int64 `json:"ttlMs"`
	CacheScope string `json:"cacheScope"`
}

func cacheOf(t *testing.T, r rpcResponse) cacheFields {
	t.Helper()
	var c cacheFields
	if err := json.Unmarshal(r.Result, &c); err != nil {
		t.Fatal(err)
	}
	return c
}

// CAT-225 ac-1 (spec M6): list results are cacheable for 5 minutes publicly;
// everything else that carries cache fields is not cacheable.
func TestCacheHints(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for method, want := range map[string]cacheFields{
		"tools/list":      {TTLMs: ptr(300000), CacheScope: "public"},
		"resources/list":  {TTLMs: ptr(300000), CacheScope: "public"},
		"server/discover": {TTLMs: ptr(0), CacheScope: "private"},
	} {
		_, out := call07(t, ts.URL+"/mcp", method, nil, nil)
		got := cacheOf(t, out)
		if got.TTLMs == nil || *got.TTLMs != *want.TTLMs || got.CacheScope != want.CacheScope {
			t.Errorf("%s cache = %v/%q, want %d/%q", method, deref(got.TTLMs), got.CacheScope, *want.TTLMs, want.CacheScope)
		}
	}
}

func ptr(v int64) *int64 { return &v }

func deref(p *int64) any {
	if p == nil {
		return nil
	}
	return *p
}

// CAT-225 ac-4: a body over the limit is refused with 413 before any parsing,
// whether or not Content-Length is declared.
func TestOversizedBodyIs413(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{MaxBodyBytes: 1024})
	big := `{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"pad":"` + strings.Repeat("x", 2048) + `"}}`

	resp, err := http.Post(ts.URL+"/mcp", "application/json", strings.NewReader(big))
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusRequestEntityTooLarge {
		t.Fatalf("declared oversized body = %d, want 413", resp.StatusCode)
	}

	// No Content-Length (chunked): enforced while reading.
	req, _ := http.NewRequest(http.MethodPost, ts.URL+"/mcp", io.NopCloser(bytes.NewReader([]byte(big))))
	req.ContentLength = -1
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	resp, err = http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusRequestEntityTooLarge {
		t.Fatalf("chunked oversized body = %d, want 413", resp.StatusCode)
	}
}

// CAT-225 review (MEDIUM): a JSON-RPC batch would spend one rate-limit token
// for many calls. Batches left the protocol in 2025-06-18 (the oldest
// revision served), so any batch body is refused before authentication.
func TestBatchBodiesAreRefused(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{Authenticate: func(http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
			t.Error("a batch reached authentication")
		})
	}})
	for _, body := range []string{`[{"jsonrpc":"2.0","id":1,"method":"tools/list"}]`, "  \n\t[{}]"} {
		resp, err := http.Post(ts.URL+"/mcp", "application/json", strings.NewReader(body))
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusBadRequest {
			t.Fatalf("batch %q = %d, want 400", body, resp.StatusCode)
		}
	}
}

func TestSingleMessagesStillPassTheBatchCheck(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	_, out := call07(t, ts.URL+"/mcp", "tools/list", nil, nil)
	if out.Error != nil {
		t.Fatalf("single message refused: %+v", out.Error)
	}
}
