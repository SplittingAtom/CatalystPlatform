package foundrytools

import (
	"slices"
	"strings"
	"testing"
)

// WS 79b07e43 ac-2: open_workspace_picker is the only UI-bearing tool; it is
// app-only and points at the Workspace Picker template.
func TestOpenWorkspacePickerIsTheOnlyUITool(t *testing.T) {
	seen := false
	for _, tool := range listTools(t) {
		ui, _ := tool.Meta["ui"].(map[string]any)
		uri, hasUI := ui["resourceUri"]
		if tool.Name != "open_workspace_picker" {
			if hasUI || len(tool.Meta) != 0 {
				t.Errorf("%s carries _meta %v", tool.Name, tool.Meta)
			}
			continue
		}
		seen = true
		if uri != "ui://foundry/workspace-picker" {
			t.Errorf("resourceUri = %v", uri)
		}
		if vis, _ := ui["visibility"].([]any); len(vis) != 1 || vis[0] != "app" {
			t.Errorf("visibility = %v, want [app]", ui["visibility"])
		}
		if _, flat := tool.Meta["ui/resourceUri"]; flat {
			t.Errorf("deprecated flat _meta key emitted: %v", tool.Meta)
		}
		schema, _ := tool.InputSchema.(map[string]any)
		if req, _ := schema["required"].([]any); len(req) != 0 {
			t.Errorf("required inputs: %v", req)
		}
		if tool.OutputSchema == nil || tool.Annotations == nil || !tool.Annotations.ReadOnlyHint {
			t.Errorf("outputSchema/annotations missing: %+v", tool)
		}
	}
	if !seen {
		t.Fatal("open_workspace_picker not registered")
	}
}

// The picker's output is list_workspaces' output from the same one call.
func TestOpenWorkspacePickerReturnsTheWorkspaces(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/foundry/workspaces", map[string]any{
		"workspaces": []any{map[string]any{"ref": "ml-lab", "name": "ML Lab"}, map[string]any{"ref": "acme", "name": "Acme"}},
		"identity":   "member",
	})
	res, err := call(t, session(t, f), "open_workspace_picker", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("open_workspace_picker: %v %s", err, resultText(res))
	}
	var out wsOut
	structuredOf(t, res, &out)
	if want := []string{"acme", "ml-lab"}; out.Count != 2 || out.Identity != "member" || !slices.Equal(refsOf(out), want) {
		t.Fatalf("out = %+v, want %v", out, want)
	}
	if text := resultText(res); !strings.Contains(text, "2 workspace(s). Click an item in the Workspace Picker") {
		t.Errorf("summary = %q", text)
	}
	if reqs := f.requests(); len(reqs) != 1 || reqs[0].Path != "/foundry/workspaces" {
		t.Fatalf("upstream requests = %+v", reqs)
	}
}
