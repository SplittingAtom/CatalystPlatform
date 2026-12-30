package foundrytools

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
)

// The task tools (CAT-393). The fake plays compute and Model Serving at once.

const (
	modelRoute  = "/workspaces/acme/projects/site/models/churn"
	regID       = "5b1f0c1e-5d4a-4e8b-9c7a-1b2c3d4e5f01"
	deployID    = "5b1f0c1e-5d4a-4e8b-9c7a-1b2c3d4e5f02"
	depID       = "5b1f0c1e-5d4a-4e8b-9c7a-1b2c3d4e5f03"
	verID2      = "5b1f0c1e-5d4a-4e8b-9c7a-1b2c3d4e5f04"
	pythonAppID = "a1b2c3d4-0000-4000-8000-0000000000aa"
)

var (
	modelTarget = map[string]any{"workspace_ref": "acme", "project_ref": "site", "kind": "model", "name": "churn"}
	appTarget   = map[string]any{"workspace_ref": "acme", "project_ref": "site", "kind": "app", "name": "web"}
)

func with(base map[string]any, extra map[string]any) map[string]any {
	out := map[string]any{}
	for k, v := range base {
		out[k] = v
	}
	for k, v := range extra {
		out[k] = v
	}
	return out
}

// byMethod answers one path per HTTP method; a method without an answer is 405.
func (f *fakeCompute) byMethod(path string, answers map[string]string) {
	f.handle(path, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		answer, ok := answers[r.Method]
		if !ok {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		status := 200
		if _, err := fmt.Sscanf(answer, "%d ", &status); err == nil {
			answer = answer[4:]
		}
		w.WriteHeader(status)
		_, _ = io.WriteString(w, answer)
	})
}

// modelJSON is GET .../models/churn: registered, with a deployment unless
// access is "".
func modelJSON(access, authMode, status string) string {
	m := map[string]any{"id": "m-1", "slug": "churn", "workspace": "acme", "project": "site",
		"versions": []any{map[string]any{"id": verID2, "version": 2, "validation_status": "valid"}}}
	if access != "" {
		m["deployment"] = map[string]any{"id": depID, "status": status, "status_message": "", "auth_mode": authMode,
			"access": access, "owner_id": ownerUUID, "active_version_id": verID2, "runtime_id": idG,
			"runtime_url": "http://ws-churn.catalyst-ws-churn.svc.cluster.local:80"}
	}
	raw, _ := json.Marshal(m)
	return string(raw)
}

func registrationJSON(status, failedStep, message string) string {
	raw, _ := json.Marshal(map[string]any{"id": regID, "status": status, "failed_step": nilIfEmpty(failedStep),
		"message": message, "commit": "a3f1c9" + strings.Repeat("0", 34), "model": "churn", "version": 3,
		"in_flight": status == "validating" || status == "deploying", "finished_at": "2026-12-30T10:05:00+00:00"})
	return string(raw)
}

func nilIfEmpty(s string) any {
	if s == "" {
		return nil
	}
	return s
}

// taskAppRow is the application acme/site "web" in the workspace list.
func taskAppRow(tier, status string) map[string]any {
	row := listRow(idB, "acme-site--web", "application", status, "acme/site")
	row["access_tier"], row["subdomain"] = tier, "acme-site-web"
	return row
}

func appList(t *testing.T, f *fakeCompute, rows ...any) {
	t.Helper()
	if rows == nil {
		rows = []any{}
	}
	f.replyJSON(t, listPath, rows)
}

func containersFixture(t *testing.T, f *fakeCompute) {
	t.Helper()
	f.replyJSON(t, "/containers", []any{
		map[string]any{"id": containerID, "slug": "jupyterlab", "name": "JupyterLab", "status": "ready", "supported_types": []string{"development"}},
		map[string]any{"id": pythonAppID, "slug": "python-app", "name": "Python app", "status": "ready", "supported_types": []string{"application"}},
		map[string]any{"id": "a1b2c3d4-0000-4000-8000-0000000000bb", "slug": "node-app", "name": "Node app", "status": "ready", "supported_types": []string{"application"}},
		map[string]any{"id": "a1b2c3d4-0000-4000-8000-0000000000cc", "slug": "rust-app", "name": "Rust app", "status": "building", "supported_types": []string{"application"}},
	})
}

func taskDeps() Deps {
	d := mutationDeps()
	d.AppsBaseDomain = "app.example"
	return d
}

func taskSession(t *testing.T, f *fakeCompute) *mcp.ClientSession {
	t.Helper()
	return sessionWith(t, f, taskDeps())
}

func deployment(t *testing.T, res *mcp.CallToolResult, err error) DeploymentOutput {
	t.Helper()
	if err != nil || res.IsError {
		t.Fatalf("want a result, got %v %s", err, resultText(res))
	}
	var out DeploymentOutput
	structuredOf(t, res, &out)
	return out
}

// failure returns the text of an isError result.
func failure(t *testing.T, res *mcp.CallToolResult, err error) string {
	t.Helper()
	if err != nil || !res.IsError {
		t.Fatalf("want a tool failure, got %v %s", err, resultText(res))
	}
	return resultText(res)
}

func changesOf(f *fakeCompute) []upstreamCall { return postsOf(f) }

func mustContain(t *testing.T, text string, parts ...string) {
	t.Helper()
	for _, p := range parts {
		if !strings.Contains(text, p) {
			t.Errorf("missing %q in:\n%s", p, text)
		}
	}
}

// Nothing a caller is shown may carry an in-cluster address or a credential.
func mustNotLeak(t *testing.T, text string) {
	t.Helper()
	for _, bad := range []string{"svc.cluster.local", "http://compute", "http://serving", "catalyst-ws-", testKey, "sk_live_", "Traceback"} {
		if strings.Contains(text, bad) {
			t.Errorf("leaks %q in:\n%s", bad, text)
		}
	}
}

// ── ac-1: a model and an application from a project and a name ───────────────

func TestDeployModelNeedsOnlyProjectAndName(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 404, `{"detail":"model 'churn' not found"}`)
	f.reply(modelRoute+"/registrations", 202, registrationJSON("validating", "", ""))
	res, err := call(t, taskSession(t, f), "deploy_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn"})
	out := deployment(t, res, err)
	posts := changesOf(f)
	if len(posts) != 1 || posts[0].Method != http.MethodPost || posts[0].Path != modelRoute+"/registrations" {
		t.Fatalf("changes = %+v", posts)
	}
	// Private in the one request that creates the deployment.
	if posts[0].Body != `{"access":"private","path":"models/churn/model.tar.gz"}` {
		t.Fatalf("body %s", posts[0].Body)
	}
	if posts[0].APIKey != testKey && posts[0].Authorization != "Bearer "+testKey {
		t.Fatalf("the caller's credential was not forwarded to Model Serving: %+v", posts[0])
	}
	op := out.Operation
	if out.State != stateDeploying || out.Access != "private" || out.Shared || op == nil || op.ID != regID ||
		op.Done || op.Status != "running" || op.Step != "validating" || op.Version != "v3" {
		t.Fatalf("out %+v op %+v", out, op)
	}
	mustContain(t, out.Next, "get_deployment", "kind=model", "name=churn", "operation_id="+regID, "operation.done")
	mustContain(t, resultText(res), "Started the deploy of Model churn in acme/site", "It is not finished")
}

func TestDeployModelPassesTheOptionalSource(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("private", "api_key", "healthy"))
	f.reply(modelRoute+"/registrations", 202, registrationJSON("validating", "", ""))
	res, err := call(t, taskSession(t, f), "deploy_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn",
		"path": "models/churn/booster.ubj", "ref": "v1.2", "resource_profile": "medium", "signature": `{"inputs":"[]"}`})
	out := deployment(t, res, err)
	want := `{"access":"private","path":"models/churn/booster.ubj","ref":"v1.2","resource_profile":"medium","signature":"{\"inputs\":\"[]\"}"}`
	if got := changesOf(f)[0].Body; got != want {
		t.Fatalf("body %s", got)
	}
	// An existing private model: what serves now is reported while the new version starts.
	if !out.Exists || out.Serving != "v2" || out.URL != "https://serve.example/acme/site/churn" || out.EndpointPath != "/acme/site/churn" {
		t.Fatalf("out %+v", out)
	}
}

func TestDeployAppNeedsOnlyProjectAndName(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f)
	containersFixture(t, f)
	created := taskAppRow("private", "provisioning")
	f.byMethod("/runtimes", map[string]string{http.MethodPost: "201 " + mustJSON(t, created)})
	res, err := call(t, taskSession(t, f), "deploy_app", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"})
	out := deployment(t, res, err)
	posts := changesOf(f)
	if len(posts) != 1 || posts[0].Path != "/runtimes" {
		t.Fatalf("changes = %+v", posts)
	}
	var body map[string]any
	if err := json.Unmarshal([]byte(posts[0].Body), &body); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{"name": "acme-site--web", "type": "application", "runtime_id": pythonAppID,
		"project_clone_url": testGitBase + "/acme/site.git", "subdomain": "acme-site-web", "access_tier": "private"}
	if !mapsEqual(body, want) {
		t.Fatalf("create body = %v, want %v", body, want)
	}
	if !out.Exists || out.State != stateDeploying || out.Access != "private" || out.Shared || out.RuntimeID != idB ||
		out.URL != "https://acme-site-web.app.example" || out.Operation.Action != "create" || out.Operation.Done {
		t.Fatalf("out %+v op %+v", out, out.Operation)
	}
	mustContain(t, out.Next, "get_deployment", "kind=app", "name=web")
}

func TestTaskToolsNeverRequireAnInfrastructureIdentifier(t *testing.T) {
	names := []string{"deploy_model", "test_model", "deploy_app", "get_deployment", "rollback_deployment", "share_deployment", "release_update", "delete_deployment"}
	seen := 0
	for _, tool := range listToolsWith(t, taskDeps()) {
		if !slices.Contains(names, tool.Name) {
			continue
		}
		seen++
		raw, _ := json.Marshal(tool.InputSchema)
		var schema struct {
			Required   []string                   `json:"required"`
			Properties map[string]json.RawMessage `json:"properties"`
		}
		if err := json.Unmarshal(raw, &schema); err != nil {
			t.Fatal(err)
		}
		for _, need := range []string{"workspace_ref", "project_ref", "name"} {
			if !slices.Contains(schema.Required, need) {
				t.Errorf("%s: %s must be required (schema %s)", tool.Name, need, raw)
			}
		}
		for _, banned := range []string{"runtime_id", "container_id", "app_port", "port"} {
			if _, has := schema.Properties[banned]; has {
				t.Errorf("%s takes %s", tool.Name, banned)
			}
		}
		for _, optional := range []string{"subdomain", "container", "path", "ref", "operation_id"} {
			if slices.Contains(schema.Required, optional) {
				t.Errorf("%s requires %s", tool.Name, optional)
			}
		}
	}
	if seen != len(names) {
		t.Fatalf("saw %d task tools, want %d", seen, len(names))
	}
}

func TestDeployAppUpdatesAPrivateApplication(t *testing.T) {
	for ref, want := range map[string]string{"": `{"ref":"main"}`, "v2": `{"ref":"v2"}`} {
		f := newFakeCompute(t)
		appList(t, f, taskAppRow("private", "ready"))
		f.reply("/runtimes/"+idB+"/deploy", 202, `{"deploy_id":"`+deployID+`","kind":"deploy","status":"queued","step":"queued","done":false}`)
		args := map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"}
		if ref != "" {
			args["ref"] = ref
		}
		res, err := call(t, taskSession(t, f), "deploy_app", args)
		out := deployment(t, res, err)
		posts := changesOf(f)
		if len(posts) != 1 || posts[0].Path != "/runtimes/"+idB+"/deploy" || posts[0].Body != want {
			t.Fatalf("changes = %+v, want body %s (never \"wait\": the call must not block)", posts, want)
		}
		if out.Operation.ID != deployID || out.Operation.Done || out.State != stateDeploying {
			t.Fatalf("out %+v op %+v", out, out.Operation)
		}
		mustContain(t, out.Next, "operation_id="+deployID, "keeps serving")
	}
}

// CAT-415: an application whose first start failed takes the fix like any
// other deploy; nothing is deleted, created or started on the way.
func TestDeployAppFixesAFailedFirstStart(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("private", "error"))
	f.reply("/runtimes/"+idB+"/deploys", 200, `{"deploys":[],"latest":null}`)
	f.reply("/runtimes/"+idB+"/deploy", 202, `{"deploy_id":"`+deployID+`","kind":"deploy","status":"queued","step":"queued","done":false}`)
	s := taskSession(t, f)
	res, err := call(t, s, "get_deployment", appTarget)
	out := deployment(t, res, err)
	if out.State != stateFailed || out.Operation.Action != "create" || out.Operation.Status != "failed" {
		t.Fatalf("out %+v op %+v", out, out.Operation)
	}
	mustContain(t, out.Next, "push the fix", "deploy_app again")
	res, err = call(t, s, "deploy_app", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"})
	out = deployment(t, res, err)
	posts := changesOf(f)
	if len(posts) != 1 || posts[0].Path != "/runtimes/"+idB+"/deploy" || out.Operation.ID != deployID {
		t.Fatalf("changes = %+v, out %+v", posts, out)
	}
	if strings.Contains(out.Next, "keeps serving") {
		t.Fatalf("nothing is serving, yet next says so: %s", out.Next)
	}
}

// ── ac-2: the private tools refuse a shared target and name release_update ──

func TestPrivateToolsRefuseASharedModel(t *testing.T) {
	for name, model := range map[string]string{
		"workspace": modelJSON("workspace", "api_key", "healthy"),
		"public":    modelJSON("workspace", "public", "healthy"),
		// Unknown is not private: when in doubt, the tool that asks is the one to use.
		"no access recorded": strings.Replace(modelJSON("private", "api_key", "healthy"), `"access":"private"`, `"access":null`, 1),
	} {
		for tool, args := range map[string]map[string]any{
			"deploy_model":        {"workspace_ref": "acme", "project_ref": "site", "name": "churn"},
			"rollback_deployment": modelTarget,
		} {
			t.Run(name+"/"+tool, func(t *testing.T) {
				f := newFakeCompute(t)
				f.reply(modelRoute, 200, model)
				res, err := call(t, taskSession(t, f), tool, args)
				text := failure(t, res, err)
				mustContain(t, text, "is shared", "release_update", "Nothing was sent", "Model churn in acme/site")
				if n := len(changesOf(f)); n != 0 {
					t.Fatalf("%d change(s) sent to a shared model", n)
				}
			})
		}
	}
}

func TestPrivateToolsRefuseASharedApplication(t *testing.T) {
	for _, tier := range []string{"workspace", "authenticated", "public", ""} {
		for tool, args := range map[string]map[string]any{
			"deploy_app":          {"workspace_ref": "acme", "project_ref": "site", "name": "web", "ref": "main"},
			"rollback_deployment": appTarget,
		} {
			t.Run(tier+"/"+tool, func(t *testing.T) {
				f := newFakeCompute(t)
				row := taskAppRow(tier, "ready")
				if tier == "" {
					row["access_tier"] = nil
				}
				appList(t, f, row)
				res, err := call(t, taskSession(t, f), tool, args)
				mustContain(t, failure(t, res, err), "is shared", "release_update", "Nothing was sent", "Application web in acme/site")
				if n := len(changesOf(f)); n != 0 {
					t.Fatalf("%d change(s) sent to a shared application", n)
				}
			})
		}
	}
}

func TestReleaseUpdateDeploysToASharedTarget(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("workspace", "api_key", "healthy"))
	f.reply(modelRoute+"/registrations", 202, registrationJSON("validating", "", ""))
	res, err := call(t, taskSession(t, f), "release_update", with(modelTarget, map[string]any{"ref": "main"}))
	out := deployment(t, res, err)
	// "workspace" is sent so that serving refuses if it was made private meanwhile.
	if got := changesOf(f)[0].Body; got != `{"access":"workspace","path":"models/churn/model.tar.gz","ref":"main"}` {
		t.Fatalf("body %s", got)
	}
	if !out.Shared || out.Access != "workspace" || out.Operation.ID != regID {
		t.Fatalf("out %+v", out)
	}

	// A public model is shared too; serving calls its access "public", so none is pinned.
	f = newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("workspace", "public", "healthy"))
	f.reply(modelRoute+"/registrations", 202, registrationJSON("validating", "", ""))
	res, err = call(t, taskSession(t, f), "release_update", modelTarget)
	if out = deployment(t, res, err); out.Access != "public" || !out.Shared {
		t.Fatalf("out %+v", out)
	}
	if got := changesOf(f)[0].Body; got != `{"path":"models/churn/model.tar.gz"}` {
		t.Fatalf("body %s", got)
	}

	f = newFakeCompute(t)
	appList(t, f, taskAppRow("workspace", "ready"))
	f.reply("/runtimes/"+idB+"/rollback", 202, `{"deploy_id":"`+deployID+`","kind":"rollback","status":"queued","step":"queued","done":false}`)
	res, err = call(t, taskSession(t, f), "release_update", with(appTarget, map[string]any{"action": "rollback", "sha": "def5678"}))
	out = deployment(t, res, err)
	if p := changesOf(f); len(p) != 1 || p[0].Path != "/runtimes/"+idB+"/rollback" || p[0].Body != `{"sha":"def5678"}` {
		t.Fatalf("changes %+v", p)
	}
	if out.Operation.Action != "rollback" || out.Operation.ID != deployID {
		t.Fatalf("op %+v", out.Operation)
	}
}

func TestReleaseUpdateRefusesPrivateAndMissingTargets(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("private", "api_key", "healthy"))
	res, err := call(t, taskSession(t, f), "release_update", modelTarget)
	mustContain(t, failure(t, res, err), "is private", "deploy_model", "Nothing was sent")

	appList(t, f, taskAppRow("private", "ready"))
	res, err = call(t, taskSession(t, f), "release_update", with(appTarget, map[string]any{"action": "rollback"}))
	mustContain(t, failure(t, res, err), "is private", "rollback_deployment")

	appList(t, f)
	res, err = call(t, taskSession(t, f), "release_update", appTarget)
	mustContain(t, failure(t, res, err), "is not deployed", "deploy_app")
	if n := len(changesOf(f)); n != 0 {
		t.Fatalf("%d change(s) sent", n)
	}
}

func TestRollbackOfPrivateTargets(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("private", "api_key", "healthy"))
	f.reply(modelRoute+"/deployment/rollback", 202, `{"id":"`+depID+`","status":"promoting"}`)
	res, err := call(t, taskSession(t, f), "rollback_deployment", with(modelTarget, map[string]any{"version": 1}))
	out := deployment(t, res, err)
	if p := changesOf(f); len(p) != 1 || p[0].Body != `{"version":1}` {
		t.Fatalf("changes %+v", p)
	}
	if out.Operation.Action != "rollback" || out.Operation.Version != "v1" || out.State != stateDeploying {
		t.Fatalf("out %+v op %+v", out, out.Operation)
	}

	f = newFakeCompute(t)
	appList(t, f, taskAppRow("private", "ready"))
	f.reply("/runtimes/"+idB+"/rollback", 202, `{"deploy_id":"`+deployID+`","kind":"rollback","status":"queued","step":"queued"}`)
	res, err = call(t, taskSession(t, f), "rollback_deployment", appTarget)
	deployment(t, res, err)
	if p := changesOf(f); len(p) != 1 || p[0].Body != `{}` {
		t.Fatalf("changes %+v", p)
	}
}

// ── ac-3: annotations ─────────────────────────────────────────────────────────

func TestTaskToolAnnotations(t *testing.T) {
	// destructive: the three tools that need the person's approval.
	want := map[string][2]bool{ // {readOnly, destructive}
		"get_deployment": {true, false}, "deploy_model": {false, false}, "test_model": {false, false},
		"deploy_app": {false, false}, "rollback_deployment": {false, false},
		"share_deployment": {false, true}, "release_update": {false, true}, "delete_deployment": {false, true},
	}
	seen := 0
	for _, tool := range listToolsWith(t, taskDeps()) {
		w, ok := want[tool.Name]
		if !ok {
			continue
		}
		seen++
		a := tool.Annotations
		if a == nil || a.DestructiveHint == nil || a.OpenWorldHint == nil {
			t.Fatalf("%s: every hint must be explicit, got %+v", tool.Name, a)
		}
		if a.ReadOnlyHint != w[0] || *a.DestructiveHint != w[1] || *a.OpenWorldHint {
			t.Errorf("%s: readOnly=%v destructive=%v openWorld=%v, want readOnly=%v destructive=%v openWorld=false",
				tool.Name, a.ReadOnlyHint, *a.DestructiveHint, *a.OpenWorldHint, w[0], w[1])
		}
	}
	if seen != len(want) {
		t.Fatalf("saw %d task tools, want %d", seen, len(want))
	}
	// Every Foundry tool carries annotations: Kaiju treats one without as destructive.
	for _, tool := range listToolsWith(t, taskDeps()) {
		if tool.Annotations == nil || tool.Annotations.DestructiveHint == nil {
			t.Errorf("%s has no annotations", tool.Name)
		}
	}
}

func TestGetDeploymentStaysWithMutationsDisabled(t *testing.T) {
	var names []string
	for _, tool := range listToolsWith(t, Deps{EnableMutations: false}) {
		names = append(names, tool.Name)
	}
	if !slices.Contains(names, "get_deployment") || slices.Contains(names, "deploy_model") || slices.Contains(names, "test_model") {
		t.Fatalf("tools with mutations disabled = %v", names)
	}
}

// ── ac-4: a failure says what to fix ─────────────────────────────────────────

func TestGetDeploymentReportsAFailedValidation(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("", "", ""))
	f.reply(modelRoute+"/registrations/"+regID, 200, registrationJSON("failed", "validating",
		"The model has no signature. Save it with mlflow.xgboost.save_model(model, path, signature=signature)."))
	res, err := call(t, session(t, f), "get_deployment", with(modelTarget, map[string]any{"operation_id": regID}))
	out := deployment(t, res, err)
	op := out.Operation
	if out.Exists || out.State != stateNone || op == nil || !op.Done || op.Status != "failed" || op.Step != "validating" ||
		!strings.Contains(op.Reason, "no signature") {
		t.Fatalf("out %+v op %+v", out, op)
	}
	mustContain(t, resultText(res), "Reason: The model has no signature", "deploy_model again")
}

func TestGetDeploymentReportsAFailedInstallWithItsLog(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("private", "ready"))
	f.reply("/runtimes/"+idB+"/health", 200, `{"health":"ok","ready":true}`)
	f.replyJSON(t, "/runtimes/"+idB+"/deploys", map[string]any{
		"deploys": []any{map[string]any{"sha": "abc1234", "ref": "main", "at": "2026-12-30T09:00:00Z"}},
		"latest": map[string]any{"deploy_id": deployID, "kind": "deploy", "status": "failed", "step": "install", "done": true,
			"reason": "pip could not install the requirements. The previous version keeps serving.",
			"log_tail": "Looking in indexes: https://pypi.org/simple\nCollecting flask==99\nERROR: No matching distribution found for flask==99\n" +
				"API_KEY=sk_live_leakedkey123456 from http://compute:8000/x and http://10.42.0.7:8000/y via ws-app.catalyst-ws-app.svc.cluster.local:80"}})
	res, err := call(t, session(t, f), "get_deployment", appTarget)
	out := deployment(t, res, err)
	op := out.Operation
	if out.State != stateRunning || out.Serving != "abc1234" || op.Status != "failed" || op.Step != "install" || !op.Done ||
		!strings.Contains(op.LogTail, "No matching distribution found for flask==99") || !strings.Contains(op.Reason, "previous version keeps serving") {
		t.Fatalf("out %+v op %+v", out, op)
	}
	mustContain(t, out.Next, "operation.log_tail", "deploy_app again")
	mustContain(t, op.LogTail, "https://pypi.org/simple") // a public address explains the failure and stays
	mustNotLeak(t, resultText(res))
	if strings.Contains(op.LogTail, "10.42.0.7") {
		t.Errorf("a pod address is shown: %s", op.LogTail)
	}
}

func TestGetDeploymentReportsAnApplicationThatNeverStarted(t *testing.T) {
	f := newFakeCompute(t)
	row := taskAppRow("private", "error")
	row["status_message"] = "CrashLoopBackOff"
	appList(t, f, row)
	f.reply("/runtimes/"+idB+"/health", 200, `{"health":"crashed","ready":false,"crash_reason":"Error","pre_crash_logs":"ModuleNotFoundError: No module named 'flask'"}`)
	f.reply("/runtimes/"+idB+"/deploys", 200, `{"deploys":[],"latest":null}`)
	res, err := call(t, session(t, f), "get_deployment", appTarget)
	out := deployment(t, res, err)
	op := out.Operation
	if out.State != stateFailed || out.Health != "crashed" || op.Action != "create" || op.Status != "failed" ||
		op.Reason != "CrashLoopBackOff" || !strings.Contains(op.LogTail, "No module named 'flask'") {
		t.Fatalf("out %+v op %+v", out, op)
	}
}

func TestUpstreamRefusalsAreInPlainWordsWithANextStep(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 404, `{"detail":"model 'churn' not found"}`)
	f.reply(modelRoute+"/registrations", 404, `{"detail":"'feature/x' was not found in acme/site"}`)
	res, err := call(t, taskSession(t, f), "deploy_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn", "ref": "feature/x"})
	text := failure(t, res, err)
	mustContain(t, text, "Deploying Model churn in acme/site was refused (status 404)", "'feature/x' was not found in acme/site", "was pushed to the project")
	if strings.Contains(text, `"detail"`) || strings.Contains(text, "{") {
		t.Errorf("raw JSON in a failure: %s", text)
	}

	// A message that carries an in-cluster address, a credential and a stack trace line.
	f.reply(modelRoute+"/registrations", 502, `{"detail":"connect to http://forgejo-http.catalyst.svc.cluster.local:3000/api/v1 failed token=sk_live_abcdef1234567890"}`)
	res, err = call(t, taskSession(t, f), "deploy_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn"})
	text = failure(t, res, err)
	mustContain(t, text, "status 502", "[address removed]", "Try again in a minute")
	mustNotLeak(t, text)

	// FastAPI's validation list is read, not dumped.
	f.reply(modelRoute+"/registrations", 422, `{"detail":[{"loc":["body","path"],"msg":"path must be relative","type":"value_error"}]}`)
	res, err = call(t, taskSession(t, f), "deploy_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn"})
	mustContain(t, failure(t, res, err), "path: path must be relative")

	// No body at all still says what happened.
	f.reply(modelRoute+"/registrations", 500, `Internal Server Error`)
	res, err = call(t, taskSession(t, f), "deploy_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn"})
	mustContain(t, failure(t, res, err), "Foundry could not complete the request", "Nothing you sent was wrong")
}

func TestDeployAppConflictSaysHowToGoOn(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("private", "stopped"))
	f.reply("/runtimes/"+idB+"/deploy", 409, `{"detail":"runtime is not running"}`)
	res, err := call(t, taskSession(t, f), "deploy_app", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"})
	mustContain(t, failure(t, res, err), "runtime is not running", "start_runtime", "runtime_id "+idB, "get_deployment")
}

// The address is free again once an application is deleted (CAT-419); one that
// another application really has is said in plain words, with the way out.
func TestDeployAppWithATakenAddressSaysHowToGoOn(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f)
	containersFixture(t, f)
	f.byMethod("/runtimes", map[string]string{http.MethodPost: `409 {"detail":"The address 'acme-site-web' is in use by another application. Choose another subdomain, or delete that application first."}`})
	res, err := call(t, taskSession(t, f), "deploy_app", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"})
	mustContain(t, failure(t, res, err), "'acme-site-web' is in use by another application", "with another subdomain", "Nothing was created")
}

func TestDeployAppNamesTheContainersItCanUse(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f)
	containersFixture(t, f)
	for _, slug := range []string{"rust-app", "jupyterlab", "nope-app"} {
		res, err := call(t, taskSession(t, f), "deploy_app", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web", "container": slug})
		mustContain(t, failure(t, res, err), "Container "+slug, "node-app, python-app", "Nothing was changed")
	}
	if n := len(changesOf(f)); n != 0 {
		t.Fatalf("%d change(s) sent", n)
	}
}

func TestTaskToolsRejectBadArgumentsBeforeAnyUpstreamCall(t *testing.T) {
	cases := map[string]map[string]any{
		"deploy_model":        {"workspace_ref": "acme", "project_ref": "site", "name": "Churn"},
		"deploy_app":          {"workspace_ref": "acme", "project_ref": "site", "name": "web", "subdomain": "-bad"},
		"get_deployment":      with(modelTarget, map[string]any{"operation_id": "latest"}),
		"rollback_deployment": with(modelTarget, map[string]any{"sha": "abc1234"}),
		"share_deployment":    with(modelTarget, map[string]any{"access": "public"}),
		"release_update":      with(appTarget, map[string]any{"action": "rollback", "version": 2}),
		"delete_deployment":   with(appTarget, map[string]any{"project_ref": "acme/site"}),
		"test_model":          {"workspace_ref": "acme", "project_ref": "site", "name": "churn", "records": []any{}},
	}
	for tool, args := range cases {
		f := newFakeCompute(t)
		_, err := call(t, taskSession(t, f), tool, args)
		if rpcCode(err) != -32602 {
			t.Errorf("%s: err = %v, want -32602", tool, err)
		}
		if n := len(f.requests()); n != 0 {
			t.Errorf("%s: %d upstream call(s) for bad arguments", tool, n)
		}
	}
	// A kind outside the schema's enum is refused by the schema itself.
	f := newFakeCompute(t)
	if res, err := call(t, taskSession(t, f), "get_deployment", with(modelTarget, map[string]any{"kind": "runtime"})); err == nil && !res.IsError {
		t.Errorf("kind=runtime was accepted: %s", resultText(res))
	}
	for _, path := range []string{"../other/model.tar.gz", "/etc/passwd", `a\b`, "models//x"} {
		_, err := call(t, taskSession(t, f), "deploy_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn", "path": path})
		if rpcCode(err) != -32602 {
			t.Errorf("path %q: err = %v, want -32602", path, err)
		}
	}
	if n := len(f.requests()); n != 0 {
		t.Errorf("%d upstream call(s) for an unsafe path", n)
	}
}

// ── ac-5: a person's rights apply ────────────────────────────────────────────

func TestNonMemberIsRefusedByTheUpstreamAndNothingIsChanged(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(listPath, 403, `{"detail":"You are not a member of workspace acme"}`)
	f.reply(modelRoute, 403, `{"detail":"You do not have access to this project"}`)
	apps := map[string]map[string]any{
		"deploy_app":          {"workspace_ref": "acme", "project_ref": "site", "name": "web"},
		"get_deployment":      appTarget,
		"rollback_deployment": appTarget,
		"release_update":      appTarget,
		"share_deployment":    with(appTarget, map[string]any{"access": "workspace"}),
		"delete_deployment":   with(appTarget, map[string]any{"confirm": true}),
	}
	for tool, args := range apps {
		res, err := call(t, taskSession(t, f), tool, args)
		mustContain(t, failure(t, res, err), "status 403", "You are not a member of workspace acme", "list_workspaces")
	}
	models := map[string]map[string]any{
		"deploy_model":        {"workspace_ref": "acme", "project_ref": "site", "name": "churn"},
		"get_deployment":      modelTarget,
		"rollback_deployment": modelTarget,
		"release_update":      modelTarget,
		"share_deployment":    with(modelTarget, map[string]any{"access": "workspace"}),
		"delete_deployment":   with(modelTarget, map[string]any{"confirm": true}),
	}
	for tool, args := range models {
		res, err := call(t, taskSession(t, f), tool, args)
		mustContain(t, failure(t, res, err), "status 403", "You do not have access to this project", "list_projects")
	}
	for _, r := range f.requests() {
		if r.Method != http.MethodGet {
			t.Fatalf("a non-member's call changed something: %+v", r)
		}
		if r.APIKey != testKey && r.Authorization != "Bearer "+testKey {
			t.Fatalf("the caller's own credential must decide: %+v", r)
		}
	}
	// test_model has no read of its own: serving's route refuses.
	f.reply(modelRoute+"/test", 403, `{"detail":"You do not have access to this project"}`)
	res, err := call(t, taskSession(t, f), "test_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn", "records": []any{map[string]any{"age": 1}}})
	mustContain(t, failure(t, res, err), "status 403", "You do not have access to this project")
}

func TestOwnerOnlyRefusalsArePassedOn(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("private", "ready"))
	f.reply("/runtimes/"+idB+"/deploy", 403, `{"detail":"not your runtime"}`)
	res, err := call(t, taskSession(t, f), "deploy_app", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"})
	mustContain(t, failure(t, res, err), "not your runtime", "Only the application's owner")

	f.reply(modelRoute, 200, modelJSON("private", "api_key", "healthy"))
	f.reply(modelRoute+"/deployment/access", 403, `{"detail":"Only the owner of this deployment can change who can use it."}`)
	res, err = call(t, taskSession(t, f), "share_deployment", with(modelTarget, map[string]any{"access": "workspace"}))
	mustContain(t, failure(t, res, err), "Only the owner of this deployment", "nothing was changed")
}

// ── get_deployment ───────────────────────────────────────────────────────────

func TestGetDeploymentOfARunningModel(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("private", "api_key", "healthy"))
	f.reply(modelRoute+"/registrations", 200, `{"registrations":[`+registrationJSON("healthy", "", "")+`]}`)
	f.reply(modelRoute+"/deployment/history", 200, `{"history":[{"action":"deploy","status":"succeeded","version":3,"started_at":"2026-12-30T10:04:00+00:00"}]}`)
	res, err := call(t, session(t, f), "get_deployment", modelTarget)
	out := deployment(t, res, err)
	if !out.Exists || out.State != stateRunning || out.Access != "private" || out.Shared || out.Serving != "v2" ||
		out.URL != "https://serve.example/acme/site/churn" || out.Operation.ID != regID || !out.Operation.Done || out.Operation.Status != "succeeded" {
		t.Fatalf("out %+v op %+v", out, out.Operation)
	}
	mustContain(t, out.Next, "test_model", "share_deployment")
	mustNotLeak(t, resultText(res)) // the deployment row's runtime_url never leaves
	for _, r := range f.requests() {
		if r.Method != http.MethodGet {
			t.Fatalf("get_deployment changed something: %+v", r)
		}
	}
}

func TestGetDeploymentFollowsAModelThroughItsSteps(t *testing.T) {
	for status, step := range map[string]string{"validating": "validating", "deploying": "starting"} {
		f := newFakeCompute(t)
		f.reply(modelRoute, 200, modelJSON("", "", ""))
		f.reply(modelRoute+"/registrations/"+regID, 200, registrationJSON(status, "", ""))
		res, err := call(t, session(t, f), "get_deployment", with(modelTarget, map[string]any{"operation_id": regID}))
		out := deployment(t, res, err)
		if out.State != stateDeploying || out.Operation.Done || out.Operation.Step != step {
			t.Fatalf("%s: out %+v op %+v", status, out, out.Operation)
		}
		mustContain(t, out.Next, "operation_id="+regID, "every 10 seconds")
	}
}

// A rollback started after the last registration ended is the latest operation.
func TestGetDeploymentPrefersALaterRollback(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("private", "api_key", "healthy"))
	f.reply(modelRoute+"/registrations", 200, `{"registrations":[`+registrationJSON("healthy", "", "")+`]}`)
	f.reply(modelRoute+"/deployment/history", 200, `{"history":[{"action":"rollback","status":"aborted","version":1,"message":"model pod entered error state","started_at":"2026-12-30T11:00:00+00:00"}]}`)
	res, err := call(t, session(t, f), "get_deployment", modelTarget)
	op := deployment(t, res, err).Operation
	if op.Action != "rollback" || op.Status != "failed" || op.Version != "v1" || !strings.Contains(op.Reason, "error state") ||
		!strings.Contains(op.Reason, "still serving") {
		t.Fatalf("op %+v", op)
	}
}

func TestGetDeploymentOfSomethingNotDeployed(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 404, `{"detail":"model 'churn' not found"}`)
	appList(t, f)
	for kind, tool := range map[string]string{"model": "deploy_model", "app": "deploy_app"} {
		args := modelTarget
		if kind == "app" {
			args = appTarget
		}
		res, err := call(t, session(t, f), "get_deployment", args)
		out := deployment(t, res, err)
		if out.Exists || out.State != stateNone || out.Operation != nil || !strings.Contains(out.Next, tool) {
			t.Fatalf("%s: out %+v", kind, out)
		}
	}
}

func TestGetDeploymentOfAnAppSomeoneElseOwns(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("workspace", "ready"))
	f.reply("/runtimes/"+idB+"/health", 403, `{"detail":"not your runtime"}`)
	f.reply("/runtimes/"+idB+"/deploys", 403, `{"detail":"not your runtime"}`)
	res, err := call(t, session(t, f), "get_deployment", appTarget)
	out := deployment(t, res, err)
	if out.State != stateRunning || !out.Shared || out.Access != "workspace" || out.Operation.Action != "create" || !out.Operation.Done {
		t.Fatalf("out %+v op %+v", out, out.Operation)
	}
	mustContain(t, out.AccessMeaning, "members of workspace acme")
}

// A shared target is updated with release_update; it has been shared already.
func TestGetDeploymentOfASharedTargetNamesReleaseUpdate(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("workspace", "api_key", "healthy"))
	f.reply(modelRoute+"/registrations", 200, `{"registrations":[`+registrationJSON("healthy", "", "")+`]}`)
	f.reply(modelRoute+"/deployment/history", 200, `{"history":[]}`)
	appList(t, f, taskAppRow("workspace", "ready"))
	f.reply("/runtimes/"+idB+"/deploys", 200, `{"deploys":[],"latest":null}`)
	for _, args := range []map[string]any{modelTarget, appTarget} {
		res, err := call(t, session(t, f), "get_deployment", args)
		out := deployment(t, res, err)
		mustContain(t, out.Next, "release_update")
		if !out.Shared || strings.Contains(out.Next, "share_deployment") {
			t.Fatalf("out %+v", out)
		}
	}
}

// A deploy to a stopped application fails; pushing a fix is not what it needs.
func TestGetDeploymentOfAStoppedAppSaysToStartIt(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("private", "stopped"))
	f.reply("/runtimes/"+idB+"/deploys", 200, `{"deploys":[],"latest":{"deploy_id":"`+deployID+`","kind":"deploy","status":"failed","step":"fetch","done":true,"reason":"the application is not running. Start it, then deploy again"}}`)
	res, err := call(t, session(t, f), "get_deployment", appTarget)
	out := deployment(t, res, err)
	mustContain(t, out.Next, "start_runtime", "runtime_id "+idB, "deploy_app")
}

func TestTwoApplicationsWithOneNameAreNotGuessed(t *testing.T) {
	f := newFakeCompute(t)
	second := taskAppRow("private", "ready")
	second["id"] = idH
	appList(t, f, taskAppRow("private", "ready"), second)
	res, err := call(t, taskSession(t, f), "deploy_app", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"})
	mustContain(t, failure(t, res, err), "2 applications are named web", idB, idH, "Nothing was changed")
}

// Another project's application of the same label, another workspace's row and
// a development Runtime are never the target.
func TestFindAppMatchesProjectNameAndType(t *testing.T) {
	f := newFakeCompute(t)
	other := listRow(idC, "acme-site--web", "application", "ready", "other/site")
	dev := listRow(idA, "acme-site--web", "development", "ready", "acme/site")
	otherProject := listRow(idD, "acme-other--web", "application", "ready", "acme/other")
	appList(t, f, other, dev, otherProject)
	res, err := call(t, session(t, f), "get_deployment", appTarget)
	if out := deployment(t, res, err); out.Exists {
		t.Fatalf("out %+v", out)
	}
}

// ── share_deployment ─────────────────────────────────────────────────────────

func TestShareDeployment(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("private", "api_key", "healthy"))
	f.reply(modelRoute+"/deployment/access", 200, `{"access":"workspace","is_owner":true}`)
	res, err := call(t, taskSession(t, f), "share_deployment", with(modelTarget, map[string]any{"access": "workspace"}))
	out := deployment(t, res, err)
	changes := changesOf(f)
	if len(changes) != 1 || changes[0].Method != http.MethodPut || changes[0].Body != `{"access":"workspace"}` {
		t.Fatalf("changes %+v", changes)
	}
	if out.PreviousAccess != "private" || out.Access != "workspace" || !out.Shared {
		t.Fatalf("out %+v", out)
	}
	mustContain(t, resultText(res), "changed from private to workspace", "any application or notebook in workspace acme", "release_update")

	f = newFakeCompute(t)
	appList(t, f, taskAppRow("private", "ready"))
	f.reply("/runtimes/"+idB+"/access", 200, mustJSON(t, with(taskAppRow("public", "ready"), map[string]any{"rolled": true})))
	res, err = call(t, taskSession(t, f), "share_deployment", with(appTarget, map[string]any{"access": "public"}))
	out = deployment(t, res, err)
	changes = changesOf(f)
	if len(changes) != 1 || changes[0].Method != http.MethodPatch || changes[0].Body != `{"access_tier":"public"}` {
		t.Fatalf("changes %+v", changes)
	}
	if out.Access != "public" || !out.Shared || out.State != stateDeploying {
		t.Fatalf("out %+v", out)
	}
	mustContain(t, resultText(res), "anyone on the internet", "restarting")
}

func TestShareDeploymentToTheSameAccessChangesNothing(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("workspace", "ready"))
	res, err := call(t, taskSession(t, f), "share_deployment", with(appTarget, map[string]any{"access": "workspace"}))
	deployment(t, res, err)
	mustContain(t, resultText(res), "already has access workspace", "nothing was changed")
	if n := len(changesOf(f)); n != 0 {
		t.Fatalf("%d change(s) sent", n)
	}
}

// ── delete_deployment ────────────────────────────────────────────────────────

func TestDeleteDeploymentNeedsConfirmAndSaysWhatGoes(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 200, modelJSON("workspace", "api_key", "healthy"))
	res, err := call(t, taskSession(t, f), "delete_deployment", modelTarget)
	mustContain(t, failure(t, res, err), "Deleting Model churn in acme/site", "every registered version (1)", "stored files",
		"any application or notebook in workspace acme", "Nothing was sent", "confirm=true")

	appList(t, f, taskAppRow("workspace", "ready"))
	res, err = call(t, taskSession(t, f), "delete_deployment", appTarget)
	mustContain(t, failure(t, res, err), "destroys its volume and its URL (https://acme-site-web.app.example)",
		"members of workspace acme", "Nothing was sent", "confirm=true")
	if n := len(changesOf(f)); n != 0 {
		t.Fatalf("%d change(s) sent without confirm", n)
	}
}

func TestDeleteDeploymentOfAModelRemovesEndpointThenModel(t *testing.T) {
	f := newFakeCompute(t)
	f.byMethod(modelRoute, map[string]string{http.MethodGet: modelJSON("private", "api_key", "healthy"), http.MethodDelete: "204 "})
	f.byMethod(modelRoute+"/deployment", map[string]string{http.MethodDelete: `202 {"deleted":true}`})
	res, err := call(t, taskSession(t, f), "delete_deployment", with(modelTarget, map[string]any{"confirm": true}))
	out := deployment(t, res, err)
	changes := changesOf(f)
	if len(changes) != 2 || changes[0].Path != modelRoute+"/deployment" || changes[1].Path != modelRoute ||
		changes[0].Method != http.MethodDelete || changes[1].Method != http.MethodDelete {
		t.Fatalf("changes %+v", changes)
	}
	if !out.Deleted || out.Exists || out.State != stateNone {
		t.Fatalf("out %+v", out)
	}
}

func TestDeleteDeploymentOfAModelCanBeRepeated(t *testing.T) {
	f := newFakeCompute(t)
	f.byMethod(modelRoute, map[string]string{http.MethodGet: modelJSON("private", "api_key", "healthy"),
		http.MethodDelete: `502 {"detail":"2 of the model's files could not be removed from storage, so the model was not deleted."}`})
	f.byMethod(modelRoute+"/deployment", map[string]string{http.MethodDelete: `202 {"deleted":true}`})
	res, err := call(t, taskSession(t, f), "delete_deployment", with(modelTarget, map[string]any{"confirm": true}))
	mustContain(t, failure(t, res, err), "status 502", "2 of the model's files could not be removed", "endpoint is removed",
		"call delete_deployment again with confirm=true", "repeating it is safe")

	// The second call: no deployment is left, only the model.
	f.byMethod(modelRoute, map[string]string{http.MethodGet: modelJSON("", "", ""), http.MethodDelete: "204 "})
	before := len(changesOf(f))
	res, err = call(t, taskSession(t, f), "delete_deployment", with(modelTarget, map[string]any{"confirm": true}))
	if out := deployment(t, res, err); !out.Deleted {
		t.Fatalf("out %+v", out)
	}
	if after := changesOf(f)[before:]; len(after) != 1 || after[0].Path != modelRoute {
		t.Fatalf("second call changes %+v", after)
	}
}

func TestDeleteDeploymentOfAnApplication(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("private", "ready"))
	f.byMethod("/runtimes/"+idB, map[string]string{http.MethodDelete: "204 "})
	res, err := call(t, taskSession(t, f), "delete_deployment", with(appTarget, map[string]any{"confirm": true}))
	if out := deployment(t, res, err); !out.Deleted {
		t.Fatalf("out %+v", out)
	}
	if c := changesOf(f); len(c) != 1 || c[0].Method != http.MethodDelete || c[0].Path != "/runtimes/"+idB {
		t.Fatalf("changes %+v", c)
	}
}

func TestDeleteDeploymentOfNothing(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute, 404, `{"detail":"model 'churn' not found"}`)
	res, err := call(t, taskSession(t, f), "delete_deployment", with(modelTarget, map[string]any{"confirm": true}))
	mustContain(t, failure(t, res, err), "is not deployed", "Nothing was changed")
}

// ── test_model ───────────────────────────────────────────────────────────────

func TestTestModel(t *testing.T) {
	f := newFakeCompute(t)
	f.reply(modelRoute+"/test", 200, `{"predictions":[0,1],"model_version":"v2","request_id":"8fef24fd"}`)
	res, err := call(t, taskSession(t, f), "test_model", map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn",
		"records": []any{map[string]any{"age": 22.5}, map[string]any{"age": 61}}, "proba": true})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	reqs := f.requests()
	if len(reqs) != 1 || reqs[0].Method != http.MethodPost || reqs[0].Body != `{"proba":true,"records":[{"age":22.5},{"age":61}]}` {
		t.Fatalf("upstream %+v", reqs)
	}
	var out TestModelOutput
	structuredOf(t, res, &out)
	if out.Count != 2 || len(out.Predictions) != 2 || out.ModelVersion != "v2" || out.RequestID != "8fef24fd" {
		t.Fatalf("out %+v", out)
	}
	mustContain(t, out.Next, "$CATALYST_SERVING_URL/acme/site/churn/infer", "CATALYST_SERVING_TOKEN")
}

func TestTestModelFailuresSayWhatToFix(t *testing.T) {
	args := map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "churn", "records": []any{map[string]any{"agee": 1}}}
	for status, want := range map[int][2]string{
		400: {`{"detail":"unknown column 'agee' in record 0 — expected columns: age, fare","request_id":"r"}`, "expected columns: age, fare"},
		403: {`{"detail":"this model is private: only its owner can call it"}`, "share_deployment"},
		404: {`{"detail":"this model is not deployed, so there is nothing to test"}`, "deploy_model"},
		503: {`{"detail":"model is not serving (status: stopped)"}`, "get_deployment"},
		504: {`{"detail":"the model did not answer within 30 seconds"}`, "get_deployment"},
	} {
		f := newFakeCompute(t)
		f.reply(modelRoute+"/test", status, want[0])
		res, err := call(t, taskSession(t, f), "test_model", args)
		mustContain(t, failure(t, res, err), fmt.Sprintf("status %d", status), want[1])
	}
}

// ── wiring ───────────────────────────────────────────────────────────────────

func TestModelToolsSayWhenServingIsNotConfigured(t *testing.T) {
	// A server built without the serving client (the harness always sets one).
	_, err := servingOf(Deps{}).send(t.Context(), nil, http.MethodGet, "/x", "/x", nil)
	if err == nil || !strings.Contains(err.Error(), "not connected to Foundry Model Serving") || !strings.Contains(err.Error(), "Nothing was changed") {
		t.Fatalf("err = %v", err)
	}
}

func TestTaskToolsSpendTheMutationBudgetOnlyWhenTheyChangeSomething(t *testing.T) {
	f := newFakeCompute(t)
	appList(t, f, taskAppRow("workspace", "ready"))
	f.reply("/runtimes/"+idB+"/deploy", 202, `{"deploy_id":"`+deployID+`","status":"queued","step":"queued"}`)
	clock := &fakeClock{now: time.Date(2026, 12, 30, 12, 0, 0, 0, time.UTC)}
	d := taskDeps()
	d.MutationRate = limits.NewWindowLimiter(1, time.Minute, 100, clock.Now)
	cs := sessionWith(t, f, d)
	args := map[string]any{"workspace_ref": "acme", "project_ref": "site", "name": "web"}
	// Refused locally (shared target): spends nothing, twice.
	for range 2 {
		res, err := call(t, cs, "deploy_app", args)
		failure(t, res, err)
	}
	// Reads spend nothing.
	f.reply("/runtimes/"+idB+"/health", 200, `{"health":"ok"}`)
	f.reply("/runtimes/"+idB+"/deploys", 200, `{"deploys":[],"latest":null}`)
	for range 3 {
		res, err := call(t, cs, "get_deployment", appTarget)
		deployment(t, res, err)
	}
	res, err := call(t, cs, "release_update", appTarget)
	deployment(t, res, err)
	if _, err := call(t, cs, "release_update", appTarget); rpcCode(err) != -32014 {
		t.Fatalf("second change within the minute: err = %v, want -32014", err)
	}
}

func mapsEqual(a, b map[string]any) bool {
	x, _ := json.Marshal(a)
	y, _ := json.Marshal(b)
	return string(x) == string(y)
}
