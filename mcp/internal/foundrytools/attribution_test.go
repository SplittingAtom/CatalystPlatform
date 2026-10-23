package foundrytools

import "testing"

func TestAttributeWorkspace(t *testing.T) {
	cases := []struct {
		name                                   string
		workspaceRef, projectRef, typ, runtime string
		want                                   string
	}{
		{"1 row workspace_ref wins", "ml-lab", "other/repo", "agent", "agent--x--p--h", "ml-lab"},
		{"1 row workspace_ref is lower-cased", " ML-Lab ", "", "development", "n", "ml-lab"},
		{"2 project_ref org", "", "ml-lab/diabetes-automl", "development", "ml-lab-diabetes--dev", "ml-lab"},
		{"2 project_ref org case-folded", "", "Acme/Site", "application", "x", "acme"},
		{"2 project_ref beats agent name", "", "acme/site", "agent", "agent--other--p--h", "acme"},
		{"3 agent name", "", "", "agent", "agent--foundry-demo--claude-splittingatom-com--4f110fea", "foundry-demo"},
		{"3 agent name with dots", "", "", "agent", "agent--a.b_c--p--h", "a.b_c"},
		{"3 only for agents", "", "", "development", "agent--foundry-demo--p--h", ""},
		{"3 malformed agent name", "", "", "agent", "agent-foundry-demo", ""},
		{"3 upper-case agent name not matched", "", "", "agent", "agent--Foundry--p--h", ""},
		{"4 unattributed dev", "", "", "development", "legacy-dev", ""},
		{"4 blank project_ref", "  ", "", "model", "m", ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := attributeWorkspace(tc.workspaceRef, tc.projectRef, tc.typ, tc.runtime); got != tc.want {
				t.Fatalf("attributeWorkspace(%q,%q,%q,%q) = %q, want %q", tc.workspaceRef, tc.projectRef, tc.typ, tc.runtime, got, tc.want)
			}
		})
	}
}
