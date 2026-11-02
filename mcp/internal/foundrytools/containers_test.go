package foundrytools

import (
	"encoding/json"
	"strings"
	"testing"
)

const (
	containerA = "a1b2c3d4-0000-4000-8000-00000000c0de"
	containerB = "b1b2c3d4-0000-4000-8000-00000000c0de"
	containerC = "c1b2c3d4-0000-4000-8000-00000000c0de"
)

type containersOut struct {
	WorkspaceRef string           `json:"workspace_ref"`
	Containers   []map[string]any `json:"containers"`
	Count        int              `json:"count"`
}

func callContainers(t *testing.T, f *fakeCompute, args map[string]any) (containersOut, string) {
	t.Helper()
	res, err := call(t, session(t, f), "list_containers", args)
	if err != nil || res.IsError {
		t.Fatalf("list_containers: %v %s", err, resultText(res))
	}
	var out containersOut
	structuredOf(t, res, &out)
	return out, resultText(res)
}

func containerRows() []map[string]any {
	return []map[string]any{
		{"id": containerA, "slug": "jupyterlab", "name": "JupyterLab", "image": "localhost:30500/catalyst/jupyterlab:v8",
			"status": "ready", "app_port": 8888, "supported_types": []string{"development", "application"}, "supports_pause": true},
		{"id": containerC, "slug": "marimo", "name": "Marimo", "description": "Notebooks", "status": "building"},
	}
}

func TestListContainersHappyPath(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/containers", containerRows())
	out, text := callContainers(t, f, map[string]any{"workspace_ref": "acme"})
	if out.WorkspaceRef != "acme" || out.Count != 2 || len(out.Containers) != 2 {
		t.Fatalf("out = %+v", out)
	}
	c := out.Containers[0]
	if c["id"] != containerA || c["slug"] != "jupyterlab" || c["name"] != "JupyterLab" || c["status"] != "ready" ||
		c["app_port"] != 8888.0 || c["supports_pause"] != true {
		t.Fatalf("container = %v", c)
	}
	if types, _ := c["supported_types"].([]any); len(types) != 2 || types[0] != "development" {
		t.Errorf("supported_types = %v", c["supported_types"])
	}
	if _, ok := c["image"]; ok || strings.Contains(text, "localhost:30500") {
		t.Errorf("image reference leaked: %s", text)
	}
	if !strings.Contains(text, "2 Containers") || !strings.Contains(text, "1 ready") {
		t.Errorf("summary = %s", text)
	}
	reqs := f.requests()
	if len(reqs) != 1 || reqs[0].Method != "GET" || reqs[0].Path != "/containers" || reqs[0].Query != "" {
		t.Fatalf("upstream requests = %+v", reqs)
	}
	if rq := reqs[0]; rq.APIKey != testKey && rq.Authorization != "Bearer "+testKey {
		t.Errorf("request does not carry the caller's credential: %+v", rq)
	}
}

func TestListContainersHasNoDeprecationSurface(t *testing.T) {
	for _, tool := range listTools(t) {
		if tool.Name != "list_containers" {
			continue
		}
		raw, _ := json.Marshal(tool.InputSchema)
		if strings.Contains(string(raw), "include_deprecated") {
			t.Errorf("input schema still advertises include_deprecated: %s", raw)
		}
		if strings.Contains(strings.ToLower(tool.Description), "deprecat") || strings.Contains(tool.Description, "version") {
			t.Errorf("description mentions fields the catalog lacks: %s", tool.Description)
		}
	}
	// A body that does carry the optional keys is not projected: the live
	// catalog has no deprecated flag and no versions.
	f := newFakeCompute(t)
	f.replyJSON(t, "/containers", []map[string]any{{"id": containerB, "slug": "old", "name": "Old", "status": "ready",
		"deprecated": true, "versions": []map[string]any{{"id": "b-1", "version_number": 1}}}})
	out, text := callContainers(t, f, map[string]any{"workspace_ref": "acme"})
	if out.Count != 1 {
		t.Fatalf("out = %+v", out)
	}
	for _, k := range []string{"deprecated", "versions"} {
		if _, ok := out.Containers[0][k]; ok {
			t.Errorf("unexpected key %q: %s", k, text)
		}
	}
}

func TestListContainersRedactsHostileBody(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/containers", []map[string]any{{
		"id": containerA, "slug": "hostile", "name": "Hostile\x1b[31m", "status": "ready",
		"dockerfile":        "FROM scratch\nENV SECRET=sk_live_abcdef0123456789",
		"registry_password": "hunter2-registry",
		"registry_auth":     map[string]any{"username": "u", "password": "pw-registry"},
		"build_log":         "kaniko: pushing with token ghp_abcdefghijklmnopqrstuvwxyz0123456789",
		"logs":              "oauth2:supersecret@git",
		"env":               map[string]any{"API_KEY": "env-secret-value"},
		"image":             "registry.internal/x:1",
		"kaniko_job_name":   "kaniko-job-xyz",
		"versions": []map[string]any{{"id": "v1", "version_number": 1, "dockerfile": "FROM leak-dockerfile",
			"logs": "leak-version-logs", "started_by": "someone@example.com", "kaniko_job_name": "kj", "note": "n"}},
		"deprecated": true,
	}})
	out, text := callContainers(t, f, map[string]any{"workspace_ref": "acme"})
	if out.Count != 1 {
		t.Fatalf("out = %+v", out)
	}
	allowed := map[string]bool{"id": true, "slug": true, "name": true, "description": true, "status": true, "app_port": true,
		"supported_types": true, "supports_pause": true}
	for k := range out.Containers[0] {
		if !allowed[k] {
			t.Errorf("unexpected container key %q", k)
		}
	}
	for _, leak := range []string{"FROM scratch", "sk_live_", "hunter2", "pw-registry", "ghp_", "supersecret", "env-secret-value",
		"registry.internal", "kaniko-job", "leak-dockerfile", "leak-version-logs", "someone@example.com", "\x1b"} {
		if strings.Contains(text, leak) {
			t.Errorf("result leaks %q: %s", leak, text)
		}
	}
}

func TestListContainersSkipsMalformedRows(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/containers", 200, `[null, 7, "x", {"name":"no id"}, {"id":"../../admin","name":"bad id"},
		{"id":"`+containerA+`","name":"Good","status":"ready"}]`)
	out, _ := callContainers(t, f, map[string]any{"workspace_ref": "acme"})
	if out.Count != 1 || out.Containers[0]["id"] != containerA {
		t.Fatalf("out = %+v", out)
	}
}

func TestListContainersEmpty(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/containers", 200, `[]`)
	out, text := callContainers(t, f, map[string]any{"workspace_ref": "acme"})
	if out.Count != 0 || len(out.Containers) != 0 || !strings.Contains(text, "No Containers") {
		t.Fatalf("out = %+v %s", out, text)
	}
}

func TestListContainersUnexpectedBodiesDoNotPanic(t *testing.T) {
	for name, body := range map[string]string{"object": `{"containers":[]}`, "null": `null`, "truncated": `[{"id":`,
		"string": `"nope"`, "empty": ``} {
		t.Run(name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.reply("/containers", 200, body)
			res, err := call(t, session(t, f), "list_containers", map[string]any{"workspace_ref": "acme"})
			if err != nil || !res.IsError || !strings.Contains(resultText(res), "unexpected /containers response") {
				t.Fatalf("err = %v res = %+v", err, res)
			}
		})
	}
}

func TestListContainersUpstreamErrorPassesThrough(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/containers", 503, `{"detail":"Workspaces feature is not enabled"}`)
	res, err := call(t, session(t, f), "list_containers", map[string]any{"workspace_ref": "acme"})
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "503") || !strings.Contains(resultText(res), "not enabled") {
		t.Fatalf("err = %v res = %+v", err, res)
	}
}

func TestListContainersInvalidWorkspaceRef(t *testing.T) {
	for _, bad := range []string{"", "Acme", "../x", "a b", "-x"} {
		f := newFakeCompute(t)
		f.replyJSON(t, "/containers", containerRows())
		_, err := call(t, session(t, f), "list_containers", map[string]any{"workspace_ref": bad})
		if !isInvalidParams(err) {
			t.Errorf("workspace_ref %q: err = %v, want InvalidParams", bad, err)
		}
		if n := len(f.requests()); n != 0 {
			t.Errorf("workspace_ref %q reached upstream (%d requests)", bad, n)
		}
	}
}

func TestListContainersAnnotations(t *testing.T) {
	for _, tool := range listTools(t) {
		if tool.Name != "list_containers" && tool.Name != "get_capacity" {
			continue
		}
		a := tool.Annotations
		if a == nil || !a.ReadOnlyHint || !a.IdempotentHint || a.OpenWorldHint == nil || *a.OpenWorldHint ||
			a.DestructiveHint == nil || *a.DestructiveHint {
			t.Errorf("%s annotations = %+v", tool.Name, a)
		}
	}
}
