package tools

import (
	"context"
	"encoding/json"
	"os"
	"slices"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// frozenTool is one entry of testdata/python-tools-list.json: the fields
// spec M17 freezes (name, description, annotations), captured from the live
// Python server on 2026-10-18.
type frozenTool struct {
	Name        string          `json:"name"`
	Description string          `json:"description"`
	Annotations json.RawMessage `json:"annotations"`
}

// specOwnedTools are tools the Go server adds beyond the Python surface.
// Phase C appends the discovery tools and open_lakehouse_explorer; CAT-241
// adds open_lakehouse_picker, CAT-242 open_lake_query, CAT-248 the storage tools,
// the DataFusion engine query_sql_datafusion, and CAT-398 list_event_types.
var specOwnedTools = []string{"list_catalogs", "list_catalog_namespaces", "list_namespace_tables", "preview_table", "open_lakehouse_explorer",
	"open_lakehouse_picker", "open_lake_query", "list_storage_buckets", "open_storage", "query_sql_datafusion", "list_event_types"}

func loadFrozen(t *testing.T) []frozenTool {
	t.Helper()
	raw, err := os.ReadFile("../../testdata/python-tools-list.json")
	if err != nil {
		t.Fatalf("read frozen tools list: %v", err)
	}
	var tools []frozenTool
	if err := json.Unmarshal(raw, &tools); err != nil {
		t.Fatalf("decode frozen tools list: %v", err)
	}
	return tools
}

func listTools(t *testing.T) []*mcp.Tool {
	t.Helper()
	server := mcp.NewServer(&mcp.Implementation{Name: "t", Version: "0"}, nil)
	Register(server, Deps{Proxy: nil, CheckSelect: func(string) error { return nil }})
	st, ct := mcp.NewInMemoryTransports()
	if _, err := server.Connect(context.Background(), st, nil); err != nil {
		t.Fatal(err)
	}
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(), ct, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer cs.Close()
	res, err := cs.ListTools(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	return res.Tools
}

func canonical(t *testing.T, raw []byte) string {
	t.Helper()
	var v any
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatalf("decode %s: %v", raw, err)
	}
	out, _ := json.Marshal(v) // maps marshal with sorted keys
	return string(out)
}

// TestFrozenFieldsMatchPythonServer is the compatibility contract (CAT-220
// ac-1): every Python tool exists with a byte-identical name, description and
// annotation object, and nothing else is listed except spec-owned tools.
func TestFrozenFieldsMatchPythonServer(t *testing.T) {
	frozen := loadFrozen(t)
	got := map[string]*mcp.Tool{}
	for _, tool := range listTools(t) {
		got[tool.Name] = tool
	}
	for _, want := range frozen {
		tool, ok := got[want.Name]
		if !ok {
			t.Errorf("missing tool %q", want.Name)
			continue
		}
		if tool.Description != want.Description {
			t.Errorf("%s: description differs\n got: %q\nwant: %q", want.Name, tool.Description, want.Description)
		}
		ann, err := json.Marshal(tool.Annotations)
		if err != nil {
			t.Fatal(err)
		}
		if g, w := canonical(t, ann), canonical(t, want.Annotations); g != w {
			t.Errorf("%s: annotations differ\n got: %s\nwant: %s", want.Name, g, w)
		}
		delete(got, want.Name)
	}
	for name := range got {
		if !slices.Contains(specOwnedTools, name) {
			t.Errorf("unexpected tool %q (not in the Python surface or specOwnedTools)", name)
		}
	}
	if len(frozen) != 18 {
		t.Fatalf("frozen list has %d tools, want 18", len(frozen))
	}
}

func TestToolsAreListedAlphabeticallyAndStably(t *testing.T) {
	names := func() []string {
		var out []string
		for _, tool := range listTools(t) {
			out = append(out, tool.Name)
		}
		return out
	}
	first := names()
	if !slices.IsSorted(first) {
		t.Fatalf("tools/list not alphabetical: %v", first)
	}
	for range 5 {
		if again := names(); !slices.Equal(first, again) {
			t.Fatalf("order changed between runs:\n%v\n%v", first, again)
		}
	}
}
