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

// CAT-230 ac-2 (extended by CAT-241/242): resources/list is exactly the
// ui:// templates, each with static _meta.ui.
func TestResourcesListIsExactlyTheUITemplates(t *testing.T) {
	res, err := inMemory(t).ListResources(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	want := []string{app.QueryURI, app.URI, app.PickerURI, app.StorageURI} // the SDK lists by URI
	if len(res.Resources) != len(want) {
		t.Fatalf("resources = %+v", res.Resources)
	}
	for i, r := range res.Resources {
		if r.URI != want[i] || r.MIMEType != app.MIMEType {
			t.Fatalf("resource %d = %+v, want %s", i, r, want[i])
		}
		ui, _ := r.Meta["ui"].(map[string]any)
		if ui["prefersBorder"] != false {
			t.Fatalf("%s _meta.ui = %v", r.URI, r.Meta)
		}
		if _, ok := ui["csp"]; ok {
			t.Fatalf("%s csp must be omitted (host default applies): %v", r.URI, ui)
		}
		if _, ok := ui["permissions"]; ok {
			t.Fatalf("%s permissions must be omitted: %v", r.URI, ui)
		}
	}
}

// CAT-241/242: every template reads back with its own hash and the cache hint.
func TestResourcesReadOfEveryTemplate(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	for _, tpl := range app.Templates() {
		_, out := call07(t, ts.URL+"/mcp", "resources/read", map[string]any{"uri": tpl.URI}, nil)
		if out.Error != nil {
			t.Fatalf("read %s: %+v", tpl.URI, out.Error)
		}
		var res struct {
			TTLMs    int            `json:"ttlMs"`
			Meta     map[string]any `json:"_meta"`
			Contents []struct {
				URI  string         `json:"uri"`
				Text string         `json:"text"`
				Meta map[string]any `json:"_meta"`
			} `json:"contents"`
		}
		if err := json.Unmarshal(out.Result, &res); err != nil {
			t.Fatal(err)
		}
		if len(res.Contents) != 1 || res.Contents[0].URI != tpl.URI || res.Contents[0].Text != tpl.HTML() {
			t.Fatalf("%s contents = %d", tpl.URI, len(res.Contents))
		}
		if res.Meta["io.splittingatom/contentHash"] != tpl.ContentHash() || res.Contents[0].Meta["io.splittingatom/contentHash"] != tpl.ContentHash() {
			t.Errorf("%s contentHash not the template's", tpl.URI)
		}
		if res.TTLMs != 3600000 {
			t.Errorf("%s ttlMs = %d", tpl.URI, res.TTLMs)
		}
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
	for _, uri := range []string{"file:///etc/passwd", "https://example.com/x", "ui://catalyst/other", "catalyst://tables", app.WorkspacePickerURI} {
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

// WS 79b07e43, extended by CAT-248: the Foundry identity serves exactly its
// own templates (Cluster Stats, Containers, Workspace Picker), reads them back
// content-addressed, and knows nothing of the lake templates.
func TestFoundryIdentityServesOnlyItsOwnTemplates(t *testing.T) {
	srv := NewServer(FoundryIdentity(), "test", discardLogger())
	st, ct := mcp.NewInMemoryTransports()
	if _, err := srv.Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(), ct, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer cs.Close()
	res, err := cs.ListResources(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	wantFoundry := []string{app.ApplicationPickerURI, app.ClusterStatsURI, app.ContainersURI, app.RuntimesURI, app.WorkspacePickerURI} // the SDK lists by URI
	if len(res.Resources) != len(wantFoundry) {
		t.Fatalf("foundry resources = %+v", res.Resources)
	}
	for i, r := range res.Resources {
		if r.URI != wantFoundry[i] || r.MIMEType != app.MIMEType {
			t.Fatalf("foundry resource %d = %+v, want %s", i, r, wantFoundry[i])
		}
	}
	if ext, ok := cs.InitializeResult().Capabilities.Extensions["io.modelcontextprotocol/ui"]; !ok {
		t.Errorf("ui extension not advertised: %v", ext)
	}
	tpl, _ := app.Lookup(app.WorkspacePickerURI)
	read, err := cs.ReadResource(context.Background(), &mcp.ReadResourceParams{URI: app.WorkspacePickerURI})
	if err != nil {
		t.Fatal(err)
	}
	if len(read.Contents) != 1 || read.Contents[0].Text != tpl.HTML() || read.Meta[contentHashKey] != tpl.ContentHash() {
		t.Errorf("read = %d contents, hash %v", len(read.Contents), read.Meta[contentHashKey])
	}
	for _, uri := range []string{app.URI, app.PickerURI, app.QueryURI, "ui://foundry/other"} {
		if _, err := cs.ReadResource(context.Background(), &mcp.ReadResourceParams{URI: uri}); err == nil {
			t.Errorf("foundry served %s", uri)
		}
	}
}
