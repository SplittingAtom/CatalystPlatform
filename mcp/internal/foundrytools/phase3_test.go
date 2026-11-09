package foundrytools

import (
	"encoding/base64"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

func onlyPost(t *testing.T, f *fakeCompute, path string) upstreamCall {
	t.Helper()
	reqs := f.requests()
	if len(reqs) != 1 || reqs[0].Method != http.MethodPost || reqs[0].Path != path {
		t.Fatalf("upstream = %+v, want one POST %s", reqs, path)
	}
	if reqs[0].APIKey != testKey && reqs[0].Authorization != "Bearer "+testKey {
		t.Fatalf("credential not forwarded: %+v", reqs[0])
	}
	return reqs[0]
}

func TestCreateWorkspace(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/foundry/workspaces", 201, `{"ref":"acme-lab","name":"acme-lab","owner":"u@x.io"}`)
	res, err := call(t, mutSession(t, f), "create_workspace", map[string]any{"name": "acme-lab"})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := onlyPost(t, f, "/foundry/workspaces").Body; b != `{"name":"acme-lab"}` {
		t.Fatalf("body %s", b)
	}
	var out CreateWorkspaceOutput
	structuredOf(t, res, &out)
	if out.Workspace.Ref != "acme-lab" || out.Workspace.Name != "acme-lab" || out.Owner != "u@x.io" {
		t.Fatalf("out %+v", out)
	}
	if !strings.Contains(resultText(res), "Created workspace acme-lab; you are its owner. Create a Project in it with create_project.") {
		t.Fatalf("summary: %s", resultText(res))
	}
}

func TestCreateProject(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/foundry/workspaces/acme/projects", 201,
		`{"ref":"site","project_ref":"acme/site","name":"site","description":"d","private":false,"clone_url":"https://git.example/acme/site.git"}`)
	res, err := call(t, mutSession(t, f), "create_project", map[string]any{
		"workspace_ref": "acme", "name": "site", "private": false, "description": "d"})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := onlyPost(t, f, "/foundry/workspaces/acme/projects").Body; b != `{"name":"site","private":false,"description":"d"}` {
		t.Fatalf("body %s", b)
	}
	var out CreateProjectOutput
	structuredOf(t, res, &out)
	if out.WorkspaceRef != "acme" || out.Project.Ref != "site" || out.Project.ProjectRef != "acme/site" ||
		out.Project.Private == nil || *out.Project.Private || out.CloneURL != "https://git.example/acme/site.git" {
		t.Fatalf("out %+v", out)
	}
	if !strings.Contains(resultText(res), "Created Project acme/site. Add code with write_project_files, then create_runtime with project_ref=site.") {
		t.Fatalf("summary: %s", resultText(res))
	}
}

func TestCreateProjectOmitsUnsetOptionals(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/foundry/workspaces/acme/projects", 201, `{"ref":"site","name":"site"}`)
	if res, err := call(t, mutSession(t, f), "create_project", map[string]any{"workspace_ref": "acme", "name": "site"}); err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	if b := onlyPost(t, f, "/foundry/workspaces/acme/projects").Body; b != `{"name":"site"}` {
		t.Fatalf("body %s", b)
	}
}

func TestWriteProjectFiles(t *testing.T) {
	f := newFakeCompute(t)
	path := "/foundry/workspaces/acme/projects/site/files"
	f.reply(path, 200, `{"workspace_ref":"acme","project_ref":"site","branch":"main","commit_sha":"0123456789abcdef",
		"files":[{"path":"a.txt","operation":"created"},{"path":"old.txt","operation":"deleted"}]}`)
	res, err := call(t, mutSession(t, f), "write_project_files", map[string]any{
		"workspace_ref": "acme", "project_ref": "site",
		"files": []any{
			map[string]any{"path": "a.txt", "content": "hi"},
			map[string]any{"path": "old.txt", "operation": "delete"},
		}})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	want := `{"files":[{"path":"a.txt","content":"hi","encoding":"utf-8","operation":"write"},` +
		`{"path":"old.txt","encoding":"utf-8","operation":"delete"}],"branch":"main"}`
	if b := onlyPost(t, f, path).Body; b != want {
		t.Fatalf("body %s\nwant %s", b, want)
	}
	var out WriteProjectFilesOutput
	structuredOf(t, res, &out)
	if out.CommitSHA != "0123456789abcdef" || len(out.Files) != 2 || out.Files[1].Operation != "deleted" || out.Branch != "main" {
		t.Fatalf("out %+v", out)
	}
	if !strings.Contains(resultText(res), "Committed 2 file(s) to acme/site@main (01234567).") {
		t.Fatalf("summary: %s", resultText(res))
	}
}

func TestWriteProjectFilesSchemaEnums(t *testing.T) {
	for _, tool := range listTools(t) {
		if tool.Name != "write_project_files" {
			continue
		}
		raw := mustJSON(t, tool.InputSchema)
		if !strings.Contains(raw, `"enum":["utf-8","base64"]`) || !strings.Contains(raw, `"enum":["write","delete"]`) {
			t.Fatalf("nested enums missing: %s", raw)
		}
		return
	}
	t.Fatal("tool missing")
}

func TestPhase3RefusalsAreInvalidParamsAndSendNothing(t *testing.T) {
	many := make([]any, 101)
	for i := range many {
		many[i] = map[string]any{"path": "f" + strings.Repeat("x", i)}
	}
	fp := func(files ...any) map[string]any {
		return map[string]any{"workspace_ref": "acme", "project_ref": "site", "files": files}
	}
	w := func(m map[string]any) any { return m }
	cases := []struct {
		tool string
		args map[string]any
	}{
		{"create_workspace", map[string]any{"name": "A"}},
		{"create_workspace", map[string]any{"name": "a"}},
		{"create_workspace", map[string]any{"name": "1ab"}},
		{"create_workspace", map[string]any{"name": strings.Repeat("a", 41)}},
		{"create_project", map[string]any{"workspace_ref": "Bad", "name": "x"}},
		{"create_project", map[string]any{"workspace_ref": "acme", "name": "a/b"}},
		{"create_project", map[string]any{"workspace_ref": "acme", "name": ".."}},
		{"create_project", map[string]any{"workspace_ref": "acme", "name": "x", "description": strings.Repeat("d", 501)}},
		{"write_project_files", fp()},
		{"write_project_files", map[string]any{"workspace_ref": "acme", "project_ref": "site", "files": many}},
		{"write_project_files", fp(w(map[string]any{"path": "/abs"}))},
		{"write_project_files", fp(w(map[string]any{"path": `a\b`}))},
		{"write_project_files", fp(w(map[string]any{"path": "a/../b"}))},
		{"write_project_files", fp(w(map[string]any{"path": "./a"}))},
		{"write_project_files", fp(w(map[string]any{"path": "a\x07"}))},
		{"write_project_files", fp(w(map[string]any{"path": ""}))},
		{"write_project_files", fp(w(map[string]any{"path": strings.Repeat("a", 1025)}))},
		{"write_project_files", fp(w(map[string]any{"path": "a"}), w(map[string]any{"path": "a"}))},
		{"write_project_files", fp(w(map[string]any{"path": "a", "encoding": "base64", "content": "!!notb64"}))},
		{"write_project_files", fp(w(map[string]any{"path": "a", "operation": "delete", "content": "x"}))},
		{"write_project_files", fp(w(map[string]any{"path": "a", "encoding": "latin1"}))},
		{"write_project_files", fp(w(map[string]any{"path": "a", "operation": "move"}))},
		{"write_project_files", map[string]any{"workspace_ref": "acme", "project_ref": "a/b", "files": []any{map[string]any{"path": "a"}}}},
		{"write_project_files", map[string]any{"workspace_ref": "acme", "project_ref": "site", "message": strings.Repeat("m", 501),
			"files": []any{map[string]any{"path": "a"}}}},
		{"write_project_files", map[string]any{"workspace_ref": "acme", "project_ref": "site", "branch": strings.Repeat("b", 201),
			"files": []any{map[string]any{"path": "a"}}}},
	}
	f := newFakeCompute(t)
	cs := mutSession(t, f)
	for i, c := range cases {
		res, err := call(t, cs, c.tool, c.args)
		if res != nil && res.IsError && err == nil && i >= 20 && i <= 21 {
			continue // enum values are refused by the input schema (isError result)
		}
		if rpcCode(err) != -32602 {
			t.Errorf("case %d %s: err = %v %v, want -32602", i, c.tool, err, res)
		}
	}
	if reqs := f.requests(); len(reqs) != 0 {
		t.Fatalf("refusals sent upstream: %+v", reqs)
	}
}

func TestPhase3UpstreamRefusalsPassThroughScrubbed(t *testing.T) {
	calls := []struct {
		tool, path string
		args       map[string]any
	}{
		{"create_workspace", "/foundry/workspaces", map[string]any{"name": "acme"}},
		{"create_project", "/foundry/workspaces/acme/projects", map[string]any{"workspace_ref": "acme", "name": "x"}},
		{"write_project_files", "/foundry/workspaces/acme/projects/x/files", map[string]any{
			"workspace_ref": "acme", "project_ref": "x", "files": []any{map[string]any{"path": "a"}}}},
	}
	for _, c := range calls {
		for _, status := range []int{403, 409, 422} {
			f := newFakeCompute(t)
			f.reply(c.path, status, `{"detail":"nope\u0007 token=pk_live_secretsecretsecret1234"}`)
			res, err := call(t, mutSession(t, f), c.tool, c.args)
			if err != nil || !res.IsError {
				t.Fatalf("%s %d: %v %+v", c.tool, status, err, res)
			}
			txt := resultText(res)
			if !strings.Contains(txt, "nope") || strings.Contains(txt, "pk_live_secretsecretsecret1234") || strings.Contains(txt, "\x07") {
				t.Fatalf("%s %d: not scrubbed: %q", c.tool, status, txt)
			}
		}
	}
}

func TestPhase3BadUpstreamBodyIsUnexpected(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/foundry/workspaces", 201, `[1]`)
	res, err := call(t, mutSession(t, f), "create_workspace", map[string]any{"name": "acme"})
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "unexpected") {
		t.Fatalf("%v %+v", err, res)
	}
}

func TestPhase3ToolsAreBehindTheKillSwitch(t *testing.T) {
	for _, tool := range listToolsWith(t, Deps{}) {
		switch tool.Name {
		case "create_workspace", "create_project", "write_project_files":
			t.Errorf("%s listed with mutations disabled", tool.Name)
		}
	}
	for _, tool := range listTools(t) {
		a := tool.Annotations
		switch tool.Name {
		case "create_workspace", "create_project":
			if a.ReadOnlyHint || a.DestructiveHint == nil || *a.DestructiveHint {
				t.Errorf("%s annotations %+v", tool.Name, a)
			}
		case "write_project_files":
			if a.ReadOnlyHint || a.DestructiveHint == nil || !*a.DestructiveHint {
				t.Errorf("%s annotations %+v", tool.Name, a)
			}
		}
	}
}

func TestPhase3MutationsAreRateLimited(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/foundry/workspaces", 201, `{"ref":"acme","name":"acme","owner":"u"}`)
	clk := &fakeClock{now: time.Unix(1_700_000_000, 0)}
	d := mutationDeps()
	d.MutationRate = limits.NewWindowLimiter(10, time.Minute, 100, clk.Now)
	cs := sessionWith(t, f, d)
	for i := range 10 {
		if res, err := call(t, cs, "create_workspace", map[string]any{"name": "acme"}); err != nil || res.IsError {
			t.Fatalf("call %d: %v %s", i, err, resultText(res))
		}
	}
	_, err := call(t, cs, "create_workspace", map[string]any{"name": "acme"})
	if rpcCode(err) != proxy.CodeRateLimited {
		t.Fatalf("err = %v", err)
	}
	if n := len(postsOf(f)); n != 10 {
		t.Fatalf("%d POSTs", n)
	}
}

func TestPhase3MutationSlots(t *testing.T) {
	f := newFakeCompute(t)
	entered := make(chan struct{}, 4)
	unblock := make(chan struct{})
	f.handle("/foundry/workspaces", func(w http.ResponseWriter, _ *http.Request) {
		entered <- struct{}{}
		<-unblock
		w.WriteHeader(201)
		_, _ = w.Write([]byte(`{"ref":"acme","name":"acme","owner":"u"}`))
	})
	d := mutationDeps()
	d.MutationSlots = limits.NewQuerySlots(2, 100*time.Millisecond)
	cs := sessionWith(t, f, d)
	var wg sync.WaitGroup
	for range 2 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			_, _ = call(t, cs, "create_workspace", map[string]any{"name": "acme"})
		}()
	}
	<-entered
	<-entered
	_, err := call(t, cs, "create_workspace", map[string]any{"name": "acme"})
	if rpcCode(err) != proxy.CodeTooManyQueries {
		t.Fatalf("err = %v", err)
	}
	close(unblock)
	wg.Wait()
}

func TestWriteProjectFilesTotalSizeIsBoundOnDecodedBytes(t *testing.T) {
	big := base64.StdEncoding.EncodeToString(make([]byte, 3<<20))
	in := writeProjectFilesArgs{WorkspaceRef: "acme", ProjectRef: "site", Files: []fileChange{
		{Path: "a", Encoding: "base64", Content: big}, {Path: "b", Encoding: "base64", Content: big}}}
	if _, err := buildFilesBody(in); rpcCode(err) != -32602 {
		t.Fatalf("err = %v, want -32602", err)
	}
	in.Files = in.Files[:1]
	if _, err := buildFilesBody(in); err != nil {
		t.Fatalf("3 MiB decoded refused: %v", err)
	}
	exact := writeProjectFilesArgs{WorkspaceRef: "acme", ProjectRef: "site", Files: []fileChange{
		{Path: "a", Content: strings.Repeat("x", maxFilesTotalBytes)}}}
	if _, err := buildFilesBody(exact); err != nil {
		t.Fatalf("exactly 4 MiB refused: %v", err)
	}
	exact.Files[0].Content += "x"
	if _, err := buildFilesBody(exact); rpcCode(err) != -32602 {
		t.Fatalf("4 MiB + 1 accepted: %v", err)
	}
}
