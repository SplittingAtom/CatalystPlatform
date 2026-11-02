package server

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

func inMemory(t *testing.T) *mcp.ClientSession {
	t.Helper()
	srv := NewMCPServer("test", discardLogger())
	st, ct := mcp.NewInMemoryTransports()
	if _, err := srv.Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(), ct, nil)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cs.Close() })
	return cs
}

// CAT-230 ac-2: resources/list is exactly the ui:// template, with static _meta.ui.
func TestResourcesListIsExactlyTheUITemplate(t *testing.T) {
	res, err := inMemory(t).ListResources(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Resources) != 1 {
		t.Fatalf("resources = %+v", res.Resources)
	}
	r := res.Resources[0]
	if r.URI != app.URI || r.MIMEType != app.MIMEType {
		t.Fatalf("resource = %+v", r)
	}
	ui, _ := r.Meta["ui"].(map[string]any)
	if ui["prefersBorder"] != false {
		t.Fatalf("_meta.ui = %v", r.Meta)
	}
	if _, ok := ui["csp"]; ok {
		t.Fatalf("csp must be omitted (host default applies): %v", ui)
	}
	if _, ok := ui["permissions"]; ok {
		t.Fatalf("permissions must be omitted: %v", ui)
	}
}

// CAT-230 ac-3: the read carries the template, the hash of exactly that text,
// and the 1-hour public cache hint.
func TestResourcesReadOfTheTemplate(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	_, out := call07(t, ts.URL+"/mcp", "resources/read", map[string]any{"uri": app.URI}, nil)
	if out.Error != nil {
		t.Fatalf("read: %+v", out.Error)
	}
	var res struct {
		TTLMs      int            `json:"ttlMs"`
		CacheScope string         `json:"cacheScope"`
		Meta       map[string]any `json:"_meta"`
		Contents   []struct {
			URI      string         `json:"uri"`
			MIMEType string         `json:"mimeType"`
			Text     string         `json:"text"`
			Meta     map[string]any `json:"_meta"`
		} `json:"contents"`
	}
	if err := json.Unmarshal(out.Result, &res); err != nil {
		t.Fatal(err)
	}
	if len(res.Contents) != 1 {
		t.Fatalf("contents = %d", len(res.Contents))
	}
	c := res.Contents[0]
	sum := sha256.Sum256([]byte(c.Text))
	want := hex.EncodeToString(sum[:])
	if c.MIMEType != app.MIMEType || c.Text != app.HTML() {
		t.Fatalf("content = %s %.40q", c.MIMEType, c.Text)
	}
	for where, meta := range map[string]map[string]any{"result": res.Meta, "content": c.Meta} {
		if meta["io.splittingatom/contentHash"] != want {
			t.Errorf("%s _meta contentHash = %v, want sha256(text) %s", where, meta["io.splittingatom/contentHash"], want)
		}
	}
	if ui, _ := c.Meta["ui"].(map[string]any); ui["prefersBorder"] != false {
		t.Errorf("content _meta.ui not repeated: %v", c.Meta)
	}
	if res.TTLMs != 3600000 || res.CacheScope != "public" {
		t.Errorf("cache = %d/%s, want 3600000/public", res.TTLMs, res.CacheScope)
	}
}

func TestResourcesReadOfAnythingElseIs32602(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for _, uri := range []string{"file:///etc/passwd", "https://example.com/x", "ui://catalyst/other", "catalyst://tables"} {
		_, out := call07(t, ts.URL+"/mcp", "resources/read", map[string]any{"uri": uri}, nil)
		if errCode(out) != codeInvalidParams {
			t.Errorf("read %s -> %+v, want -32602", uri, out.Error)
		}
	}
}

// CAT-230 ac-4: the ui extension is advertised on both protocol eras.
func TestUIExtensionIsAdvertised(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	_, disc := call07(t, ts.URL+"/mcp", "server/discover", nil, nil)
	resp, data := postRPC(t, ts.URL+"/mcp", nil, map[string]any{"jsonrpc": "2.0", "id": 1, "method": "initialize",
		"params": map[string]any{"protocolVersion": "2025-11-25", "capabilities": map[string]any{}, "clientInfo": map[string]any{"name": "c", "version": "0"}}})
	legacy := decodeRPC(t, resp, data)
	for name, r := range map[string]rpcResponse{"server/discover": disc, "initialize": legacy} {
		var res struct {
			Capabilities struct {
				Extensions map[string]struct {
					MIMETypes []string `json:"mimeTypes"`
				} `json:"extensions"`
			} `json:"capabilities"`
		}
		if err := json.Unmarshal(r.Result, &res); err != nil {
			t.Fatal(err)
		}
		ext, ok := res.Capabilities.Extensions["io.modelcontextprotocol/ui"]
		if !ok || len(ext.MIMETypes) != 1 || ext.MIMETypes[0] != app.MIMEType {
			t.Errorf("%s extensions = %s", name, strings.TrimSpace(string(r.Result)))
		}
	}
}
