package foundrytools

import (
	"fmt"
	"net/http"
	"slices"
	"strings"
	"testing"
)

type projectsOut struct {
	WorkspaceRef string           `json:"workspace_ref"`
	Projects     []map[string]any `json:"projects"`
	Count        int              `json:"count"`
	Truncated    bool             `json:"truncated"`
}

func callListProjects(t *testing.T, f *fakeCompute, ref string) (projectsOut, string) {
	t.Helper()
	res, err := call(t, session(t, f), "list_projects", map[string]any{"workspace_ref": ref})
	if err != nil || res.IsError {
		t.Fatalf("list_projects: %v %s", err, resultText(res))
	}
	var out projectsOut
	structuredOf(t, res, &out)
	return out, resultText(res)
}

func projectRefs(out projectsOut) []string {
	refs := []string{}
	for _, p := range out.Projects {
		refs = append(refs, p["ref"].(string))
	}
	return refs
}

// WS 79b07e43 ac-2: the projects route is proxied with the caller's
// credential; rows are projected to the contract's fields, sorted and
// deduplicated; invalid repository names are dropped.
func TestListProjectsShapeSortedAndProjected(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/foundry/workspaces/acme/projects", map[string]any{
		"workspace_ref": "acme",
		"projects": []any{
			map[string]any{"ref": "site", "project_ref": "acme/site", "name": "site", "description": "Marketing\x07 site", "private": false, "updated_at": "2026-10-20T10:00:00Z", "clone_url": "https://git/acme/site.git", "owner": map[string]any{"id": 7}},
			map[string]any{"ref": "Analytics", "project_ref": "acme/Analytics", "name": "Analytics", "private": true},
			map[string]any{"ref": "site", "project_ref": "acme/site", "name": "site"},
			map[string]any{"ref": "bad name", "project_ref": "acme/bad name", "name": "bad name"},
			map[string]any{"ref": "..", "project_ref": "acme/..", "name": ".."},
			map[string]any{"ref": "", "name": "nameless"},
		},
		"count": 6,
	})
	out, text := callListProjects(t, f, "acme")
	if want := []string{"Analytics", "site"}; !slices.Equal(projectRefs(out), want) {
		t.Fatalf("refs = %v, want %v", projectRefs(out), want)
	}
	if out.WorkspaceRef != "acme" || out.Count != 2 || out.Truncated {
		t.Fatalf("envelope = %+v", out)
	}
	site := out.Projects[1]
	if site["project_ref"] != "acme/site" || site["name"] != "site" || site["description"] != "Marketing site" ||
		site["private"] != false || site["updated_at"] != "2026-10-20T10:00:00Z" {
		t.Errorf("site = %v", site)
	}
	if out.Projects[0]["private"] != true {
		t.Errorf("analytics = %v", out.Projects[0])
	}
	for _, p := range out.Projects {
		for _, leaked := range []string{"clone_url", "owner"} {
			if _, ok := p[leaked]; ok {
				t.Errorf("unknown upstream field %s leaked: %v", leaked, p)
			}
		}
	}
	if !strings.Contains(text, "2 Project(s) in workspace acme.") || strings.Contains(text, "clone_url") {
		t.Errorf("summary/text = %q", text)
	}
	reqs := f.requests()
	if len(reqs) != 1 || reqs[0].Method != http.MethodGet || reqs[0].Path != "/foundry/workspaces/acme/projects" || reqs[0].Query != "" {
		t.Fatalf("upstream requests = %+v", reqs)
	}
	if reqs[0].APIKey != testKey && reqs[0].Authorization != "Bearer "+testKey {
		t.Fatalf("caller credential not forwarded: %+v", reqs[0])
	}
}

func TestListProjectsEmptyAndTruncated(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/foundry/workspaces/acme/projects", map[string]any{"workspace_ref": "acme", "projects": []any{}, "count": 0})
	out, text := callListProjects(t, f, "acme")
	if out.Count != 0 || len(out.Projects) != 0 || !strings.Contains(text, "No Projects in workspace acme.") {
		t.Fatalf("empty = %+v %q", out, text)
	}
	many := make([]any, 0, maxListedProjects+5)
	for i := range maxListedProjects + 5 {
		many = append(many, map[string]any{"ref": fmt.Sprintf("r%04d", i)})
	}
	f.replyJSON(t, "/foundry/workspaces/acme/projects", map[string]any{"workspace_ref": "acme", "projects": many})
	out, text = callListProjects(t, f, "acme")
	if out.Count != maxListedProjects || !out.Truncated || !strings.Contains(text, "Only the first 500 are listed.") {
		t.Fatalf("truncated = %d %v %q", out.Count, out.Truncated, text)
	}
}

// Compute's refusals pass through as isError results; bad arguments never
// reach compute.
func TestListProjectsRefusalsAndArguments(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/foundry/workspaces/globex/projects", http.StatusForbidden, `{"detail":"not a member of this Workspace"}`)
	cs := session(t, f)
	res, err := call(t, cs, "list_projects", map[string]any{"workspace_ref": "globex"})
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "not a member of this Workspace") || !strings.Contains(resultText(res), "403") {
		t.Fatalf("403 passthrough: %v %s", err, resultText(res))
	}
	for _, bad := range []string{"", "-acme", "Acme", "a b", strings.Repeat("a", 101)} {
		if _, err := call(t, cs, "list_projects", map[string]any{"workspace_ref": bad}); err == nil || !strings.Contains(err.Error(), "workspace_ref") {
			t.Errorf("workspace_ref %q: err = %v, want -32602 naming workspace_ref", bad, err)
		}
	}
	if n := len(f.requests()); n != 1 {
		t.Fatalf("%d upstream requests, want 1 (bad arguments never go upstream)", n)
	}
	f.reply("/foundry/workspaces/acme/projects", http.StatusOK, `["not","an","object"]`)
	res, _ = call(t, cs, "list_projects", map[string]any{"workspace_ref": "acme"})
	if !res.IsError || !strings.Contains(resultText(res), "unexpected /foundry/workspaces/{ref}/projects response") {
		t.Fatalf("unexpected body: %s", resultText(res))
	}
}
