package foundrytools

import (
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
		{"id": containerB, "slug": "old-lab", "name": "Old Lab", "status": "ready", "deprecated": true,
			"versions": []map[string]any{
				{"id": "b-1", "version_number": 1, "status": "ready", "deprecated_at": "2026-01-01T00:00:00Z", "created_at": "2025-12-01T00:00:00Z"},
				{"id": "b-2", "version": "v2", "status": "ready", "is_active": true, "created_at": "2026-02-01T00:00:00Z"},
			}},
		{"id": containerC, "slug": "marimo", "name": "Marimo", "status": "building",
			"versions": []map[string]any{
				{"id": "c-1", "version_number": 3, "status": "ready", "deprecated": true},
				{"id": "c-2", "version_number": 4, "status": "building", "is_active": false},
			}},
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

func TestListContainersDeprecatedFiltering(t *testing.T) {
	tests := []struct {
		name      string
		args      map[string]any
		wantIDs   []string
		wantVers  map[string]int // container id -> version count
		wantDepOn bool
	}{
		{"default hides deprecated", map[string]any{"workspace_ref": "acme"}, []string{containerA, containerC}, map[string]int{containerC: 1}, false},
		{"explicit false", map[string]any{"workspace_ref": "acme", "include_deprecated": false}, []string{containerA, containerC}, map[string]int{containerC: 1}, false},
		{"include", map[string]any{"workspace_ref": "acme", "include_deprecated": true}, []string{containerA, containerB, containerC}, map[string]int{containerB: 2, containerC: 2}, true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.replyJSON(t, "/containers", containerRows())
			out, _ := callContainers(t, f, tt.args)
			var ids []string
			for _, c := range out.Containers {
				id, _ := c["id"].(string)
				ids = append(ids, id)
				if want, ok := tt.wantVers[id]; ok {
					vs, _ := c["versions"].([]any)
					if len(vs) != want {
						t.Errorf("%s versions = %v, want %d", id, vs, want)
					}
				}
				if id == containerB && c["deprecated"] != true {
					t.Errorf("deprecated flag missing: %v", c)
				}
			}
			if strings.Join(ids, ",") != strings.Join(tt.wantIDs, ",") || out.Count != len(tt.wantIDs) {
				t.Fatalf("ids = %v, want %v", ids, tt.wantIDs)
			}
		})
	}
}

func TestListContainersVersionFields(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/containers", containerRows())
	out, _ := callContainers(t, f, map[string]any{"workspace_ref": "acme", "include_deprecated": true})
	vs, _ := out.Containers[1]["versions"].([]any)
	v1, _ := vs[0].(map[string]any)
	v2, _ := vs[1].(map[string]any)
	if v1["id"] != "b-1" || v1["version"] != "1" || v1["deprecated"] != true || v1["created_at"] != "2025-12-01T00:00:00Z" {
		t.Errorf("v1 = %v", v1)
	}
	if v2["version"] != "v2" || v2["active"] != true || v2["status"] != "ready" {
		t.Errorf("v2 = %v", v2)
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
	}})
	out, text := callContainers(t, f, map[string]any{"workspace_ref": "acme"})
	if out.Count != 1 {
		t.Fatalf("out = %+v", out)
	}
	allowed := map[string]bool{"id": true, "slug": true, "name": true, "description": true, "status": true, "app_port": true,
		"supported_types": true, "supports_pause": true, "deprecated": true, "versions": true}
	for k := range out.Containers[0] {
		if !allowed[k] {
			t.Errorf("unexpected container key %q", k)
		}
	}
	vs, _ := out.Containers[0]["versions"].([]any)
	v, _ := vs[0].(map[string]any)
	for k := range v {
		switch k {
		case "id", "version", "status", "active", "deprecated", "created_at":
		default:
			t.Errorf("unexpected version key %q", k)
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
