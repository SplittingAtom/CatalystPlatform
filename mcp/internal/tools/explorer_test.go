package tools

import (
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// CAT-230 ac-1: the only UI-bearing tool, no required inputs, _meta.ui.resourceUri.
func TestOpenLakehouseExplorerListing(t *testing.T) {
	for _, tool := range listTools(t) {
		if tool.Name != "open_lakehouse_explorer" {
			continue
		}
		ui, _ := tool.Meta["ui"].(map[string]any)
		if ui["resourceUri"] != "ui://catalyst/lakehouse-explorer" {
			t.Fatalf("_meta.ui = %v", tool.Meta)
		}
		if _, flat := tool.Meta["ui/resourceUri"]; flat {
			t.Fatalf("deprecated flat _meta key emitted: %v", tool.Meta)
		}
		if vis, _ := ui["visibility"].([]any); len(vis) != 2 || vis[0] != "model" || vis[1] != "app" {
			t.Fatalf("visibility = %v", ui["visibility"])
		}
		schema, _ := tool.InputSchema.(map[string]any)
		if req, _ := schema["required"].([]any); len(req) != 0 {
			t.Fatalf("required inputs: %v", req)
		}
		if tool.OutputSchema == nil || tool.Annotations == nil || !tool.Annotations.ReadOnlyHint {
			t.Fatalf("outputSchema/annotations missing: %+v", tool)
		}
		return
	}
	t.Fatal("open_lakehouse_explorer not registered")
}

// The UI-bearing tools are exactly the four apps (CAT-230, CAT-241, CAT-242, CAT-248),
// each pointing at its own served template with the agreed visibility.
func TestExactlyTheAppToolsCarryAUIResource(t *testing.T) {
	want := map[string]struct {
		uri        string
		visibility []string
	}{
		"open_lakehouse_explorer": {"ui://catalyst/lakehouse-explorer", []string{"model", "app"}},
		"open_lakehouse_picker":   {"ui://catalyst/lakehouse-picker", []string{"model", "app"}},
		"open_lake_query":         {"ui://catalyst/lake-query", []string{"model", "app"}},
		"open_storage":            {"ui://catalyst/storage", []string{"model", "app"}},
	}
	seen := map[string]bool{}
	for _, tool := range listTools(t) {
		ui, _ := tool.Meta["ui"].(map[string]any)
		uri, ok := ui["resourceUri"]
		if !ok {
			continue
		}
		exp, expected := want[tool.Name]
		if !expected {
			t.Errorf("%s carries a ui resourceUri", tool.Name)
			continue
		}
		seen[tool.Name] = true
		if uri != exp.uri {
			t.Errorf("%s resourceUri = %v, want %s", tool.Name, uri, exp.uri)
		}
		vis, _ := ui["visibility"].([]any)
		if len(vis) != len(exp.visibility) {
			t.Errorf("%s visibility = %v, want %v", tool.Name, vis, exp.visibility)
			continue
		}
		for i, v := range exp.visibility {
			if vis[i] != v {
				t.Errorf("%s visibility = %v, want %v", tool.Name, vis, exp.visibility)
			}
		}
		if _, flat := tool.Meta["ui/resourceUri"]; flat {
			t.Errorf("%s emits the deprecated flat _meta key", tool.Name)
		}
		if tool.OutputSchema == nil || tool.Annotations == nil || !tool.Annotations.ReadOnlyHint {
			t.Errorf("%s: outputSchema/annotations missing", tool.Name)
		}
	}
	for name := range want {
		if !seen[name] {
			t.Errorf("%s not registered with a ui resourceUri", name)
		}
	}
}

// CAT-241: the picker answers exactly like the explorer and shares its cache.
func TestOpenLakehousePickerReturnsCatalogsAndSharesTheNamespacesCall(t *testing.T) {
	api := browseAPI(t)
	cs := session(t, api)
	res, err := call(t, cs, "open_lakehouse_picker", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	var out struct {
		Catalogs []struct {
			Name string `json:"name"`
		} `json:"catalogs"`
		Totals struct{ Catalogs, Namespaces int } `json:"totals"`
	}
	structuredOf(t, res, &out)
	if len(out.Catalogs) != 3 || out.Totals.Catalogs != 3 || out.Totals.Namespaces != 5 {
		t.Fatalf("structured = %+v", out)
	}
	if text := res.Content[0].(*mcp.TextContent).Text; !strings.HasPrefix(text, "3 catalogs, 5 namespaces") {
		t.Fatalf("summary = %q", text)
	}
	if _, err := call(t, cs, "open_lakehouse_explorer", map[string]any{}); err != nil {
		t.Fatal(err)
	}
	if n := api.calls("/namespaces"); n != 1 {
		t.Fatalf("/namespaces called %d times, want 1", n)
	}
}

func TestOpenLakehouseExplorerReturnsCatalogsTotalsAndSummary(t *testing.T) {
	api := browseAPI(t)
	cs := session(t, api)
	res, err := call(t, cs, "open_lakehouse_explorer", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	var out struct {
		Catalogs []struct {
			Name           string `json:"name"`
			NamespaceCount int    `json:"namespace_count"`
		} `json:"catalogs"`
		Totals struct {
			Catalogs   int `json:"catalogs"`
			Namespaces int `json:"namespaces"`
		} `json:"totals"`
	}
	structuredOf(t, res, &out)
	if len(out.Catalogs) != 3 || out.Totals.Catalogs != 3 || out.Totals.Namespaces != 5 {
		t.Fatalf("structured = %+v", out)
	}
	text := res.Content[0].(*mcp.TextContent).Text
	if !strings.HasPrefix(text, "3 catalogs, 5 namespaces") {
		t.Fatalf("summary = %q", text)
	}
	// Opening the Explorer then expanding a catalog shares one /namespaces call.
	if _, err := call(t, cs, "list_catalog_namespaces", map[string]any{"catalog": "mlb"}); err != nil {
		t.Fatal(err)
	}
	if n := api.calls("/namespaces"); n != 1 {
		t.Fatalf("/namespaces called %d times, want 1", n)
	}
}
