package foundrytools

import (
	"encoding/json"
	"net/http"
	"slices"
	"strings"
	"testing"
)

// createdFixture is compute's 201 Workspace for a fresh Runtime.
func createdFixture(name, typ string, projectRef any) map[string]any {
	d := detailFixture(idA, projectRef)
	d["name"], d["type"], d["status"] = name, typ, "provisioning"
	return d
}

type createOut struct {
	WorkspaceRef string         `json:"workspace_ref"`
	Runtime      map[string]any `json:"runtime"`
}

// createBody runs create_runtime and returns the single POST /runtimes body.
func createBody(t *testing.T, args map[string]any) (map[string]any, createOut) {
	t.Helper()
	f := newFakeCompute(t)
	f.reply("/runtimes", http.StatusCreated, mustJSON(t, createdFixture("x", "development", "acme/site")))
	res, err := call(t, mutSession(t, f), "create_runtime", args)
	if err != nil || res.IsError {
		t.Fatalf("create_runtime: %v %s", err, resultText(res))
	}
	reqs := f.requests()
	if len(reqs) != 1 || reqs[0].Method != http.MethodPost || reqs[0].Path != "/runtimes" || reqs[0].Query != "" {
		t.Fatalf("upstream = %+v, want exactly one POST /runtimes with no query", reqs)
	}
	if reqs[0].APIKey != testKey && reqs[0].Authorization != "Bearer "+testKey {
		t.Fatalf("caller credential not forwarded: %+v", reqs[0])
	}
	var body map[string]any
	if err := json.Unmarshal([]byte(reqs[0].Body), &body); err != nil {
		t.Fatalf("body %q: %v", reqs[0].Body, err)
	}
	var out createOut
	structuredOf(t, res, &out)
	return body, out
}

func mustJSON(t *testing.T, v any) string {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

func TestCreateRuntimeForAProject(t *testing.T) {
	body, out := createBody(t, map[string]any{
		"workspace_ref": "acme", "name": "My Dev Box", "type": "development", "container_id": containerID,
		"project_ref": "site", "label": "dev", "cpus": 2, "memory_mb": 4096, "storage_gb": 10,
	})
	want := map[string]any{
		"name": "acme-site--dev", "type": "development", "runtime_id": containerID,
		"cpus": 2.0, "memory_mb": 4096.0, "storage_gb": 10.0,
		"project_clone_url": testGitBase + "/acme/site.git",
	}
	if mustJSON(t, body) != mustJSON(t, want) {
		t.Fatalf("body = %s\nwant   %s", mustJSON(t, body), mustJSON(t, want))
	}
	if out.WorkspaceRef != "acme" || out.Runtime["id"] != idA || out.Runtime["status"] != "provisioning" {
		t.Fatalf("output = %+v", out)
	}
	if _, leaked := out.Runtime["lake_key_id"]; leaked {
		t.Fatal("response not projected")
	}
}

func TestCreateRuntimeNamesFromTheNameWithoutALabel(t *testing.T) {
	body, _ := createBody(t, map[string]any{
		"workspace_ref": "ml-lab", "name": "My Dev Box!", "type": "development", "container_id": containerID,
		"project_ref": "Diabetes_AutoML",
	})
	if body["name"] != "ml-lab-diabetes-automl--my-dev-box" {
		t.Fatalf("name = %v", body["name"])
	}
	if body["project_clone_url"] != testGitBase+"/ml-lab/Diabetes_AutoML.git" {
		t.Fatalf("clone url = %v", body["project_clone_url"])
	}
}

func TestCreateRuntimeWithoutAProjectPassesTheNameCleaned(t *testing.T) {
	body, _ := createBody(t, map[string]any{
		"workspace_ref": "acme", "name": "  Scratch\x07 box​ ", "type": "development", "container_id": containerID,
		"label": "ignored",
	})
	if body["name"] != "Scratch box" {
		t.Fatalf("name = %q", body["name"])
	}
	if _, ok := body["project_clone_url"]; ok {
		t.Fatalf("clone url sent without a project: %v", body)
	}
}

func TestCreateApplicationPassesAppFields(t *testing.T) {
	body, _ := createBody(t, map[string]any{
		"workspace_ref": "acme", "name": "web", "type": "application", "container_id": containerID,
		"project_ref": "site", "label": "web", "subdomain": "acme-web", "app_command": "python app.py",
		"app_port": 8080, "app_health_path": "/healthz",
	})
	for k, v := range map[string]any{"type": "application", "subdomain": "acme-web", "app_command": "python app.py",
		"app_port": 8080.0, "app_health_path": "/healthz", "name": "acme-site--web"} {
		if body[k] != v {
			t.Errorf("body[%s] = %v, want %v", k, body[k], v)
		}
	}
}

// Credential-shaped arguments are not part of the schema and never forwarded.
func TestCreateRuntimeNeverForwardsCredentials(t *testing.T) {
	body, _ := createBody(t, map[string]any{
		"workspace_ref": "acme", "name": "dev", "type": "development", "container_id": containerID,
		"project_ref": "site", "project_git_token": "ghp_fromthemodel", "model_pull_token": "pk_live_frommodel",
		"workspace_ref_override": "other", "access_tier": "public", "agent_prompt": "do things", "slug": "x-y",
	})
	raw := mustJSON(t, body)
	for _, bad := range []string{"ghp_fromthemodel", "pk_live_frommodel", "project_git_token", "model_pull_token",
		"access_tier", "agent_prompt", "workspace_ref", "slug"} {
		if strings.Contains(raw, bad) {
			t.Errorf("body forwards %q: %s", bad, raw)
		}
	}
	for _, tool := range listTools(t) {
		if !mutationTools[tool.Name] {
			continue
		}
		schema := mustJSON(t, tool.InputSchema)
		for _, bad := range []string{"token", "password", "secret", "api_key", "access_tier", "agent"} {
			if strings.Contains(strings.ToLower(schema), `"`+bad) {
				t.Errorf("%s input schema mentions %q: %s", tool.Name, bad, schema)
			}
		}
	}
}

func TestCreateRuntimeTypeEnumExcludesAgentAndModel(t *testing.T) {
	for _, tool := range listTools(t) {
		if tool.Name != "create_runtime" {
			continue
		}
		var schema struct {
			Properties map[string]struct {
				Enum []string `json:"enum"`
			} `json:"properties"`
			Required []string `json:"required"`
		}
		if err := json.Unmarshal([]byte(mustJSON(t, tool.InputSchema)), &schema); err != nil {
			t.Fatal(err)
		}
		if got := schema.Properties["type"].Enum; !slices.Equal(got, []string{"development", "application"}) {
			t.Fatalf("type enum = %v", got)
		}
		for _, req := range []string{"workspace_ref", "name", "type", "container_id"} {
			if !slices.Contains(schema.Required, req) {
				t.Errorf("%s not required (%v)", req, schema.Required)
			}
		}
		return
	}
	t.Fatal("create_runtime not listed")
}

func TestCreateRuntimeRejectsBadArgumentsBeforeUpstream(t *testing.T) {
	base := func(over map[string]any) map[string]any {
		args := map[string]any{"workspace_ref": "acme", "name": "dev", "type": "development",
			"container_id": containerID, "project_ref": "site"}
		for k, v := range over {
			if v == nil {
				delete(args, k)
			} else {
				args[k] = v
			}
		}
		return args
	}
	cases := map[string]map[string]any{
		"agent type":           {"type": "agent"},
		"model type":           {"type": "model"},
		"unknown type":         {"type": "batch"},
		"application no repo":  {"type": "application", "project_ref": nil},
		"bad workspace":        {"workspace_ref": "Acme"},
		"bad container":        {"container_id": "jupyterlab"},
		"bad project":          {"project_ref": "acme/site"},
		"bad label":            {"label": "-dev"},
		"long label":           {"label": strings.Repeat("a", 32)},
		"empty name":           {"name": " \x07 "},
		"long name":            {"name": strings.Repeat("n", 201), "project_ref": nil},
		"tag too long":         {"project_ref": strings.Repeat("r", 100), "workspace_ref": strings.Repeat("w", 100)},
		"zero cpus":            {"cpus": 0},
		"too many cpus":        {"cpus": 65},
		"small memory":         {"memory_mb": 64},
		"zero storage":         {"storage_gb": 0},
		"big storage":          {"storage_gb": 1025},
		"zero port":            {"app_port": 0},
		"relative health path": {"app_health_path": "healthz"},
		"bad subdomain":        {"subdomain": "Bad_Sub"},
		"long command":         {"app_command": strings.Repeat("x", 4001)},
	}
	f := newFakeCompute(t)
	cs := mutSession(t, f)
	for name, over := range cases {
		res, err := call(t, cs, "create_runtime", base(over))
		if err == nil && !res.IsError {
			t.Errorf("%s: accepted", name)
		}
	}
	res, err := call(t, cs, "create_runtime", base(map[string]any{"type": "application", "project_ref": nil}))
	if err == nil || !strings.Contains(err.Error(), "project_ref") {
		t.Errorf("application without project_ref: err = %v %v, want a message naming project_ref", err, res)
	}
	if reqs := f.requests(); len(reqs) != 0 {
		t.Fatalf("upstream called for invalid arguments: %+v", reqs)
	}
}

func TestCreateRuntimeUpstreamErrorsPassThroughScrubbed(t *testing.T) {
	for status, detail := range map[int]any{
		400: "Workspace runtime is no longer available",
		403: "Requires contributor access to the workspaces module",
		422: []any{map[string]any{"loc": []any{"body", "cpus"}, "msg": "too large"}},
		429: "Running-instance limit reached (1 of 1). Hibernate or delete one first.",
		500: "Provisioning failed: Forgejo said 401 for X-API-Key pk_live_x",
	} {
		t.Run(itoa(status), func(t *testing.T) {
			f := newFakeCompute(t)
			f.reply("/runtimes", status, mustJSON(t, map[string]any{"detail": detail}))
			res, err := call(t, mutSession(t, f), "create_runtime", map[string]any{
				"workspace_ref": "acme", "name": "dev", "type": "development", "container_id": containerID})
			if err != nil || !res.IsError || res.StructuredContent != nil {
				t.Fatalf("%v %+v", err, res)
			}
			text := resultText(res)
			if !strings.Contains(text, itoa(status)) || strings.Contains(text, "pk_live_x") {
				t.Fatalf("text = %q", text)
			}
			if s, ok := detail.(string); ok && !strings.Contains(s, "pk_live") && !strings.Contains(text, s) {
				t.Fatalf("detail not passed through: %q", text)
			}
			if status == 500 && !strings.Contains(text, "Provisioning failed") {
				t.Fatalf("500 detail lost: %q", text)
			}
		})
	}
}

func TestCreateRuntimeUnexpectedResponse(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/runtimes", http.StatusCreated, `["not","an","object"]`)
	res, err := call(t, mutSession(t, f), "create_runtime", map[string]any{
		"workspace_ref": "acme", "name": "dev", "type": "development", "container_id": containerID})
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "unexpected") {
		t.Fatalf("%v %s", err, resultText(res))
	}
}
