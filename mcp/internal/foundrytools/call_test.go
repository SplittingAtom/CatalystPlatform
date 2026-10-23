package foundrytools

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
)

func isInvalidParams(err error) bool {
	var we *jsonrpc.Error
	return errors.As(err, &we) && we.Code == jsonrpc.CodeInvalidParams
}

func TestCheckWorkspaceRef(t *testing.T) {
	for _, ok := range []string{"acme", "ml-lab", "a", "0x", "a.b_c-d", strings.Repeat("a", 100)} {
		if err := checkWorkspaceRef(ok); err != nil {
			t.Errorf("checkWorkspaceRef(%q) = %v", ok, err)
		}
	}
	for _, bad := range []string{"", "Acme", "-acme", ".acme", "_a", "a/b", "a b", "..", "a%2f", "a\x00", "é", strings.Repeat("a", 101)} {
		if err := checkWorkspaceRef(bad); !isInvalidParams(err) {
			t.Errorf("checkWorkspaceRef(%q) = %v, want InvalidParams", bad, err)
		}
	}
}

func TestCheckRepoRef(t *testing.T) {
	for _, ok := range []string{"site", "My_Repo.v2", "a-b"} {
		if err := checkRepoRef(ok); err != nil {
			t.Errorf("checkRepoRef(%q) = %v", ok, err)
		}
	}
	for _, bad := range []string{"acme/site", ".", "..", "a b", "a%2f", strings.Repeat("a", 101)} {
		if err := checkRepoRef(bad); !isInvalidParams(err) {
			t.Errorf("checkRepoRef(%q) = %v, want InvalidParams", bad, err)
		}
	}
}

func TestCheckRuntimeID(t *testing.T) {
	if err := checkRuntimeID(hostileID); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{"", "quota", "../../admin", strings.ToUpper(hostileID), strings.ReplaceAll(hostileID, "-", ""),
		"{" + hostileID + "}", "urn:uuid:" + hostileID, hostileID + "/health", hostileID + " "} {
		if err := checkRuntimeID(bad); !isInvalidParams(err) {
			t.Errorf("checkRuntimeID(%q) = %v, want InvalidParams", bad, err)
		}
	}
}

func failingGetRuntime(t *testing.T, detail string) string {
	t.Helper()
	f := newFakeCompute(t)
	raw, _ := json.Marshal(map[string]string{"detail": detail})
	f.reply("/runtimes/"+idA, 500, string(raw))
	res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || !res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	return resultText(res)
}

func TestFailureDetailIsCapped(t *testing.T) {
	text := failingGetRuntime(t, "boom "+strings.Repeat("x", 900_000)+" TAILMARK")
	if len(text) > maxFailureDetailBytes+1024 {
		t.Fatalf("failure text is %d bytes", len(text))
	}
	if !strings.Contains(text, "boom") || !strings.Contains(text, `"status_code": 500`) {
		t.Fatalf("head or status lost: %.200s", text)
	}
}

func TestFailureDetailIsCleanedAndScrubbed(t *testing.T) {
	text := failingGetRuntime(t, "bad \x1b[31mred\x1b[0m\x07 \u202e sk_live_abc password=hunter2 done")
	for _, banned := range []string{"\x1b", `\u001b`, "[31m", `\u0007`, "\u202e", `\u202e`, "sk_live_abc", "hunter2"} {
		if strings.Contains(text, banned) {
			t.Errorf("failure text contains %q: %s", banned, text)
		}
	}
	if !strings.Contains(text, "bad red") || !strings.Contains(text, "done") {
		t.Errorf("legitimate detail lost: %s", text)
	}
}

func TestFailureNonStringDetailIsStillCappedAndScrubbed(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/runtimes/"+idA, 422, `{"detail":[{"msg":"`+strings.Repeat("y", 1<<16)+` token=leaky"}]}`)
	res, err := call(t, session(t, f), "get_runtime", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || !res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	if text := resultText(res); len(text) > maxFailureDetailBytes+1024 || strings.Contains(text, "leaky") {
		t.Fatalf("len=%d", len(text))
	}
}
