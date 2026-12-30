package foundrytools

import (
	"net/http"
	"strings"
	"testing"
)

const verID = "7a1b2c3d-0000-4000-8000-00000000abcd"

// gated serves idA's detail (the gate) and returns the session.
func gated(t *testing.T, f *fakeCompute) {
	t.Helper()
	f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
}

// oneCall asserts the gate GET plus exactly one more request and returns it.
func oneCall(t *testing.T, f *fakeCompute, method, path string) upstreamCall {
	t.Helper()
	reqs := f.requests()
	if len(reqs) != 2 || reqs[0].Method != http.MethodGet || reqs[0].Path != detailPath(idA) {
		t.Fatalf("upstream = %+v, want the gate GET then one call", reqs)
	}
	c := reqs[1]
	if c.Method != method || c.Path != path || c.Query != "" {
		t.Fatalf("call = %+v, want %s %s", c, method, path)
	}
	if c.APIKey != testKey && c.Authorization != "Bearer "+testKey {
		t.Fatalf("credential not forwarded: %+v", c)
	}
	return c
}

func nothingBeyondGate(t *testing.T, f *fakeCompute) {
	t.Helper()
	for _, r := range f.requests() {
		if r.Method != http.MethodGet || r.Path != detailPath(idA) {
			t.Fatalf("unexpected upstream call %+v", r)
		}
	}
}

const deployResp = `{"deployed":true,"ref":"main","commit_sha":"abc1234","history":[{"sha":"abc1234","ref":"main","at":"2026-11-07T10:00:00Z"},{"sha":"def5678","ref":"v1","at":"2026-11-06T10:00:00Z","note":"rollback"}]}`

func TestDeployRuntime(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	f.reply("/runtimes/"+idA+"/deploy", 200, deployResp)
	res, err := call(t, mutSession(t, f), "deploy_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "ref": "main"})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := oneCall(t, f, http.MethodPost, "/runtimes/"+idA+"/deploy").Body; b != `{"ref":"main","wait":true}` {
		t.Fatalf("body %s", b)
	}
	var out DeployOutput
	structuredOf(t, res, &out)
	if out.CommitSHA != "abc1234" || out.Ref != "main" || out.RuntimeID != idA || len(out.History) != 2 || out.History[1].Note != "rollback" {
		t.Fatalf("out %+v", out)
	}
	if !strings.Contains(resultText(res), "Deployed main (abc1234) to Runtime "+idA+"; the pod is restarting.") {
		t.Fatalf("summary %s", resultText(res))
	}
}

// Compute answers 202 with the deploy id when it stops holding a waited call.
func TestDeployStillRunning(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	f.reply("/runtimes/"+idA+"/deploy", 202, `{"deploy_id":"d-1","status":"running","step":"install","done":false}`)
	res, err := call(t, mutSession(t, f), "deploy_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "ref": "main"})
	if err != nil || !res.IsError {
		t.Fatalf("want a tool error, got %v %s", err, resultText(res))
	}
	if got := resultText(res); !strings.Contains(got, "still running (deploy d-1, step install)") {
		t.Fatalf("text %s", got)
	}
}

func TestDeployRefRefusals(t *testing.T) {
	for _, ref := range []string{"", "-x", "a b", "a\x07b", strings.Repeat("a", 201)} {
		f := newFakeCompute(t)
		gated(t, f)
		_, err := call(t, mutSession(t, f), "deploy_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "ref": ref})
		if rpcCode(err) != -32602 {
			t.Errorf("ref %q: err = %v, want -32602", ref, err)
		}
		nothingBeyondGate(t, f)
	}
}

func TestListDeploys(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	f.reply("/runtimes/"+idA+"/deploys", 200, `{"deploys":[{"sha":"abc1234","ref":"main","at":"2026-11-07T10:00:00Z"}]}`)
	// Read tool: registered and usable without mutations.
	res, err := call(t, session(t, f), "list_deploys", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	oneCall(t, f, http.MethodGet, "/runtimes/"+idA+"/deploys")
	var out ListDeploysOutput
	structuredOf(t, res, &out)
	if out.Count != 1 || out.Deploys[0].SHA != "abc1234" {
		t.Fatalf("out %+v", out)
	}
}

func TestRollbackRuntime(t *testing.T) {
	for body, args := range map[string]map[string]any{`{"wait":true}`: {}, `{"sha":"def5678","wait":true}`: {"sha": "def5678"}} {
		f := newFakeCompute(t)
		gated(t, f)
		f.reply("/runtimes/"+idA+"/rollback", 200, deployResp)
		args["workspace_ref"], args["runtime_id"] = "acme", idA
		res, err := call(t, mutSession(t, f), "rollback_runtime", args)
		if err != nil || res.IsError {
			t.Fatalf("%v %s", err, resultText(res))
		}
		if b := oneCall(t, f, http.MethodPost, "/runtimes/"+idA+"/rollback").Body; b != body {
			t.Fatalf("body %s, want %s", b, body)
		}
	}
	f := newFakeCompute(t)
	gated(t, f)
	_, err := call(t, mutSession(t, f), "rollback_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "sha": "xyz"})
	if rpcCode(err) != -32602 {
		t.Fatalf("err = %v", err)
	}
	nothingBeyondGate(t, f)
}

func TestDeleteRuntime(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	f.reply("/runtimes/"+idA, 204, ``)
	res, err := call(t, mutSession(t, f), "delete_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "confirm": true})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := oneCall(t, f, http.MethodDelete, "/runtimes/"+idA).Body; b != "" {
		t.Fatalf("body %q", b)
	}
	var out DeleteOutput
	structuredOf(t, res, &out)
	if !out.Deleted || out.Name != "acme-site--dev" || out.RuntimeID != idA {
		t.Fatalf("out %+v", out)
	}
}

func TestDeleteRuntimeNeedsConfirm(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	res, err := call(t, mutSession(t, f), "delete_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || !res.IsError {
		t.Fatalf("want isError, got %v %v", err, res)
	}
	txt := resultText(res)
	for _, want := range []string{"acme-site--dev", "volume", "Nothing was sent", "confirm=true"} {
		if !strings.Contains(txt, want) {
			t.Errorf("refusal lacks %q: %s", want, txt)
		}
	}
	nothingBeyondGate(t, f)
}

func TestUpgradeRuntime(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	f.reply("/runtimes/"+idA+"/upgrade", 200, `{"upgraded":true,"version_id":"`+verID+`","version_number":4,"image":"registry.local/x@sha256:abc","pv_retained":true}`)
	res, err := call(t, mutSession(t, f), "upgrade_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "version_id": verID})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := oneCall(t, f, http.MethodPost, "/runtimes/"+idA+"/upgrade").Body; b != `{"version_id":"`+verID+`"}` {
		t.Fatalf("body %s", b)
	}
	var out UpgradeOutput
	structuredOf(t, res, &out)
	if out.VersionID != verID || out.VersionNumber == nil || *out.VersionNumber != 4 || !out.PVRetained {
		t.Fatalf("out %+v", out)
	}
	if strings.Contains(resultText(res), "registry.local") || strings.Contains(resultText(res), "sha256") {
		t.Fatal("image reference leaked")
	}
}

func TestUpgradeRuntimeDefaultAndBadVersion(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	f.reply("/runtimes/"+idA+"/upgrade", 200, `{"upgraded":true,"version_id":"`+verID+`","version_number":5,"pv_retained":true}`)
	if res, err := call(t, mutSession(t, f), "upgrade_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA}); err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := oneCall(t, f, http.MethodPost, "/runtimes/"+idA+"/upgrade").Body; b != `{}` {
		t.Fatalf("body %s", b)
	}
	f2 := newFakeCompute(t)
	gated(t, f2)
	_, err := call(t, mutSession(t, f2), "upgrade_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "version_id": "nope"})
	if rpcCode(err) != -32602 {
		t.Fatalf("err = %v", err)
	}
	nothingBeyondGate(t, f2)
}

func TestUpdateRuntime(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	resp := detailFixture(idA, "acme/site")
	resp["cpus"], resp["memory_mb"], resp["rolled"] = 2.0, 4096, true
	f.replyJSON(t, "/runtimes/"+idA+"/settings", resp)
	res, err := call(t, mutSession(t, f), "update_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA,
		"cpus": 2, "memory_mb": 4096, "app_port": 8080, "app_command": "uvicorn app:app", "app_health_path": "/healthz"})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	want := `{"app_command":"uvicorn app:app","app_port":8080,"app_health_path":"/healthz","cpus":2,"memory_mb":4096}`
	if b := oneCall(t, f, http.MethodPatch, "/runtimes/"+idA+"/settings").Body; b != want {
		t.Fatalf("body %s, want %s", b, want)
	}
	var out UpdateRuntimeOutput
	structuredOf(t, res, &out)
	if !out.Rolled || out.Runtime.ID != idA || out.Runtime.MemoryMB == nil || *out.Runtime.MemoryMB != 4096 || len(out.Changed) != 5 {
		t.Fatalf("out %+v", out)
	}
	if !strings.Contains(resultText(res), "re-rolled") {
		t.Fatalf("summary %s", resultText(res))
	}
}

func TestUpdateRuntimeOnlyGivenFieldsAndRefusals(t *testing.T) {
	f := newFakeCompute(t)
	gated(t, f)
	f.replyJSON(t, "/runtimes/"+idA+"/settings", detailFixture(idA, "acme/site"))
	if res, err := call(t, mutSession(t, f), "update_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "memory_mb": 512}); err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := oneCall(t, f, http.MethodPatch, "/runtimes/"+idA+"/settings").Body; b != `{"memory_mb":512}` {
		t.Fatalf("body %s", b)
	}
	bad := []map[string]any{{}, {"cpus": 0}, {"cpus": 65}, {"memory_mb": 64}, {"app_port": 0}, {"app_port": 70000},
		{"app_health_path": "healthz"}, {"app_command": strings.Repeat("x", 4001)}}
	for _, extra := range bad {
		f := newFakeCompute(t)
		gated(t, f)
		extra["workspace_ref"], extra["runtime_id"] = "acme", idA
		_, err := call(t, mutSession(t, f), "update_runtime", extra)
		if rpcCode(err) != -32602 {
			t.Errorf("%v: err = %v, want -32602", extra, err)
		}
		nothingBeyondGate(t, f)
	}
}

type p4case struct {
	tool, path string
	args       map[string]any
}

func p4cases() []p4case {
	base := func(extra map[string]any) map[string]any {
		extra["workspace_ref"], extra["runtime_id"] = "acme", idA
		return extra
	}
	return []p4case{
		{"deploy_runtime", "/runtimes/" + idA + "/deploy", base(map[string]any{"ref": "main"})},
		{"rollback_runtime", "/runtimes/" + idA + "/rollback", base(map[string]any{})},
		{"delete_runtime", "/runtimes/" + idA, base(map[string]any{"confirm": true})},
		{"upgrade_runtime", "/runtimes/" + idA + "/upgrade", base(map[string]any{})},
		{"update_runtime", "/runtimes/" + idA + "/settings", base(map[string]any{"cpus": 1})},
		{"list_deploys", "/runtimes/" + idA + "/deploys", base(map[string]any{})},
	}
}

func TestPhase4ComputeRefusalsPassThrough(t *testing.T) {
	for _, c := range p4cases() {
		for status, detail := range map[int]string{403: "not your runtime", 409: "deploys apply to Application Runtimes only"} {
			f := newFakeCompute(t)
			gated(t, f)
			f.reply(c.path, status, `{"detail":"`+detail+`"}`)
			res, err := call(t, mutSession(t, f), c.tool, c.args)
			if err != nil || !res.IsError || !strings.Contains(resultText(res), detail) {
				t.Errorf("%s %d: err=%v res=%v", c.tool, status, err, res)
			}
		}
	}
}

func TestPhase4AgentRuntimeIsNotFound(t *testing.T) {
	agent := detailFixture(idA, "acme/site")
	agent["type"] = "agent"
	for _, c := range p4cases() {
		f := newFakeCompute(t)
		f.replyJSON(t, detailPath(idA), agent)
		res, err := call(t, mutSession(t, f), c.tool, c.args)
		if err != nil || !res.IsError {
			t.Errorf("%s: want isError, got %v %v", c.tool, err, res)
		}
		nothingBeyondGate(t, f)
	}
}

func TestPhase4MutationsAbsentWithoutKillSwitch(t *testing.T) {
	names := map[string]bool{}
	for _, tool := range listToolsWith(t, Deps{LogTailLines: 500, LogMaxBytes: 1 << 18}) {
		names[tool.Name] = true
	}
	for _, m := range []string{"deploy_runtime", "rollback_runtime", "delete_runtime", "upgrade_runtime", "update_runtime"} {
		if names[m] {
			t.Errorf("%s registered without EnableMutations", m)
		}
	}
	if !names["list_deploys"] {
		t.Error("list_deploys must be a read tool")
	}
}
