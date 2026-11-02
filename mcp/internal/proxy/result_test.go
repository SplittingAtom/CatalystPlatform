package proxy

import (
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"testing"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

func textOf(t *testing.T, r *mcp.CallToolResult) string {
	t.Helper()
	if len(r.Content) != 1 {
		t.Fatalf("content blocks = %d, want 1", len(r.Content))
	}
	tc, ok := r.Content[0].(*mcp.TextContent)
	if !ok {
		t.Fatalf("content[0] is %T", r.Content[0])
	}
	return tc.Text
}

func structured(t *testing.T, r *mcp.CallToolResult) string {
	t.Helper()
	raw, err := json.Marshal(r.StructuredContent)
	if err != nil {
		t.Fatalf("marshal structuredContent: %v", err)
	}
	return string(raw)
}

// The exact text the Python server returned for an unauthenticated call
// (captured from the live /mcp on 2026-10-18).
const pythonUnauthenticatedText = "{\n  \"error\": true,\n  \"status_code\": 401,\n  \"detail\": \"Not authenticated\"\n}"

func TestToolResultErrorTextIsByteCompatibleWithPython(t *testing.T) {
	r := ToolResult(Response{Status: http.StatusUnauthorized, Body: []byte(`{"detail":"Not authenticated"}`)})
	if !r.IsError {
		t.Fatalf("isError = false for 401")
	}
	if got := textOf(t, r); got != pythonUnauthenticatedText {
		t.Fatalf("text =\n%s\nwant\n%s", got, pythonUnauthenticatedText)
	}
	if got := structured(t, r); got != `{"status_code":401,"detail":"Not authenticated"}` {
		t.Fatalf("structuredContent = %s", got)
	}
}

func TestToolResult403(t *testing.T) {
	r := ToolResult(Response{Status: http.StatusForbidden, Body: []byte(`{"detail":"Permission denied: tables:read"}`)})
	if !r.IsError || !strings.Contains(textOf(t, r), `"detail": "Permission denied: tables:read"`) {
		t.Fatalf("403 result = %+v", r)
	}
	if got := structured(t, r); got != `{"status_code":403,"detail":"Permission denied: tables:read"}` {
		t.Fatalf("structuredContent = %s", got)
	}
}

func TestToolResultErrorDetailShapes(t *testing.T) {
	cases := map[string]struct {
		status int
		body   string
		want   string // structuredContent
	}{
		"validation list": {422, `{"detail":[{"loc":["body","sql"],"msg":"field required"}]}`,
			`{"status_code":422,"detail":[{"loc":["body","sql"],"msg":"field required"}]}`},
		"no detail key": {500, `{"message":"boom"}`, `{"status_code":500,"detail":{"message":"boom"}}`},
		"non-json":      {502, `Bad Gateway`, `{"status_code":502,"detail":{"raw":"Bad Gateway"}}`},
		"json array":    {400, `["a"]`, `{"status_code":400,"detail":["a"]}`},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			r := ToolResult(Response{Status: tc.status, Body: []byte(tc.body)})
			if !r.IsError {
				t.Fatalf("isError = false")
			}
			if got := structured(t, r); got != tc.want {
				t.Fatalf("structuredContent = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestToolResultSuccessShapes(t *testing.T) {
	cases := map[string]struct {
		body           string
		wantStructured string
		wantText       string
	}{
		"object keeps key order and unicode": {`{"z":1,"a":"é","n":[]}`,
			`{"z":1,"a":"é","n":[]}`, "{\n  \"z\": 1,\n  \"a\": \"é\",\n  \"n\": []\n}"},
		"list is wrapped":   {`[1,2]`, `{"result":[1,2]}`, "{\n  \"result\": [\n    1,\n    2\n  ]\n}"},
		"scalar is wrapped": {`true`, `{"result":true}`, "{\n  \"result\": true\n}"},
		"non-json":          {`plain text`, `{"raw":"plain text"}`, "{\n  \"raw\": \"plain text\"\n}"},
		"empty body":        {``, `{"raw":""}`, "{\n  \"raw\": \"\"\n}"},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			r := ToolResult(Response{Status: http.StatusOK, Body: []byte(tc.body)})
			if r.IsError {
				t.Fatalf("isError = true for 200")
			}
			if got := structured(t, r); got != tc.wantStructured {
				t.Fatalf("structuredContent = %s, want %s", got, tc.wantStructured)
			}
			if got := textOf(t, r); got != tc.wantText {
				t.Fatalf("text = %q, want %q", got, tc.wantText)
			}
		})
	}
}

func TestRawFallbackTruncatesTo2000Characters(t *testing.T) {
	long := strings.Repeat("ü", 2500)
	r := ToolResult(Response{Status: http.StatusOK, Body: []byte(long)})
	var got struct {
		Raw string `json:"raw"`
	}
	if err := json.Unmarshal([]byte(structured(t, r)), &got); err != nil {
		t.Fatal(err)
	}
	if n := utf8.RuneCountInString(got.Raw); n != 2000 {
		t.Fatalf("raw has %d characters, want 2000", n)
	}
}

func TestErrorIsAJSONRPCWireError(t *testing.T) {
	err := newError(CodeUpstreamTimeout, NameUpstreamTimeout, "no answer")
	var wire *jsonrpc.Error
	if !errors.As(err.Wire(), &wire) || wire.Code != CodeUpstreamTimeout {
		t.Fatalf("Wire() = %#v", err.Wire())
	}
	if !strings.HasPrefix(wire.Message, NameUpstreamTimeout) {
		t.Fatalf("message %q does not start with the name", wire.Message)
	}
}

func TestDeeplyNestedBodyFallsBackToCompactText(t *testing.T) {
	// 5000 levels (under encoding/json's 10000 nesting limit) indent to ~50 MB.
	body := `{"x":` + strings.Repeat(`[`, 5000) + "1" + strings.Repeat(`]`, 5000) + `}`
	if indentedSize([]byte(body)) <= maxIndentedTextBytes {
		t.Fatalf("test body does not cross the indentation budget")
	}
	r := ToolResult(Response{Status: http.StatusOK, Body: []byte(body)})
	if got := textOf(t, r); got != body {
		t.Fatalf("text is %d bytes, want the %d-byte compact body", len(got), len(body))
	}
	if structured(t, r) != body {
		t.Fatalf("structuredContent changed")
	}
}

func TestIndentedSizeIsAnUpperBound(t *testing.T) {
	for _, body := range []string{`{"z":1,"a":"é","n":[]}`, `[1,[2,{"k":"v, [x]"}]]`, `{"s":"a\"b{,"}`, `{}`, `true`} {
		if est, got := indentedSize([]byte(body)), len(indent([]byte(body))); est < got {
			t.Errorf("indentedSize(%s) = %d < actual %d", body, est, got)
		}
	}
}

func TestInvalidUTF8BodyUsesRawFallback(t *testing.T) {
	r := ToolResult(Response{Status: http.StatusOK, Body: []byte("{\"a\":\"\xff\"}")})
	if s := structured(t, r); !strings.HasPrefix(s, `{"raw":`) || !utf8.ValidString(s) {
		t.Fatalf("structuredContent = %q", s)
	}
}

func TestLocalErrorResultMatchesPythonShape(t *testing.T) {
	r := LocalErrorResult(http.StatusBadRequest, `only SELECT is allowed ("x")`)
	want := "{\n  \"error\": true,\n  \"status_code\": 400,\n  \"detail\": \"only SELECT is allowed (\\\"x\\\")\"\n}"
	if !r.IsError || textOf(t, r) != want {
		t.Fatalf("text = %q", textOf(t, r))
	}
	if structured(t, r) != `{"status_code":400,"detail":"only SELECT is allowed (\"x\")"}` {
		t.Fatalf("structured = %s", structured(t, r))
	}
}
