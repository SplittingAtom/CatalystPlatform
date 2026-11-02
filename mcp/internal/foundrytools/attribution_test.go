package foundrytools

import "testing"

func TestAttributeWorkspace(t *testing.T) {
	cases := []struct {
		name                     string
		workspaceRef, projectRef string
		want                     string
	}{
		{"1 row workspace_ref wins", "ml-lab", "other/repo", "ml-lab"},
		{"1 row workspace_ref is lower-cased", " ML-Lab ", "", "ml-lab"},
		{"2 project_ref org", "", "ml-lab/diabetes-automl", "ml-lab"},
		{"2 project_ref org case-folded", "", "Acme/Site", "acme"},
		{"3 unattributed", "", "", ""},
		{"3 blank project_ref", "  ", "", ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := attributeWorkspace(tc.workspaceRef, tc.projectRef); got != tc.want {
				t.Fatalf("attributeWorkspace(%q,%q) = %q, want %q", tc.workspaceRef, tc.projectRef, got, tc.want)
			}
		})
	}
}

// Agent Runtimes are hidden whatever attribution would have said.
func TestHiddenRuntime(t *testing.T) {
	if !hiddenRuntime(Runtime{Type: "agent", WorkspaceRef: "acme"}) {
		t.Fatal("agent Runtime must be hidden")
	}
	for _, typ := range []string{"development", "application", "model", "", "future"} {
		if hiddenRuntime(Runtime{Type: typ, WorkspaceRef: "acme"}) {
			t.Fatalf("%q Runtime must not be hidden", typ)
		}
	}
}
