package foundrytools

import "testing"

// The expected values are the BFF's own output (services/workspaces/app/
// routes/instances.py: _project_tag at :31-32, the label rule and
// f"{_project_tag(owner, repo)}--{label}" at :200-201), computed with
// Python. The portal's Project page lists a Runtime only when its name starts
// with the tag (instances.py:90-94), so these must not drift.
func TestProjectTagMatchesTheBFF(t *testing.T) {
	for _, tc := range []struct{ owner, repo, want string }{
		{"acme", "site", "acme-site"},
		{"ml-lab", "Diabetes_AutoML", "ml-lab-diabetes-automl"},
		{"a.b", "x..y", "a-b-x-y"},
		{"x_", "-y", "x-y"},
		{"acme", "My.Repo-v2", "acme-my-repo-v2"},
	} {
		if got := projectTag(tc.owner, tc.repo); got != tc.want {
			t.Errorf("projectTag(%q, %q) = %q, want %q", tc.owner, tc.repo, got, tc.want)
		}
	}
}

func TestRuntimeLabelMatchesTheBFF(t *testing.T) {
	for in, want := range map[string]string{
		"dev": "dev", "My Dev Box!": "my-dev-box", "!!!": "dev", "--a--b--": "a--b",
		"dev-": "dev", "Ünïcode box": "n-code-box", "a_b": "a-b", "": "dev",
	} {
		if got := runtimeLabel(in); got != want {
			t.Errorf("runtimeLabel(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestProjectRuntimeName(t *testing.T) {
	if got := projectRuntimeName("acme", "site", "dev"); got != "acme-site--dev" {
		t.Fatalf("got %q", got)
	}
	if got := projectRuntimeName("ml-lab", "Diabetes_AutoML", "My Box"); got != "ml-lab-diabetes-automl--my-box" {
		t.Fatalf("got %q", got)
	}
}

func TestProjectCloneURL(t *testing.T) {
	for base, want := range map[string]string{
		"https://git.atom.splittingatom.io":  "https://git.atom.splittingatom.io/acme/site.git",
		"https://git.atom.splittingatom.io/": "https://git.atom.splittingatom.io/acme/site.git",
		"https://forge.example/git":          "https://forge.example/git/acme/site.git",
	} {
		if got := projectCloneURL(base, "acme", "site"); got != want {
			t.Errorf("projectCloneURL(%q) = %q, want %q", base, got, want)
		}
	}
}
