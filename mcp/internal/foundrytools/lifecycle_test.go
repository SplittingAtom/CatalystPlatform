package foundrytools

import (
	"encoding/json"
	"net/http"
	"slices"
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const testGitBase = "https://git.example"

// mutationDeps enables the F4 tools without slots or a rate limit.
func mutationDeps() Deps {
	return Deps{EnableMutations: true, GitBaseURL: testGitBase, LogTailLines: 500, LogMaxBytes: 1 << 18}
}

func mutSession(t *testing.T, f *fakeCompute) *mcp.ClientSession {
	t.Helper()
	return sessionWith(t, f, mutationDeps())
}

func postsOf(f *fakeCompute) []upstreamCall {
	var out []upstreamCall
	for _, r := range f.requests() {
		if r.Method != http.MethodGet {
			out = append(out, r)
		}
	}
	return out
}

func getsOf(f *fakeCompute, path string) int {
	n := 0
	for _, r := range f.requests() {
		if r.Method == http.MethodGet && r.Path == path {
			n++
		}
	}
	return n
}

// lifecycleResponse is compute's 200 Workspace after start/stop/hibernate.
func lifecycleResponse(id, status string) map[string]any {
	d := detailFixture(id, "acme/site")
	d["status"] = status
	return d
}

type lifecycleOut struct {
	WorkspaceRef string         `json:"workspace_ref"`
	Action       string         `json:"action"`
	Runtime      map[string]any `json:"runtime"`
}

// ownRuntime serves idA's detail (owner shape: no mine) and the list that
// marks it mine; the POST answers with the given status.
func ownRuntime(t *testing.T, f *fakeCompute, action, status string) {
	t.Helper()
	f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
	f.replyJSON(t, listPath, listFixture())
	f.replyJSON(t, "/runtimes/"+idA+"/"+action, lifecycleResponse(idA, status))
}

func TestStartRuntimeProxiesWithTheCallersCredential(t *testing.T) {
	f := newFakeCompute(t)
	ownRuntime(t, f, "start", "starting")
	res, err := call(t, mutSession(t, f), "start_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || res.IsError {
		t.Fatalf("start_runtime: %v %s", err, resultText(res))
	}
	var out lifecycleOut
	structuredOf(t, res, &out)
	if out.WorkspaceRef != "acme" || out.Action != "start" || out.Runtime["id"] != idA || out.Runtime["status"] != "starting" {
		t.Fatalf("output = %+v", out)
	}
	raw, _ := json.Marshal(res.StructuredContent)
	for _, leak := range []string{lakeKeyID, modelKeyID, "ghp_smuggled", "SECRET=x", "catalyst-ws-", "30422"} {
		if strings.Contains(string(raw)+resultText(res), leak) {
			t.Errorf("response projection leaked %q", leak)
		}
	}
	posts := postsOf(f)
	if len(posts) != 1 {
		t.Fatalf("upstream mutations = %+v, want one", posts)
	}
	p := posts[0]
	if p.Method != http.MethodPost || p.Path != "/runtimes/"+idA+"/start" || p.Query != "" || p.Body != "" {
		t.Fatalf("mutation = %+v, want POST /runtimes/{id}/start, no query, no body", p)
	}
	if p.APIKey != testKey && p.Authorization != "Bearer "+testKey {
		t.Fatalf("caller credential not forwarded: %+v", p)
	}
	if getsOf(f, listPath) != 0 {
		t.Error("start_runtime read the list: ownership only matters for stop/hibernate")
	}
	for _, r := range f.requests() {
		if strings.Contains(strings.ToLower(r.Query), "all") {
			t.Fatalf("query %q widens visibility", r.Query)
		}
	}
}

// Agent Runtimes, Runtimes of another workspace and ids compute hides are
// all "not found" before any POST, for every lifecycle tool.
func TestLifecycleRefusesHiddenRuntimesBeforeAnyPost(t *testing.T) {
	agent := detailFixture(idE, "acme/site")
	agent["type"], agent["workspace_ref"] = "agent", "acme"
	cases := map[string]func(f *fakeCompute){
		"agent runtime":         func(f *fakeCompute) { f.replyJSON(t, detailPath(idA), agent) },
		"other workspace":       func(f *fakeCompute) { f.replyJSON(t, detailPath(idA), detailFixture(idA, "other/site")) },
		"compute hides it":      func(f *fakeCompute) { f.reply(detailPath(idA), 404, `{"detail":"runtime not found"}`) },
		"upstream returns idB":  func(f *fakeCompute) { f.replyJSON(t, detailPath(idA), detailFixture(idB, "acme/site")) },
		"agent id as requested": func(f *fakeCompute) { f.replyJSON(t, detailPath(idA), withID(agent, idA)) },
	}
	for _, tool := range []string{"start_runtime", "stop_runtime", "hibernate_runtime"} {
		for name, setup := range cases {
			t.Run(tool+"/"+name, func(t *testing.T) {
				f := newFakeCompute(t)
				setup(f)
				for _, action := range []string{"start", "stop", "hibernate"} {
					f.replyJSON(t, "/runtimes/"+idA+"/"+action, lifecycleResponse(idA, "stopped"))
				}
				res, err := call(t, mutSession(t, f), tool,
					map[string]any{"workspace_ref": "acme", "runtime_id": idA, "confirm_self": true})
				if err != nil || !res.IsError || !strings.Contains(resultText(res), "not found") {
					t.Fatalf("%v %s", err, resultText(res))
				}
				if posts := postsOf(f); len(posts) != 0 {
					t.Fatalf("POST made for a hidden Runtime: %+v", posts)
				}
			})
		}
	}
}

func withID(m map[string]any, id string) map[string]any {
	out := map[string]any{}
	for k, v := range m {
		out[k] = v
	}
	out["id"] = id
	return out
}

func TestLifecycleRejectsBadArgumentsBeforeUpstream(t *testing.T) {
	f := newFakeCompute(t)
	cs := mutSession(t, f)
	for _, args := range []map[string]any{
		{"workspace_ref": "Acme", "runtime_id": idA},
		{"workspace_ref": "acme", "runtime_id": "../../admin"},
		{"workspace_ref": "acme", "runtime_id": strings.ToUpper(idA)},
		{"workspace_ref": "acme"},
	} {
		for _, tool := range []string{"start_runtime", "stop_runtime", "hibernate_runtime"} {
			res, err := call(t, cs, tool, args)
			if err == nil && !res.IsError {
				t.Errorf("%s %v accepted", tool, args)
			}
		}
	}
	if reqs := f.requests(); len(reqs) != 0 {
		t.Fatalf("upstream called for invalid arguments: %+v", reqs)
	}
}

// Stopping or hibernating your own Runtime needs confirm_self=true; the
// refusal names the flag and makes no POST.
func TestStopOwnRuntimeNeedsConfirmSelf(t *testing.T) {
	for _, action := range []string{"stop", "hibernate"} {
		t.Run(action, func(t *testing.T) {
			f := newFakeCompute(t)
			ownRuntime(t, f, action, "stopped")
			cs := mutSession(t, f)
			res, err := call(t, cs, action+"_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
			if err != nil || !res.IsError || !strings.Contains(resultText(res), "confirm_self") {
				t.Fatalf("own %s without confirm_self: %v %s", action, err, resultText(res))
			}
			if res.StructuredContent != nil || len(postsOf(f)) != 0 {
				t.Fatalf("refusal made a POST or carried structuredContent: %+v", postsOf(f))
			}
			res, err = call(t, cs, action+"_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA, "confirm_self": true})
			if err != nil || res.IsError {
				t.Fatalf("own %s with confirm_self: %v %s", action, err, resultText(res))
			}
			var out lifecycleOut
			structuredOf(t, res, &out)
			if out.Action != action || out.Runtime["status"] != "stopped" {
				t.Fatalf("output = %+v", out)
			}
			posts := postsOf(f)
			if len(posts) != 1 || posts[0].Path != "/runtimes/"+idA+"/"+action || posts[0].Body != "" || posts[0].Query != "" {
				t.Fatalf("mutation = %+v", posts)
			}
		})
	}
}

// A teammate's Runtime (compute grants editor through a group) needs no flag.
func TestStopTeammateRuntimeNeedsNoFlag(t *testing.T) {
	cases := map[string]map[string]any{
		"mine from the list": detailFixture(idB, "acme/other"),
		"mine on the detail": withMine(detailFixture(idB, "acme/other"), false),
	}
	for name, detail := range cases {
		t.Run(name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.replyJSON(t, detailPath(idB), detail)
			f.replyJSON(t, listPath, listFixture())
			f.replyJSON(t, "/runtimes/"+idB+"/stop", lifecycleResponse(idB, "stopped"))
			res, err := call(t, mutSession(t, f), "stop_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idB})
			if err != nil || res.IsError {
				t.Fatalf("%v %s", err, resultText(res))
			}
			if posts := postsOf(f); len(posts) != 1 || posts[0].Path != "/runtimes/"+idB+"/stop" {
				t.Fatalf("mutation = %+v", posts)
			}
			wantListReads := 1
			if _, ok := detail["mine"]; ok {
				wantListReads = 0 // the detail already said whose it is
			}
			if n := getsOf(f, listPath); n != wantListReads {
				t.Fatalf("list read %d times, want %d", n, wantListReads)
			}
		})
	}
}

func withMine(m map[string]any, mine bool) map[string]any {
	out := withID(m, m["id"].(string))
	out["mine"] = mine
	return out
}

// Ownership that cannot be established is treated as the caller's own (the
// conservative side: a confirmation instead of an unintended stop), and a
// failing list fails the tool. Neither makes a POST.
func TestStopOwnershipUnknownIsConservative(t *testing.T) {
	t.Run("missing from the list", func(t *testing.T) {
		f := newFakeCompute(t)
		f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
		f.replyJSON(t, listPath, []any{})
		res, err := call(t, mutSession(t, f), "stop_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if err != nil || !res.IsError || !strings.Contains(resultText(res), "confirm_self") || len(postsOf(f)) != 0 {
			t.Fatalf("%v %s %+v", err, resultText(res), postsOf(f))
		}
	})
	t.Run("list fails", func(t *testing.T) {
		f := newFakeCompute(t)
		f.replyJSON(t, detailPath(idA), detailFixture(idA, "acme/site"))
		f.reply(listPath, 500, `{"detail":"boom pk_live_listleak"}`)
		res, err := call(t, mutSession(t, f), "stop_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if err != nil || !res.IsError || strings.Contains(resultText(res), "pk_live_listleak") || len(postsOf(f)) != 0 {
			t.Fatalf("%v %s %+v", err, resultText(res), postsOf(f))
		}
	})
}

// Compute's refusals pass through in the failure shape, details scrubbed.
func TestLifecycleUpstreamErrorsPassThroughScrubbed(t *testing.T) {
	cases := []struct {
		action string
		status int
		detail string
	}{
		{"hibernate", 409, "Application Runtimes cannot be hibernated."},
		{"start", 400, "Cannot start workspace in status ready"},
		{"start", 403, "Requires editor access to workspace"},
		{"start", 429, "Running-instance limit reached (2 of 2)."},
		{"stop", 500, "Stop failed: auth X-API-Key pk_live_x rejected"},
	}
	for _, tc := range cases {
		t.Run(tc.action+"/"+itoa(tc.status), func(t *testing.T) {
			f := newFakeCompute(t)
			ownRuntime(t, f, tc.action, "stopped")
			body, _ := json.Marshal(map[string]any{"detail": tc.detail})
			f.reply("/runtimes/"+idA+"/"+tc.action, tc.status, string(body))
			res, err := call(t, mutSession(t, f), tc.action+"_runtime",
				map[string]any{"workspace_ref": "acme", "runtime_id": idA, "confirm_self": true})
			if err != nil || !res.IsError {
				t.Fatalf("%v %+v", err, res)
			}
			text := resultText(res)
			if !strings.Contains(text, itoa(tc.status)) || strings.Contains(text, "pk_live_x") {
				t.Fatalf("text = %q", text)
			}
			if !strings.Contains(tc.detail, "pk_live") && !strings.Contains(text, tc.detail) {
				t.Fatalf("detail not passed through: %q", text)
			}
			if res.StructuredContent != nil {
				t.Fatalf("structuredContent on failure: %v", res.StructuredContent)
			}
		})
	}
}

func TestMutationToolsAreBehindTheKillSwitch(t *testing.T) {
	names := func(d Deps) []string {
		var out []string
		for _, tool := range listToolsWith(t, d) {
			out = append(out, tool.Name)
		}
		return out
	}
	off := names(Deps{EnableMutations: false})
	on := names(Deps{EnableMutations: true})
	for name := range mutationTools {
		if slices.Contains(off, name) {
			t.Errorf("%s listed with mutations disabled", name)
		}
		if !slices.Contains(on, name) {
			t.Errorf("%s missing with mutations enabled", name)
		}
	}
	if len(off) != 10 || len(on) != 17 {
		t.Fatalf("tools off=%d on=%d, want 10 and 17", len(off), len(on))
	}
	if got := Register(newBareServer(), Deps{}); len(got) != 10 {
		t.Fatalf("Register without mutations returned %v", got)
	}
}

func TestMutationAnnotations(t *testing.T) {
	destructive := map[string]bool{"start_runtime": false, "create_runtime": false, "stop_runtime": true, "hibernate_runtime": true}
	for _, tool := range listTools(t) {
		want, ok := destructive[tool.Name]
		if !ok {
			continue
		}
		a := tool.Annotations
		if a == nil || a.ReadOnlyHint || a.IdempotentHint || a.DestructiveHint == nil || *a.DestructiveHint != want ||
			a.OpenWorldHint == nil || *a.OpenWorldHint {
			t.Errorf("%s annotations = %+v (destructive %v)", tool.Name, a, want)
		}
	}
}

// A lifecycle answer about another Runtime is not passed off as this one.
func TestLifecycleRefusesAnAnswerAboutAnotherRuntime(t *testing.T) {
	f := newFakeCompute(t)
	ownRuntime(t, f, "start", "starting")
	f.replyJSON(t, "/runtimes/"+idA+"/start", lifecycleResponse(idB, "starting"))
	res, err := call(t, mutSession(t, f), "start_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "unexpected") {
		t.Fatalf("%v %s", err, resultText(res))
	}
}
