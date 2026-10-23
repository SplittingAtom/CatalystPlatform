package foundrytools

import (
	"fmt"
	"strings"
	"testing"
)

type logsOut struct {
	WorkspaceRef string `json:"workspace_ref"`
	RuntimeID    string `json:"runtime_id"`
	Tail         int    `json:"tail"`
	Lines        int    `json:"lines"`
	Truncated    bool   `json:"truncated"`
	Logs         string `json:"logs"`
	Note         string `json:"note"`
}

// logsFake serves a visible Runtime idA of workspace acme plus the given
// /logs body (a plain string is wrapped as {"logs": ...}).
func logsFake(t *testing.T, logs string) *fakeCompute {
	t.Helper()
	f := newFakeCompute(t)
	f.replyJSON(t, "/runtimes/"+idA, detailFixture(idA, "acme/site"))
	f.replyJSON(t, "/runtimes/"+idA+"/logs", map[string]any{"logs": logs})
	return f
}

func getLogs(t *testing.T, f *fakeCompute, args map[string]any) (logsOut, string) {
	t.Helper()
	res, err := call(t, session(t, f), "get_runtime_logs", args)
	if err != nil || res.IsError {
		t.Fatalf("get_runtime_logs: %v %s", err, resultText(res))
	}
	var out logsOut
	structuredOf(t, res, &out)
	return out, resultText(res)
}

func logCalls(f *fakeCompute) []upstreamCall {
	var out []upstreamCall
	for _, rq := range f.requests() {
		if strings.HasSuffix(rq.Path, "/logs") {
			out = append(out, rq)
		}
	}
	return out
}

func TestGetRuntimeLogsTail(t *testing.T) {
	for _, tc := range []struct {
		name      string
		tail      any // nil = omitted
		wantQuery string
		wantTail  int
	}{
		{"default", nil, "tail=500", 500},
		{"explicit", 20, "tail=20", 20},
		{"explicit float integer", 7.0, "tail=7", 7},
		{"at the cap", 500, "tail=500", 500},
		{"above the cap is clamped", 5000, "tail=500", 500},
		{"far above the cap", 999999, "tail=500", 500},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := logsFake(t, "starting server\nlistening on :8888\n")
			args := map[string]any{"workspace_ref": "acme", "runtime_id": idA}
			if tc.tail != nil {
				args["tail"] = tc.tail
			}
			out, text := getLogs(t, f, args)
			if out.Tail != tc.wantTail || out.WorkspaceRef != "acme" || out.RuntimeID != idA {
				t.Fatalf("out = %+v", out)
			}
			if out.Logs != "starting server\nlistening on :8888\n" || out.Lines != 2 || out.Truncated || out.Note != "" {
				t.Fatalf("out = %+v", out)
			}
			if !strings.Contains(text, "listening on :8888") {
				t.Errorf("text block lacks the logs: %q", text)
			}
			calls := logCalls(f)
			if len(calls) != 1 || calls[0].Query != tc.wantQuery || calls[0].Method != "GET" {
				t.Fatalf("log calls = %+v, want query %q", calls, tc.wantQuery)
			}
			if calls[0].Authorization != "Bearer "+testKey && calls[0].APIKey != testKey {
				t.Errorf("caller credential not forwarded: %+v", calls[0])
			}
		})
	}
}

func TestGetRuntimeLogsRejectsBadArgumentsBeforeUpstream(t *testing.T) {
	f := logsFake(t, "x")
	cs := session(t, f)
	base := func(tail any) map[string]any {
		return map[string]any{"workspace_ref": "acme", "runtime_id": idA, "tail": tail}
	}
	for name, args := range map[string]map[string]any{
		"tail zero":         base(0),
		"tail negative":     base(-5),
		"tail string":       base("many"),
		"tail fraction":     base(1.5),
		"bad runtime id":    {"workspace_ref": "acme", "runtime_id": idA + "/health"},
		"upper-case id":     {"workspace_ref": "acme", "runtime_id": strings.ToUpper(idA)},
		"bad workspace_ref": {"workspace_ref": "ACME", "runtime_id": idA},
	} {
		res, err := call(t, cs, "get_runtime_logs", args)
		if !isInvalidParams(err) && (err != nil || !res.IsError) {
			t.Errorf("%s: err = %v res = %+v, want InvalidParams or a tool error", name, err, res)
		}
	}
	if res, err := call(t, cs, "get_runtime_logs", map[string]any{}); err != nil || !res.IsError {
		t.Errorf("missing arguments: %v %+v", err, res)
	}
	if reqs := f.requests(); len(reqs) != 0 {
		t.Fatalf("upstream called for invalid arguments: %+v", reqs)
	}
}

func TestGetRuntimeLogsTailZeroIsInvalidParams(t *testing.T) {
	for _, n := range []int{0, -1, -500} {
		if _, err := tailFor(&n, 500); !isInvalidParams(err) {
			t.Errorf("tailFor(%d) = %v, want InvalidParams", n, err)
		}
	}
	if got, err := tailFor(nil, 500); err != nil || got != 500 {
		t.Errorf("default = %d %v", got, err)
	}
	if got, err := tailFor(new(int), 0); !isInvalidParams(err) || got != 0 {
		t.Errorf("tailFor(0,0) = %d %v", got, err)
	}
}

func TestGetRuntimeLogsOutsideTheWorkspaceReadsNoLogs(t *testing.T) {
	for name, projectRef := range map[string]any{"other workspace": "other/site", "unattributed": nil, "prefix collision": "acme2/site"} {
		t.Run(name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.replyJSON(t, "/runtimes/"+idA, detailFixture(idA, projectRef))
			f.replyJSON(t, "/runtimes/"+idA+"/logs", map[string]any{"logs": "secret output"})
			res, err := call(t, session(t, f), "get_runtime_logs", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
			if err != nil || !res.IsError {
				t.Fatalf("%v %+v", err, res)
			}
			text := resultText(res)
			if !strings.Contains(text, "Workspace not found") || strings.Contains(text, "secret output") || res.StructuredContent != nil {
				t.Fatalf("text = %q structured = %v", text, res.StructuredContent)
			}
			if n := len(logCalls(f)); n != 0 {
				t.Fatalf("%d /logs calls for a Runtime outside the workspace", n)
			}
		})
	}
}

func TestGetRuntimeLogsPassesUpstreamErrorsThrough(t *testing.T) {
	for status, detail := range map[int]string{403: "Workspaces read access required", 404: "Workspace not found", 502: "Log read failed: boom"} {
		t.Run(fmt.Sprint(status), func(t *testing.T) {
			f := newFakeCompute(t)
			f.replyJSON(t, "/runtimes/"+idA, detailFixture(idA, "acme/site"))
			f.reply("/runtimes/"+idA+"/logs", status, `{"detail":"`+detail+`"}`)
			res, err := call(t, session(t, f), "get_runtime_logs", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
			if err != nil || !res.IsError {
				t.Fatalf("%v %+v", err, res)
			}
			text := resultText(res)
			if !strings.Contains(text, detail) || !strings.Contains(text, `"status_code": `+itoa(status)) {
				t.Fatalf("text = %s", text)
			}
		})
	}
	t.Run("detail 403 on the Runtime itself", func(t *testing.T) {
		f := newFakeCompute(t)
		f.reply("/runtimes/"+idA, 403, `{"detail":"Workspaces read access required"}`)
		res, err := call(t, session(t, f), "get_runtime_logs", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if err != nil || !res.IsError || !strings.Contains(resultText(res), "Workspaces read access required") {
			t.Fatalf("%v %+v", err, res)
		}
		if n := len(logCalls(f)); n != 0 {
			t.Fatalf("%d /logs calls", n)
		}
	})
}

func TestGetRuntimeLogsByteCapKeepsTheTail(t *testing.T) {
	var b strings.Builder
	b.WriteString("FIRST LINE\n")
	for b.Len() < 300<<10 {
		b.WriteString("0123456789 filler line of runtime output 0123456789\n")
	}
	b.WriteString("LAST LINE\n")
	f := logsFake(t, b.String())
	out, text := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA, "tail": 500})
	if len(out.Logs) > 1<<18 || len(out.Logs) == 0 {
		t.Fatalf("len(logs) = %d, want <= %d", len(out.Logs), 1<<18)
	}
	if !out.Truncated {
		t.Error("truncated = false")
	}
	if !strings.HasSuffix(out.Logs, "LAST LINE\n") || strings.Contains(out.Logs, "FIRST LINE") {
		t.Errorf("the tail was not the part kept: first=%q last=%q", out.Logs[:20], out.Logs[len(out.Logs)-20:])
	}
	if strings.Contains(text, "FIRST LINE") || len(text) > (1<<18)+64 {
		t.Errorf("text block not capped: %d bytes", len(text))
	}
	if out.Lines != strings.Count(out.Logs, "\n") {
		t.Errorf("lines = %d, want %d", out.Lines, strings.Count(out.Logs, "\n"))
	}
}

func TestGetRuntimeLogsLineCapKeepsNewestLines(t *testing.T) {
	// A compute that ignores tail must not widen the result.
	var b strings.Builder
	for i := 1; i <= 50; i++ {
		fmt.Fprintf(&b, "line %d\n", i)
	}
	f := logsFake(t, b.String())
	out, _ := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA, "tail": 3})
	if out.Logs != "line 48\nline 49\nline 50\n" || out.Lines != 3 || !out.Truncated || out.Tail != 3 {
		t.Fatalf("out = %+v", out)
	}
	// No trailing newline.
	f = logsFake(t, "a\nb\nc")
	out, _ = getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA, "tail": 2})
	if out.Logs != "b\nc" || out.Lines != 2 || !out.Truncated {
		t.Fatalf("out = %+v", out)
	}
}

func TestGetRuntimeLogsScrubsSecretsAndControlCharacters(t *testing.T) {
	jwt := "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.sig-abc_123"
	raw := "boot ok\n" +
		"calling with key pk_live_abcdef0123456789\n" +
		"Authorization: Bearer " + jwt + "\n" +
		"clone https://oauth2:ghp_tokenvalue@git.example/acme/site\n" +
		"DB_PASSWORD=hunter2\n" +
		"\x1b[31mred text\x1b[0m and \x07bell\x00nul\r\n" +
		"hdn: sk_live_zzzz9999\n"
	f := logsFake(t, raw)
	out, text := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	for _, banned := range []string{"pk_live_", "sk_live_", "eyJhbGci", jwt, "ghp_tokenvalue", "hunter2", "\x1b", "\x07", "\x00", "\r"} {
		if strings.Contains(out.Logs, banned) || strings.Contains(text, banned) {
			t.Errorf("output contains %q:\n%s", banned, out.Logs)
		}
	}
	for _, want := range []string{"boot ok", "[REDACTED]", "red text and bellnul", "Bearer [REDACTED]", "DB_PASSWORD=[REDACTED]"} {
		if !strings.Contains(out.Logs, want) {
			t.Errorf("logs lack %q:\n%s", want, out.Logs)
		}
	}
	if out.Truncated || out.Note != "" {
		t.Errorf("out = %+v", out)
	}
}

func TestGetRuntimeLogsSentinels(t *testing.T) {
	for _, tc := range []struct{ name, body, wantNote string }{
		{"no pod", "No pod running.", "no running pod"},
		{"read failure", "Failed to read logs: Forbidden", "could not read"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := logsFake(t, tc.body)
			out, text := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
			if out.Logs != tc.body || out.Lines != 1 || out.Truncated || !strings.Contains(out.Note, tc.wantNote) {
				t.Fatalf("out = %+v", out)
			}
			if !strings.Contains(text, tc.body) {
				t.Errorf("text = %q", text)
			}
		})
	}
	t.Run("a sentinel inside real logs is plain output", func(t *testing.T) {
		f := logsFake(t, "boot\nNo pod running.\n")
		out, _ := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if out.Note != "" || out.Lines != 2 {
			t.Fatalf("out = %+v", out)
		}
	})
	t.Run("a log that merely starts with the sentinel text is ordinary output", func(t *testing.T) {
		f := logsFake(t, "Failed to read logs\nreal line 2")
		out, _ := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if out.Note != "" || out.Lines != 2 || out.Truncated || out.Logs != "Failed to read logs\nreal line 2" {
			t.Fatalf("out = %+v", out)
		}
	})
	t.Run("an ordinary log that starts with the sentinel still honours tail", func(t *testing.T) {
		f := logsFake(t, "Failed to read logs\nreal line 2")
		out, _ := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA, "tail": 1})
		if out.Note != "" || out.Lines != 1 || !out.Truncated || out.Logs != "real line 2" {
			t.Fatalf("out = %+v", out)
		}
	})
	t.Run("a single unrelated line that shares a prefix is ordinary output", func(t *testing.T) {
		f := logsFake(t, "Failed to read logsfile config.yaml")
		out, _ := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if out.Note != "" || out.Lines != 1 {
			t.Fatalf("out = %+v", out)
		}
	})
	t.Run("sentinel with trailing punctuation and whitespace", func(t *testing.T) {
		for _, body := range []string{"Failed to read logs.\n", "  No pod running  ", "Failed to read logs"} {
			f := logsFake(t, body)
			out, _ := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
			if out.Note == "" {
				t.Errorf("body %q: no note, out = %+v", body, out)
			}
		}
	})
	t.Run("empty logs", func(t *testing.T) {
		f := logsFake(t, "")
		out, text := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if out.Logs != "" || out.Lines != 0 || out.Truncated || out.Note != "" || text == "" {
			t.Fatalf("out = %+v text = %q", out, text)
		}
	})
}

func TestDecodeLogsShapes(t *testing.T) {
	for name, tc := range map[string]struct{ body, want string }{
		"object":      {`{"logs":"a\nb\n"}`, "a\nb\n"},
		"empty logs":  {`{"logs":""}`, ""},
		"json string": {`"a\nb"`, "a\nb"},
		"plain text":  {"a\nb\n", "a\nb\n"},
		"no logs key": {`{"other":1}`, `{"other":1}`},
		"null logs":   {`{"logs":null}`, `{"logs":null}`},
	} {
		if got := decodeLogs([]byte(tc.body)); got != tc.want {
			t.Errorf("%s: decodeLogs(%q) = %q, want %q", name, tc.body, got, tc.want)
		}
	}
}

func TestGetRuntimeLogsPlainTextUpstreamBody(t *testing.T) {
	f := newFakeCompute(t)
	f.replyJSON(t, "/runtimes/"+idA, detailFixture(idA, "acme/site"))
	f.reply("/runtimes/"+idA+"/logs", 200, "plain one\nplain two Bearer abc.def\n")
	out, _ := getLogs(t, f, map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if out.Lines != 2 || !strings.Contains(out.Logs, "plain two Bearer [REDACTED]") {
		t.Fatalf("out = %+v", out)
	}
}

func TestLogsToolAnnotations(t *testing.T) {
	for _, tool := range listTools(t) {
		if tool.Name != "get_runtime_logs" {
			continue
		}
		a := tool.Annotations
		if a == nil || !a.ReadOnlyHint || !a.IdempotentHint || a.OpenWorldHint == nil || *a.OpenWorldHint ||
			a.DestructiveHint == nil || *a.DestructiveHint {
			t.Fatalf("annotations = %+v", a)
		}
		return
	}
	t.Fatal("get_runtime_logs is not registered")
}

func TestLastLinesAndCountLines(t *testing.T) {
	for _, tc := range []struct {
		in        string
		n         int
		want      string
		cut       bool
		wantLines int
	}{
		{"", 3, "", false, 0},
		{"a", 3, "a", false, 1},
		{"a\n", 1, "a\n", false, 1},
		{"a\nb\nc\n", 2, "b\nc\n", true, 2},
		{"a\nb\nc", 1, "c", true, 1},
		{"a\n\n\n", 2, "\n\n", true, 2},
	} {
		got, cut := lastLines(tc.in, tc.n)
		if got != tc.want || cut != tc.cut || countLines(got) != tc.wantLines {
			t.Errorf("lastLines(%q,%d) = %q,%v (%d lines), want %q,%v (%d)", tc.in, tc.n, got, cut, countLines(got), tc.want, tc.cut, tc.wantLines)
		}
	}
}
