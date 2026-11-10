package foundrytools

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
)

func runtimesAppFake(t *testing.T) *fakeCompute {
	t.Helper()
	f := newFakeCompute(t)
	f.replyJSON(t, "/foundry/workspaces", map[string]any{
		"workspaces": []any{
			map[string]any{"ref": "acme", "name": "Acme"},
			map[string]any{"ref": "ml-lab", "name": "ML Lab"},
		},
		"identity": "member",
	})
	f.replyJSON(t, listPath, listFixture())
	return f
}

type openRuntimesOut struct {
	Workspaces   []map[string]any `json:"workspaces"`
	WorkspaceRef string           `json:"workspace_ref"`
	Runtimes     []map[string]any `json:"runtimes"`
	Count        int              `json:"count"`
	Identity     string           `json:"identity"`
}

func callOpenRuntimes(t *testing.T, f *fakeCompute, args map[string]any) (openRuntimesOut, string) {
	t.Helper()
	res, err := call(t, session(t, f), "open_runtimes", args)
	if err != nil || res.IsError {
		t.Fatalf("open_runtimes: %v %s", err, resultText(res))
	}
	var out openRuntimesOut
	structuredOf(t, res, &out)
	return out, resultText(res)
}

// CAT-249: open_runtimes carries the caller's workspaces and the Runtimes of
// the requested workspace, or of the first one when none was given; agents
// stay hidden, as in list_runtimes.
func TestOpenRuntimesDefaultsToTheFirstWorkspace(t *testing.T) {
	f := runtimesAppFake(t)
	out, text := callOpenRuntimes(t, f, map[string]any{})
	if out.WorkspaceRef != "acme" || len(out.Workspaces) != 2 || out.Identity != "member" {
		t.Fatalf("out = %+v", out)
	}
	var ids []string
	for _, rt := range out.Runtimes {
		ids = append(ids, rt["id"].(string))
		if rt["type"] == "agent" {
			t.Errorf("agent Runtime projected: %v", rt)
		}
	}
	if out.Count != len(out.Runtimes) || !slices.Contains(ids, idA) || slices.Contains(ids, idE) || slices.Contains(ids, idC) {
		t.Fatalf("runtimes = %v", ids)
	}
	if !strings.Contains(text, "workspace acme") || !strings.Contains(text, "2 workspace(s)") || !strings.Contains(text, "Foundry Runtimes") {
		t.Errorf("summary = %s", text)
	}
	paths := []string{}
	for _, r := range f.requests() {
		paths = append(paths, r.Path)
	}
	if !slices.Equal(paths, []string{"/foundry/workspaces", listPath}) {
		t.Errorf("upstream paths = %v", paths)
	}
}

func TestOpenRuntimesWithAWorkspaceAndWithNone(t *testing.T) {
	f := runtimesAppFake(t)
	f.replyJSON(t, "/foundry/workspaces/ml-lab/runtimes", []any{})
	out, text := callOpenRuntimes(t, f, map[string]any{"workspace_ref": "ml-lab"})
	if out.WorkspaceRef != "ml-lab" || out.Count != 0 || len(out.Workspaces) != 2 {
		t.Fatalf("out = %+v", out)
	}
	if !strings.Contains(text, "No matching Runtimes in workspace ml-lab") {
		t.Errorf("summary = %s", text)
	}
	if _, err := call(t, session(t, f), "open_runtimes", map[string]any{"workspace_ref": "Not A Slug"}); err == nil || !strings.Contains(err.Error(), "workspace_ref") {
		t.Fatalf("bad workspace_ref: err = %v", err)
	}

	none := newFakeCompute(t)
	none.replyJSON(t, "/foundry/workspaces", map[string]any{"workspaces": []any{}, "identity": "none", "reason": "no Foundry identity"})
	out, text = callOpenRuntimes(t, none, map[string]any{})
	if out.WorkspaceRef != "" || out.Count != 0 || len(out.Workspaces) != 0 {
		t.Fatalf("out = %+v", out)
	}
	if len(none.requests()) != 1 {
		t.Errorf("runtimes were listed without a workspace: %+v", none.requests())
	}
	if !strings.Contains(strings.ToLower(text), "workspace") {
		t.Errorf("summary = %s", text)
	}
}

type readingsOut struct {
	WorkspaceRef string           `json:"workspace_ref"`
	Readings     []map[string]any `json:"readings"`
	Sampled      int              `json:"sampled"`
}

// CAT-249 ac-2: only Runtimes visible in the workspace are sampled; hidden
// agents and other workspaces' ids are reported, never requested; one
// failing sample degrades to its reading's error.
func TestGetRuntimesMetricsGatesOnVisibilityAndDegradesPerRuntime(t *testing.T) {
	f := runtimesAppFake(t)
	f.reply("/runtimes/"+idA+"/metrics", 200, `{"cpu_millicores":12.5,"memory_mib":412.3,"cpus":1.0,"memory_mb":2048,"sampled_at":"2026-11-10T18:00:00Z"}`)
	f.reply("/runtimes/"+idB+"/metrics", 503, `{"detail":"metrics-server timeout"}`)
	f.reply("/runtimes/"+idH+"/metrics", 200, `{"cpu_millicores":"x"}`)
	res, err := call(t, session(t, f), "get_runtimes_metrics", map[string]any{"workspace_ref": "acme",
		"runtime_ids": []string{idA, idB, idC, idE, idH, idA}})
	if err != nil || res.IsError {
		t.Fatalf("get_runtimes_metrics: %v %s", err, resultText(res))
	}
	var out readingsOut
	structuredOf(t, res, &out)
	if out.WorkspaceRef != "acme" || len(out.Readings) != 5 || out.Sampled != 2 {
		t.Fatalf("out = %+v", out)
	}
	byID := map[string]map[string]any{}
	for _, r := range out.Readings {
		byID[r["runtime_id"].(string)] = r
	}
	a := byID[idA]
	if a["status"] != "ready" || a["cpu_millicores"] != 12.5 || a["memory_mib"] != 412.3 || a["cpus"] != 1.0 || a["memory_mb"] != 2048.0 || a["sampled_at"] != "2026-11-10T18:00:00Z" || a["error"] != nil {
		t.Errorf("reading A = %v", a)
	}
	if b := byID[idB]; b["status"] != "stopped" || b["cpu_millicores"] != nil || !strings.Contains(b["error"].(string), "metrics unavailable") || b["cpus"] != 1.0 {
		t.Errorf("reading B = %v (limits should come from the list row)", b)
	}
	for _, hidden := range []string{idC, idE} {
		if r := byID[hidden]; r["status"] != "" || !strings.Contains(r["error"].(string), "not found in workspace acme") {
			t.Errorf("reading %s = %v", hidden, r)
		}
	}
	if h := byID[idH]; h["error"] != nil || h["cpu_millicores"] != nil || h["cpus"] != 1.0 {
		t.Errorf("reading H (garbage sample) = %v", h)
	}
	if out.Readings[0]["runtime_id"] != idA || out.Readings[1]["runtime_id"] != idB {
		t.Errorf("readings not in request order: %v", out.Readings)
	}
	var sampled []string
	for _, r := range f.requests() {
		if strings.HasSuffix(r.Path, "/metrics") {
			sampled = append(sampled, r.Path)
		}
	}
	slices.Sort(sampled)
	if !slices.Equal(sampled, []string{"/runtimes/" + idA + "/metrics", "/runtimes/" + idB + "/metrics", "/runtimes/" + idH + "/metrics"}) {
		t.Errorf("metrics requested for %v", sampled)
	}
	if text := resultText(res); !strings.Contains(text, "Sampled 2 of 5 Runtimes in workspace acme") || !strings.Contains(text, "CPU 12.5 millicores") {
		t.Errorf("summary = %s", text)
	}
	raw, _ := json.Marshal(res.StructuredContent)
	if strings.Contains(string(raw), "sk_live") || strings.Contains(string(raw), "IGNORE") {
		t.Errorf("list row text leaked into readings: %s", raw)
	}
}

func TestGetRuntimesMetricsArgumentRules(t *testing.T) {
	f := runtimesAppFake(t)
	many := make([]string, 25)
	for i := range many {
		many[i] = "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f" + string(rune('a'+i%26)) + "0"
	}
	for name, args := range map[string]map[string]any{
		"no ids":        {"workspace_ref": "acme", "runtime_ids": []string{}},
		"too many":      {"workspace_ref": "acme", "runtime_ids": many},
		"bad id":        {"workspace_ref": "acme", "runtime_ids": []string{"{" + idA + "}"}},
		"bad ref":       {"workspace_ref": "Acme", "runtime_ids": []string{idA}},
		"upper-case id": {"workspace_ref": "acme", "runtime_ids": []string{strings.ToUpper(idA)}},
	} {
		if _, err := call(t, session(t, f), "get_runtimes_metrics", args); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
	if len(f.requests()) != 0 {
		t.Errorf("compute was called for refused arguments: %+v", f.requests())
	}
}
