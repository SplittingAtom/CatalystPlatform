package server

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// initializeResult is the subset of an initialize result the identity tests read.
type initializeResult struct {
	ServerInfo struct {
		Name string `json:"name"`
	} `json:"serverInfo"`
	Instructions string                     `json:"instructions"`
	Capabilities map[string]json.RawMessage `json:"capabilities"`
}

func initializeLegacy(t *testing.T, url string) initializeResult {
	t.Helper()
	resp, data := postRPC(t, url, nil, map[string]any{"jsonrpc": "2.0", "id": 1, "method": "initialize",
		"params": map[string]any{"protocolVersion": ProtocolNov2025, "capabilities": map[string]any{},
			"clientInfo": map[string]any{"name": "c", "version": "0"}}})
	out := decodeRPC(t, resp, data)
	if out.Error != nil {
		t.Fatalf("initialize: %+v", out.Error)
	}
	var res initializeResult
	if err := json.Unmarshal(out.Result, &res); err != nil {
		t.Fatal(err)
	}
	return res
}

// catalyst-mcp's wire identity is byte-for-byte what it was before the
// identity became a parameter (the ui extension itself is asserted by
// TestUIExtensionIsAdvertised).
func TestCatalystIdentityIsUnchanged(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{})
	res := initializeLegacy(t, ts.URL+"/mcp")
	if res.ServerInfo.Name != "catalyst" || res.Instructions != Instructions {
		t.Fatalf("catalyst identity = %q / %q", res.ServerInfo.Name, res.Instructions)
	}
	if _, ok := res.Capabilities["resources"]; !ok {
		t.Fatalf("catalyst lost its resources capability: %v", res.Capabilities)
	}
	if id := CatalystIdentity(); id.Name != ServerName || id.Instructions != Instructions || !id.Apps() {
		t.Fatalf("CatalystIdentity() = %+v", id)
	}
}

// Foundry serves its tools plus one MCP App (the Workspace Picker, WS
// 79b07e43): the resources capability and the ui extension are advertised on
// either protocol era, resources/list is exactly its template, and the lake
// templates are not readable here.
func TestFoundryIdentityAdvertisesToolsAndItsOwnApp(t *testing.T) {
	ts := newTestServer(t, HandlerOptions{MCP: NewServer(FoundryIdentity(), "test", discardLogger(), productionTelemetry())})
	res := initializeLegacy(t, ts.URL+"/mcp")
	if res.ServerInfo.Name != "foundry" || res.Instructions != FoundryInstructions {
		t.Fatalf("foundry identity = %q / %q", res.ServerInfo.Name, res.Instructions)
	}
	_, disc := call07(t, ts.URL+"/mcp", "server/discover", nil, nil)
	if disc.Error != nil {
		t.Fatalf("server/discover: %+v", disc.Error)
	}
	var discovered struct {
		Capabilities map[string]json.RawMessage `json:"capabilities"`
		Meta         struct {
			ServerInfo struct {
				Name string `json:"name"`
			} `json:"io.modelcontextprotocol/serverInfo"`
		} `json:"_meta"`
	}
	if err := json.Unmarshal(disc.Result, &discovered); err != nil {
		t.Fatal(err)
	}
	if discovered.Meta.ServerInfo.Name != "foundry" {
		t.Errorf("server/discover _meta.serverInfo.name = %q", discovered.Meta.ServerInfo.Name)
	}
	for era, caps := range map[string]map[string]json.RawMessage{"initialize": res.Capabilities, "server/discover": discovered.Capabilities} {
		for _, present := range []string{"tools", "resources", "extensions"} {
			if _, ok := caps[present]; !ok {
				t.Errorf("%s: no %s capability: %v", era, present, caps)
			}
		}
		if !strings.Contains(string(caps["extensions"]), app.MIMEType) {
			t.Errorf("%s: ui extension = %s", era, caps["extensions"])
		}
		for _, absent := range []string{"logging", "prompts", "completions"} {
			if raw, ok := caps[absent]; ok {
				t.Errorf("%s advertises %s: %s", era, absent, raw)
			}
		}
	}
	list := callLegacy(t, ts.URL+"/mcp", "resources/list", nil)
	if list.Error != nil {
		t.Fatalf("resources/list: %+v", list.Error)
	}
	var listed struct {
		Resources []struct {
			URI string `json:"uri"`
		} `json:"resources"`
	}
	_ = json.Unmarshal(list.Result, &listed)
	wantFoundry := []string{app.ApplicationPickerURI, app.ClusterStatsURI, app.ContainersURI, app.RuntimesURI, app.WorkspacePickerURI} // the SDK lists by URI
	if len(listed.Resources) != len(wantFoundry) {
		t.Errorf("resources/list = %s, want exactly %v", list.Result, wantFoundry)
	} else {
		for i, r := range listed.Resources {
			if r.URI != wantFoundry[i] {
				t.Errorf("resources/list[%d] = %s, want %s", i, r.URI, wantFoundry[i])
			}
		}
	}
	for _, uri := range []string{app.URI, app.PickerURI, app.QueryURI, app.StorageURI} {
		if read := callLegacy(t, ts.URL+"/mcp", "resources/read", map[string]any{"uri": uri}); read.Error == nil {
			t.Errorf("resources/read of %s succeeded on foundry: %s", uri, read.Result)
		}
	}
	if id := FoundryIdentity(); !id.Apps() || len(id.Templates) != 5 {
		t.Errorf("FoundryIdentity() = %+v", id)
	}
}
