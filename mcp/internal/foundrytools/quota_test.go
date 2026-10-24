package foundrytools

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

func callQuota(t *testing.T, f *fakeCompute, args map[string]any) (*mcp.CallToolResult, error) {
	t.Helper()
	return call(t, session(t, f), "get_quota", args)
}

func TestGetQuotaShapes(t *testing.T) {
	tests := []struct {
		name, body string
		unlimited  bool
		remaining  map[string]any
		running    map[string]any
		summary    string
	}{
		{name: "admin unlimited",
			body:      `{"unlimited":true,"limits":{"development":0,"application":0,"agent":0,"model":0},"running":{"development":0,"application":3,"agent":0,"model":1},"pause":{"enabled":false,"max_minutes":60}}`,
			unlimited: true,
			remaining: map[string]any{"development": nil, "application": nil, "model": nil},
			running:   map[string]any{"development": 0.0, "application": 3.0, "model": 1.0},
			summary:   "application 3 running (no limit)"},
		{name: "member with limits",
			body:      `{"unlimited":false,"limits":{"development":3,"application":5,"agent":5,"model":12},"running":{"development":1,"application":3,"agent":0,"model":0},"pause":{"enabled":true,"max_minutes":30}}`,
			remaining: map[string]any{"development": 2.0, "application": 2.0, "model": 12.0},
			running:   map[string]any{"development": 1.0, "application": 3.0, "model": 0.0},
			summary:   "application 3/5 running"},
		{name: "over the cap is never negative, zero limit is unlimited",
			body:      `{"unlimited":false,"limits":{"development":3,"application":0,"agent":5,"model":12},"running":{"development":7,"application":9,"agent":5,"model":0},"pause":{"enabled":false,"max_minutes":60}}`,
			remaining: map[string]any{"development": 0.0, "application": nil, "model": 12.0},
			running:   map[string]any{"development": 7.0, "application": 9.0, "model": 0.0},
			summary:   "development 7/3 running"},
		{name: "garbage values degrade to null",
			body:      `{"unlimited":"yes","limits":{"development":-1,"application":"x","agent":2.5},"running":null,"pause":[]}`,
			remaining: map[string]any{"development": nil, "application": nil, "model": nil},
			running:   map[string]any{"development": nil, "application": nil, "model": nil},
			summary:   "Quota:"},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.reply("/runtimes/quota", 200, tc.body)
			res, err := callQuota(t, f, map[string]any{"workspace_ref": "acme"})
			if err != nil || res.IsError {
				t.Fatalf("get_quota: %v %s", err, resultText(res))
			}
			var out map[string]any
			structuredOf(t, res, &out)
			if out["workspace_ref"] != "acme" || out["unlimited"] != tc.unlimited {
				t.Fatalf("out = %v", out)
			}
			for key, want := range map[string]map[string]any{"remaining": tc.remaining, "running": tc.running} {
				got, _ := out[key].(map[string]any)
				for typ, w := range want {
					if got[typ] != w {
						t.Errorf("%s.%s = %v, want %v", key, typ, got[typ], w)
					}
				}
				if _, has := got["agent"]; has {
					t.Errorf("%s.agent projected: Foundry Agents are out of scope", key)
				}
			}
			if !strings.Contains(resultText(res), tc.summary) {
				t.Errorf("summary lacks %q: %s", tc.summary, resultText(res))
			}
			reqs := f.requests()
			if len(reqs) != 1 || reqs[0].Path != "/runtimes/quota" || reqs[0].Query != "" || reqs[0].Method != "GET" {
				t.Fatalf("upstream requests = %+v", reqs)
			}
		})
	}
}

func TestGetQuotaPauseAndLimits(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/runtimes/quota", 200, `{"unlimited":false,"limits":{"development":3,"application":5,"agent":5,"model":12},
		"running":{},"pause":{"enabled":true,"max_minutes":30,"internal":"x"},"max_workspaces":9,"user_id":"u"}`)
	res, err := callQuota(t, f, map[string]any{"workspace_ref": "acme"})
	if err != nil || res.IsError {
		t.Fatalf("%v %s", err, resultText(res))
	}
	var out map[string]any
	structuredOf(t, res, &out)
	pause, _ := out["pause"].(map[string]any)
	limits, _ := out["limits"].(map[string]any)
	if pause["enabled"] != true || pause["max_minutes"] != 30.0 || len(pause) != 2 {
		t.Errorf("pause = %v", pause)
	}
	if limits["model"] != 12.0 || len(out) != 6 {
		t.Errorf("limits = %v, keys = %d", limits, len(out))
	}
	raw, _ := json.Marshal(out)
	if strings.Contains(string(raw), "user_id") || strings.Contains(string(raw), "max_workspaces") {
		t.Errorf("smuggled field leaked: %s", raw)
	}
}

func TestGetQuotaForwardsCredentialAndPassesFailuresThrough(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/runtimes/quota", 403, `{"detail":"Workspaces module is not enabled for you"}`)
	res, err := callQuota(t, f, map[string]any{"workspace_ref": "acme"})
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "403") ||
		!strings.Contains(resultText(res), "Workspaces module is not enabled") {
		t.Fatalf("res = %+v err = %v text = %s", res, err, resultText(res))
	}
	reqs := f.requests()
	if len(reqs) != 1 || (reqs[0].APIKey != testKey && reqs[0].Authorization != "Bearer "+testKey) {
		t.Fatalf("credential not forwarded: %+v", reqs)
	}
}

func TestGetQuotaMalformedBodies(t *testing.T) {
	for _, body := range []string{`not json`, `null`, `[1]`, `"x"`, ``} {
		f := newFakeCompute(t)
		f.reply("/runtimes/quota", 200, body)
		res, err := callQuota(t, f, map[string]any{"workspace_ref": "acme"})
		if err != nil || !res.IsError || !strings.Contains(resultText(res), "unexpected /runtimes/quota response") {
			t.Errorf("body %q: res = %+v err = %v", body, res, err)
		}
	}
}

func TestGetQuotaRejectsInvalidWorkspaceRef(t *testing.T) {
	for _, ref := range []string{"", "Acme", "../x", "a b", "-x", strings.Repeat("a", 101)} {
		f := newFakeCompute(t)
		f.reply("/runtimes/quota", 200, `{}`)
		_, err := callQuota(t, f, map[string]any{"workspace_ref": ref})
		if err == nil || !strings.Contains(err.Error(), "workspace_ref") {
			t.Errorf("ref %q: err = %v", ref, err)
		}
		if n := len(f.requests()); n != 0 {
			t.Errorf("ref %q: %d upstream calls", ref, n)
		}
	}
}
