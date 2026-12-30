package foundrytools

import (
	"encoding/json"
	"os"
	"slices"
	"testing"
)

// frozenTool is one entry of testdata/foundry-tools-list.json: the fields a
// connected client consents to (name, description, annotations, _meta).
type frozenTool struct {
	Name        string          `json:"name"`
	Description string          `json:"description"`
	Annotations json.RawMessage `json:"annotations"`
	Meta        json.RawMessage `json:"_meta,omitempty"`
}

func loadFrozen(t *testing.T) []frozenTool {
	t.Helper()
	raw, err := os.ReadFile("../../testdata/foundry-tools-list.json")
	if err != nil {
		t.Fatalf("read frozen tools list: %v", err)
	}
	var tools []frozenTool
	if err := json.Unmarshal(raw, &tools); err != nil {
		t.Fatalf("decode frozen tools list: %v", err)
	}
	return tools
}

func canonical(t *testing.T, raw []byte) string {
	t.Helper()
	if len(raw) == 0 || string(raw) == "null" {
		return "null"
	}
	var v any
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatalf("decode %s: %v", raw, err)
	}
	out, _ := json.Marshal(v) // maps marshal with sorted keys
	return string(out)
}

// mutationTools are the Phase 2 (F4) tools: registered only with
// EnableMutations, and the only tools without readOnlyHint.
var mutationTools = map[string]bool{
	"create_project": true, "create_runtime": true, "create_workspace": true, "hibernate_runtime": true, "write_project_files": true, "start_runtime": true, "stop_runtime": true,
	"deploy_runtime": true, "rollback_runtime": true, "delete_runtime": true, "upgrade_runtime": true, "update_runtime": true,
	// The task tools (CAT-393); get_deployment is a read tool.
	"deploy_model": true, "test_model": true, "deploy_app": true, "rollback_deployment": true,
	"share_deployment": true, "release_update": true, "delete_deployment": true,
}

// appTools are the MCP App launch tools: the only tools with a _meta (its
// ui.resourceUri), frozen in the fixture like everything else.
var appTools = map[string]bool{"open_workspace_picker": true, "open_cluster_stats": true, "open_containers": true, "open_runtimes": true,
	"open_application_picker": true, "get_app_icons": true}

// TestFrozenFieldsMatchFixture: the listed tools are exactly the fixture's,
// in its (alphabetical) order, with byte-identical descriptions, the same
// annotation objects and the same _meta (absent except on appTools).
func TestFrozenFieldsMatchFixture(t *testing.T) {
	frozen := loadFrozen(t)
	listed := listTools(t)
	var gotNames, wantNames []string
	for _, tool := range listed {
		gotNames = append(gotNames, tool.Name)
	}
	for _, f := range frozen {
		wantNames = append(wantNames, f.Name)
	}
	if !slices.Equal(gotNames, wantNames) {
		t.Fatalf("tools = %v, fixture = %v", gotNames, wantNames)
	}
	if !slices.IsSorted(wantNames) {
		t.Fatalf("fixture is not alphabetical: %v", wantNames)
	}
	for i, want := range frozen {
		tool := listed[i]
		if tool.Description != want.Description {
			t.Errorf("%s: description differs\n got: %q\nwant: %q", want.Name, tool.Description, want.Description)
		}
		ann, _ := json.Marshal(tool.Annotations)
		if g, w := canonical(t, ann), canonical(t, want.Annotations); g != w {
			t.Errorf("%s: annotations differ\n got: %s\nwant: %s", want.Name, g, w)
		}
		meta, _ := json.Marshal(tool.Meta)
		if g, w := canonical(t, meta), canonical(t, want.Meta); g != w {
			t.Errorf("%s: _meta differs\n got: %s\nwant: %s", want.Name, g, w)
		}
		if (len(tool.Meta) != 0) != appTools[want.Name] {
			t.Errorf("%s: _meta present=%v, want %v (only the MCP App launch tool carries one)", want.Name, len(tool.Meta) != 0, appTools[want.Name])
		}
		if tool.Annotations == nil || tool.Annotations.ReadOnlyHint == mutationTools[want.Name] {
			t.Errorf("%s: readOnlyHint must be %v", want.Name, !mutationTools[want.Name])
		}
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

func TestRegisterReturnsTheListedNames(t *testing.T) {
	var listed []string
	for _, tool := range listTools(t) {
		listed = append(listed, tool.Name)
	}
	got := Register(newBareServer(), Deps{EnableMutations: true})
	slices.Sort(got)
	if !slices.Equal(got, listed) {
		t.Fatalf("Register returned %v, listed %v", got, listed)
	}
}

// TestWriteFrozenFixture regenerates testdata/foundry-tools-list.json from the
// registered tools when FOUNDRY_WRITE_FIXTURE=1. Review the diff: it is the
// consent contract. It is a no-op (skipped) otherwise.
func TestWriteFrozenFixture(t *testing.T) {
	if os.Getenv("FOUNDRY_WRITE_FIXTURE") != "1" {
		t.Skip("set FOUNDRY_WRITE_FIXTURE=1 to regenerate the fixture")
	}
	var out []frozenTool
	for _, tool := range listTools(t) {
		ann, _ := json.Marshal(tool.Annotations)
		f := frozenTool{Name: tool.Name, Description: tool.Description, Annotations: ann}
		if len(tool.Meta) != 0 {
			f.Meta, _ = json.Marshal(tool.Meta)
		}
		out = append(out, f)
	}
	raw, err := json.MarshalIndent(out, "", "  ")
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile("../../testdata/foundry-tools-list.json", append(raw, '\n'), 0o644); err != nil {
		t.Fatal(err)
	}
}

// Mutation descriptions stay short enough to read before consenting.
func TestMutationDescriptionsAreBounded(t *testing.T) {
	const maxDescriptionBytes = 900
	seen := 0
	for _, tool := range listTools(t) {
		if !mutationTools[tool.Name] {
			continue
		}
		seen++
		if n := len(tool.Description); n > maxDescriptionBytes {
			t.Errorf("%s: description is %d bytes, at most %d", tool.Name, n, maxDescriptionBytes)
		}
	}
	if seen != len(mutationTools) {
		t.Fatalf("saw %d mutation tools, want %d", seen, len(mutationTools))
	}
}
