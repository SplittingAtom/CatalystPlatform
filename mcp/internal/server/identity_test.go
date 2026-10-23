package server

import (
	"encoding/json"
	"testing"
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
	if id := CatalystIdentity(); id.Name != ServerName || id.Instructions != Instructions || !id.Apps {
		t.Fatalf("CatalystIdentity() = %+v", id)
	}
}

// Foundry serves tools only: no ui:// templates, no resources capability, no
// MCP Apps extension, on either protocol era.
func TestFoundryIdentityAdvertisesToolsOnly(t *testing.T) {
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
		if _, ok := caps["tools"]; !ok {
			t.Errorf("%s: no tools capability: %v", era, caps)
		}
		for _, absent := range []string{"resources", "extensions", "logging", "prompts", "completions"} {
			if raw, ok := caps[absent]; ok {
				t.Errorf("%s advertises %s: %s", era, absent, raw)
			}
		}
	}
	// No templates are registered, so nothing is listed and no ui:// is readable.
	list := callLegacy(t, ts.URL+"/mcp", "resources/list", nil)
	if list.Error == nil {
		var listed struct {
			Resources []json.RawMessage `json:"resources"`
		}
		_ = json.Unmarshal(list.Result, &listed)
		if len(listed.Resources) != 0 {
			t.Errorf("resources/list = %s, want empty", list.Result)
		}
	}
	read := callLegacy(t, ts.URL+"/mcp", "resources/read", map[string]any{"uri": "ui://catalyst/lakehouse-explorer"})
	if read.Error == nil {
		t.Errorf("resources/read of a catalyst template succeeded on foundry: %s", read.Result)
	}
}
