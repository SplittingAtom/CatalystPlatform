package foundrytools

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
)

const (
	lakeKeyID  = "5e6f7a8b-0000-4000-8000-000000000001"
	modelKeyID = "5e6f7a8b-0000-4000-8000-000000000002"
)

// detailFixture is GET /runtimes/{id} (contract §2.1) plus smuggled fields
// a future upstream might add (contract §14 item 2).
func detailFixture(id string, projectRef any) map[string]any {
	return map[string]any{
		"id": id, "slug": "acme-site-dev-x7k2", "name": "acme-site--dev", "description": "dev box\x07",
		"status": "ready", "status_message": "clone https://oauth2:abcd@git.example/acme/site failed", "provision_phase": nil,
		"type": "development", "subdomain": nil, "app_command": "SECRET=x run", "app_port": nil, "app_health_path": nil,
		"access_tier": "workspace", "config_source": nil, "protocol_port": nil, "always_on": false,
		"idle_timeout_minutes": 30, "token_quota_monthly": nil, "agent_state": nil, "agent_exit_code": nil,
		"agent_output": "the agent read pk_live_agentleak", "agent_timeout_seconds": nil, "agent_reaction_id": nil,
		"agent_correlation_id": nil, "agent_started_at": nil, "agent_finished_at": nil,
		"agent_hibernate_on_completion": false, "runtime_id": containerID, "runtime_name": "JupyterLab",
		"runtime_slug": "jupyterlab", "runtime_app_port": 8888, "package_id": nil, "package_name": nil,
		"template_id": nil, "cpus": 1.0, "memory_mb": 2048, "storage_gb": 5,
		"namespace": "catalyst-ws-acme-site-dev-x7k2", "ingress_host": "acme-site-dev-x7k2.foundry.example",
		"workspace_url": "https://acme-site-dev-x7k2.foundry.example", "ssh_nodeport": 30422,
		"project_ref": projectRef, "workspace_ref": nil, "lake_key_id": lakeKeyID,
		"headless_service_account_id": nil, "model_key_id": modelKeyID, "serving_token_id": nil, "locked": false,
		"owner_id": ownerUUID, "owner_name": "Alice Example", "effective_access": "admin",
		"init_progress": map[string]any{"total": 4, "completed": 2, "current": "cloning project"},
		"metrics":       nil, "health": nil, "restart_count": 0, "created_at": "2026-10-20T14:03:11.482913Z",
		"updated_at": "2026-10-20T14:09:02.118Z", "ready_at": "2026-10-20T14:04:20Z",
		"last_started_at": "2026-10-20T14:03:12Z", "last_stopped_at": nil, "terminated_at": nil, "paused_at": nil,
		"access_token_enc": "gAAAAB-enc", "project_git_token": "ghp_smuggled", "annotations": map[string]any{"x": "y"},
	}
}

func healthFixture() map[string]any {
	return map[string]any{
		"health": "crashed", "ready": false, "restart_count": 2,
		"crash_reason": "ran out of memory (OOMKilled) (exit 137)", "exit_code": 137,
		"replicas": 1, "single_replica": true,
		"pre_crash_logs": "boot\nAuthorization: Bearer pk_live_inlogs\nKilled\n",
		"token":          "smuggled", "env": map[string]any{"DB_SECRET": "x"},
	}
}

type getOut struct {
	WorkspaceRef string         `json:"workspace_ref"`
	Runtime      map[string]any `json:"runtime"`
	Health       map[string]any `json:"health"`
	HealthError  string         `json:"health_error"`
}

func getRuntime(t *testing.T, f *fakeCompute, args map[string]any) (getOut, string) {
	t.Helper()
	res, err := call(t, session(t, f), "get_runtime", args)
	if err != nil || res.IsError {
		t.Fatalf("get_runtime: %v %s", err, resultText(res))
	}
	var out getOut
	structuredOf(t, res, &out)
	raw, _ := json.Marshal(res.StructuredContent)
	return out, string(raw) + "\n" + resultText(res)
}

func TestGetRuntimeMergesDetailAndHealth(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
	f.replyJSON(t, "/runtimes/"+idA+"/health", healthFixture())
	out, all := getRuntime(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	r := out.Runtime
	if out.WorkspaceRef != "acme" || r["id"] != idA || r["workspace_ref"] != "acme" || r["project_ref"] != "acme/site" ||
		r["container"] != "JupyterLab" || r["container_slug"] != "jupyterlab" || r["container_id"] != containerID ||
		r["effective_access"] != "admin" || r["status"] != "ready" {
		t.Fatalf("runtime = %v", r)
	}
	if _, has := r["owner_name"]; has {
		t.Errorf("detail route must not expose owner_name: %v", r["owner_name"])
	}
	if strings.Contains(all, "Alice Example") {
		t.Errorf("detail output contains the owner's name")
	}
	for _, key := range []string{"agent_output_bytes", "agent_state", "agent_exit_code", "agent_output"} {
		if _, has := r[key]; has {
			t.Errorf("agent-only field %s projected: %v", key, r[key])
		}
	}
	if strings.Contains(all, "pk_live_agentleak") {
		t.Errorf("agent_output text leaked into the detail output")
	}
	if ip, _ := r["init_progress"].(map[string]any); ip["current"] != "cloning project" || ip["total"] != 4.0 {
		t.Errorf("init_progress = %v", r["init_progress"])
	}
	h := out.Health
	if h["health"] != "crashed" || h["restart_count"] != 2.0 || h["exit_code"] != 137.0 || h["ready"] != false ||
		!strings.Contains(h["crash_reason"].(string), "OOMKilled") || !strings.Contains(h["pre_crash_logs"].(string), "Killed") {
		t.Fatalf("health = %v", h)
	}
	for _, banned := range []string{lakeKeyID, modelKeyID, "lake_key_id", "access_token_enc", "gAAAAB", "ghp_smuggled",
		"project_git_token", "workspace_url", "ingress_host", "foundry.example", "catalyst-ws-", "30422", ownerUUID,
		"app_command", "SECRET=x", "pk_live_", "abcd@", "smuggled", "DB_SECRET", "annotations", "\x07", "replicas"} {
		if strings.Contains(all, banned) {
			t.Errorf("get_runtime output contains %q", banned)
		}
	}
	reqs := f.requests()
	if len(reqs) != 2 || reqs[0].Path != detailPath(idA) || reqs[1].Path != "/runtimes/"+idA+"/health" {
		t.Fatalf("upstream requests = %+v", reqs)
	}
	for _, rq := range reqs {
		if rq.Query != "" {
			t.Fatalf("query %q", rq.Query)
		}
	}
}

func TestGetRuntimeCapsPreCrashLogs(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
	h := healthFixture()
	h["pre_crash_logs"] = strings.Repeat("x", 200<<10) + "\nTHE END"
	f.replyJSON(t, "/runtimes/"+idA+"/health", h)
	out, _ := getRuntime(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	logs := out.Health["pre_crash_logs"].(string)
	if len(logs) > maxPreCrashLogBytes || !strings.HasSuffix(logs, "THE END") || out.Health["pre_crash_logs_truncated"] != true {
		t.Fatalf("len=%d truncated=%v", len(logs), out.Health["pre_crash_logs_truncated"])
	}
}

// The workspace check must answer exactly like the upstream's own 404, so a
// caller cannot tell "exists elsewhere" from "does not exist".
func TestGetRuntimeOutsideTheWorkspaceLooksLikeUpstreamNotFound(t *testing.T) {
	notFound := func() string {
		f := newFakeCompute(t)
		f.reply(detailPath(idA), 404, `{"detail":"Workspace not found"}`)
		res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if err != nil || !res.IsError {
			t.Fatalf("%v %+v", err, res)
		}
		return resultText(res)
	}()
	for name, projectRef := range map[string]any{"other workspace": "other/site", "unattributed": nil, "prefix collision": "acme2/site"} {
		t.Run(name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.replyJSON(t, detailPath(idA), detailFixture(idA, projectRef))
			f.replyJSON(t, "/runtimes/"+idA+"/health", healthFixture())
			res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
			if err != nil || !res.IsError {
				t.Fatalf("%v %+v", err, res)
			}
			if got := resultText(res); got != notFound {
				t.Fatalf("text = %q, want the upstream 404 text %q", got, notFound)
			}
			if res.StructuredContent != nil {
				t.Fatalf("structuredContent leaked: %v", res.StructuredContent)
			}
			for _, rq := range f.requests() {
				if strings.HasSuffix(rq.Path, "/health") {
					t.Fatal("health fetched for a runtime outside the workspace")
				}
			}
		})
	}
	t.Run("upstream returns another id", func(t *testing.T) {
		f := newFakeCompute(t)
		f.replyJSON(t, detailPath(idA), detailFixture(idB, "acme/site"))
		res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if err != nil || !res.IsError || resultText(res) != notFound {
			t.Fatalf("%v %+v", err, res)
		}
	})
}

// An agent Runtime is outside the server's scope even when compute attributes
// it to the workspace: get_runtime reports it as not found and never touches
// its health route (owner decision 2026-10-23).
func TestGetRuntimeHidesAgentRuntimes(t *testing.T) {
	f := newFakeCompute(t)
	d := detailFixture(idE, nil)
	d["type"], d["workspace_ref"], d["name"] = "agent", "acme", "agent--acme--claude--4f110fea"
	d["project_ref"] = "acme/site"
	f.replyJSON(t, detailPath(idE), d)
	f.replyJSON(t, "/runtimes/"+idE+"/health", map[string]any{"health": "ok", "ready": true})
	res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idE})
	if err != nil || !res.IsError {
		t.Fatalf("agent Runtime served: %v %+v", err, res)
	}
	if text := resultText(res); !strings.Contains(text, "not found") {
		t.Fatalf("error text = %q", text)
	}
	for _, r := range f.requests() {
		if strings.HasSuffix(r.Path, "/health") {
			t.Fatalf("health route called for a hidden Runtime: %+v", r)
		}
	}
}

// A null pre_crash_logs is omitted rather than emitted as null.
func TestGetRuntimeOmitsNullPreCrashLogs(t *testing.T) {
	f := newFakeCompute(t)
	d := detailFixture(idA, nil)
	d["project_ref"] = "acme/site"
	f.replyJSON(t, detailPath(idA), d)
	f.replyJSON(t, "/runtimes/"+idA+"/health", map[string]any{"health": "ok", "ready": true, "restart_count": 0,
		"crash_reason": nil, "exit_code": nil, "pre_crash_logs": nil, "replicas": 1, "single_replica": true})
	out, _ := getRuntime(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if out.Runtime["workspace_ref"] != "acme" || out.Health["health"] != "ok" {
		t.Fatalf("out = %+v", out)
	}
	if _, ok := out.Health["pre_crash_logs"]; ok {
		t.Fatalf("null pre_crash_logs emitted: %v", out.Health)
	}
}

func TestGetRuntimePassesUpstreamErrorsThrough(t *testing.T) {
	for status, detail := range map[int]string{403: "Workspaces read access required", 404: "Workspaces feature is not enabled"} {
		f := newFakeCompute(t)
		raw, _ := json.Marshal(map[string]string{"detail": detail})
		f.reply(detailPath(idA), status, string(raw))
		res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if err != nil || !res.IsError {
			t.Fatalf("%d: %v %+v", status, err, res)
		}
		text := resultText(res)
		if !strings.Contains(text, detail) || !strings.Contains(text, `"status_code": `+itoa(status)) {
			t.Fatalf("%d: text = %s", status, text)
		}
	}
}

func itoa(n int) string { b, _ := json.Marshal(n); return string(b) }

// Group-granted readers can read the detail but get 403 on /health
// (contract §2.2): the detail still comes back, with the reason.
func TestGetRuntimeHealthUnavailableDegrades(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
	f.reply("/runtimes/"+idA+"/health", 403, `{"detail":"not your runtime"}`)
	out, _ := getRuntime(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if out.Runtime["id"] != idA || out.Health != nil || !strings.Contains(out.HealthError, "403") ||
		!strings.Contains(out.HealthError, "not your runtime") {
		t.Fatalf("out = %+v", out)
	}
	f.handle("/runtimes/"+idA+"/health", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain")
		w.WriteHeader(500)
		_, _ = w.Write([]byte("Internal Server Error"))
	})
	out, _ = getRuntime(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if out.Health != nil || !strings.Contains(out.HealthError, "500") {
		t.Fatalf("out = %+v", out)
	}
}

func TestGetRuntimeRejectsBadArgumentsBeforeUpstream(t *testing.T) {
	f := newFakeCompute(t)
	cs := session(t, f)
	for _, args := range []map[string]any{
		{"workspace_ref": "acme", "runtime_id": "quota"},
		{"workspace_ref": "acme", "runtime_id": "../../admin"},
		{"workspace_ref": "acme", "runtime_id": strings.ToUpper(idA)},
		{"workspace_ref": "acme", "runtime_id": idA + "/health"},
		{"workspace_ref": "ACME", "runtime_id": idA},
		{"workspace_ref": "acme/site", "runtime_id": idA},
	} {
		if _, err := call(t, cs, "get_runtime", args); !isInvalidParams(err) {
			t.Errorf("%v: err = %v, want InvalidParams", args, err)
		}
	}
	if res, err := call(t, cs, "get_runtime", map[string]any{}); err != nil || !res.IsError {
		t.Errorf("missing arguments: %v %+v", err, res)
	}
	if n := len(f.requests()); n != 0 {
		t.Fatalf("invalid arguments reached the upstream %d times", n)
	}
}

func TestGetRuntimeNonMemberIsForbiddenAndOldRouteUnused(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/foundry/workspaces/ml-lab/runtimes/"+idA, 403, `{"detail":"not a member of this Workspace"}`)
	f.replyJSON(t, "/runtimes/"+idA, detailFixture(idA, "ml-lab/x"))
	res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "ml-lab", "runtime_id": idA})
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "not a member of this Workspace") {
		t.Fatalf("%v %+v", err, res)
	}
	if reqs := f.requests(); len(reqs) != 1 {
		t.Fatalf("requests = %+v", reqs)
	}
}
