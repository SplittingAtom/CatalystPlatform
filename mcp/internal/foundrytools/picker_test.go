package foundrytools

import (
	"slices"
	"strings"
	"testing"
)

// WS 79b07e43 ac-2, extended by CAT-248/249: the UI-bearing tools are exactly
// the five Foundry apps (and the Application Picker's app-only icon tool), each pointing at its own template with the agreed
// visibility; the picker stays app-only, the dashboards are model-visible.
func TestExactlyTheAppToolsCarryAUIResource(t *testing.T) {
	want := map[string]struct {
		uri        string
		visibility []string
	}{
		"open_workspace_picker": {"ui://foundry/workspace-picker", []string{"app"}},
		"open_cluster_stats":    {"ui://foundry/cluster-stats", []string{"model", "app"}},
		"open_containers":       {"ui://foundry/containers", []string{"model", "app"}},
		"open_runtimes":         {"ui://foundry/runtimes", []string{"model", "app"}},
		// CAT-250: the Application Picker's launch tool, plus its app-only
		// icon tool (a _meta.ui with visibility but no template).
		"open_application_picker": {"ui://foundry/application-picker", []string{"model", "app"}},
		"get_app_icons":           {"", []string{"app"}},
	}
	seen := map[string]bool{}
	for _, tool := range listTools(t) {
		ui, _ := tool.Meta["ui"].(map[string]any)
		uri, hasUI := ui["resourceUri"]
		exp, expected := want[tool.Name]
		if !expected {
			if hasUI || len(tool.Meta) != 0 {
				t.Errorf("%s carries _meta %v", tool.Name, tool.Meta)
			}
			continue
		}
		seen[tool.Name] = true
		if (exp.uri == "" && hasUI) || (exp.uri != "" && uri != exp.uri) {
			t.Errorf("%s resourceUri = %v, want %s", tool.Name, uri, exp.uri)
		}
		vis, _ := ui["visibility"].([]any)
		if len(vis) != len(exp.visibility) {
			t.Errorf("%s visibility = %v, want %v", tool.Name, vis, exp.visibility)
		} else {
			for i, v := range exp.visibility {
				if vis[i] != v {
					t.Errorf("%s visibility = %v, want %v", tool.Name, vis, exp.visibility)
				}
			}
		}
		if _, flat := tool.Meta["ui/resourceUri"]; flat {
			t.Errorf("%s emits the deprecated flat _meta key", tool.Name)
		}
		schema, _ := tool.InputSchema.(map[string]any)
		if req, _ := schema["required"].([]any); len(req) != 0 {
			t.Errorf("%s has required inputs: %v", tool.Name, req)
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
