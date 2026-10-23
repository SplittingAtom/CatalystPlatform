package foundrytools

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
)

type metricsOut struct {
	WorkspaceRef string         `json:"workspace_ref"`
	RuntimeID    string         `json:"runtime_id"`
	Status       string         `json:"status"`
	Metrics      map[string]any `json:"metrics"`
	Usage        map[string]any `json:"usage"`
	MetricsError string         `json:"metrics_error"`
	UsageError   string         `json:"usage_error"`
}

const (
	metricsOK = `{"cpu_millicores":12.5,"memory_mib":412.3,"cpus":1.0,"memory_mb":2048}`
	usageOK   = `{"runtime_id":"` + idA + `","slug":"acme-site-dev-x7k2","reaction_id":null,"correlation_id":null,
		"state":"succeeded","exit_code":0,"runtime_minutes":7.5,
		"tokens":{"requests":3,"prompt_tokens":1200,"completion_tokens":300,"total_tokens":1500}}`
)

func metricsFake(t *testing.T, projectRef any) *fakeCompute {
	t.Helper()
	f := newFakeCompute(t)
	f.replyJSON(t, "/runtimes/"+idA, detailFixture(idA, projectRef))
	return f
}

func callMetrics(t *testing.T, f *fakeCompute) (metricsOut, string) {
	t.Helper()
	res, err := call(t, session(t, f), "get_runtime_metrics", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || res.IsError {
		t.Fatalf("get_runtime_metrics: %v %s", err, resultText(res))
	}
	var out metricsOut
	structuredOf(t, res, &out)
	raw, _ := json.Marshal(res.StructuredContent)
	return out, string(raw) + "\n" + resultText(res)
}

func TestGetRuntimeMetricsMergesMetricsAndUsage(t *testing.T) {
	f := metricsFake(t, "acme/site")
	f.reply("/runtimes/"+idA+"/metrics", 200, metricsOK)
	f.reply("/runtimes/"+idA+"/usage", 200, usageOK)
	out, all := callMetrics(t, f)
	if out.WorkspaceRef != "acme" || out.RuntimeID != idA || out.Status != "ready" || out.MetricsError != "" || out.UsageError != "" {
		t.Fatalf("out = %+v", out)
	}
	m := out.Metrics
	if m["cpu_millicores"] != 12.5 || m["memory_mib"] != 412.3 || m["cpus"] != 1.0 || m["memory_mb"] != 2048.0 {
		t.Fatalf("metrics = %v", m)
	}
	u := out.Usage
	tk, _ := u["tokens"].(map[string]any)
	if u["runtime_minutes"] != 7.5 || u["state"] != "succeeded" || u["exit_code"] != 0.0 ||
		tk["requests"] != 3.0 || tk["prompt_tokens"] != 1200.0 || tk["completion_tokens"] != 300.0 || tk["total_tokens"] != 1500.0 {
		t.Fatalf("usage = %v", u)
	}
	if !strings.Contains(all, "1500 tokens") || !strings.Contains(all, "12.5 millicores") {
		t.Errorf("summary missing numbers: %s", all)
	}
	reqs := f.requests()
	if len(reqs) != 3 || reqs[0].Path != "/runtimes/"+idA || reqs[1].Path != "/runtimes/"+idA+"/metrics" ||
		reqs[2].Path != "/runtimes/"+idA+"/usage" {
		t.Fatalf("upstream requests = %+v", reqs)
	}
	for _, rq := range reqs {
		if rq.Method != "GET" || rq.Query != "" {
			t.Errorf("request = %+v", rq)
		}
		if rq.APIKey != testKey && rq.Authorization != "Bearer "+testKey {
			t.Errorf("request does not carry the caller's credential: %+v", rq)
		}
	}
}

func TestGetRuntimeMetricsDegradesWhenOneHalfFails(t *testing.T) {
	t.Run("metrics 500", func(t *testing.T) {
		f := metricsFake(t, "acme/site")
		f.handle("/runtimes/"+idA+"/metrics", func(w http.ResponseWriter, _ *http.Request) {
			w.WriteHeader(500)
			_, _ = w.Write([]byte("Internal Server Error"))
		})
		f.reply("/runtimes/"+idA+"/usage", 200, usageOK)
		out, _ := callMetrics(t, f)
		if out.Metrics != nil || out.Usage == nil || !strings.Contains(out.MetricsError, "metrics unavailable") ||
			!strings.Contains(out.MetricsError, "500") || out.UsageError != "" {
			t.Fatalf("out = %+v", out)
		}
	})
	t.Run("usage 403", func(t *testing.T) {
		f := metricsFake(t, "acme/site")
		f.reply("/runtimes/"+idA+"/metrics", 200, metricsOK)
		f.reply("/runtimes/"+idA+"/usage", 403, `{"detail":"not your runtime"}`)
		out, _ := callMetrics(t, f)
		if out.Usage != nil || out.Metrics == nil || !strings.Contains(out.UsageError, "403: not your runtime") || out.MetricsError != "" {
			t.Fatalf("out = %+v", out)
		}
	})
	t.Run("usage not an object", func(t *testing.T) {
		f := metricsFake(t, "acme/site")
		f.reply("/runtimes/"+idA+"/metrics", 200, metricsOK)
		f.reply("/runtimes/"+idA+"/usage", 200, `[1,2]`)
		out, _ := callMetrics(t, f)
		if out.Usage != nil || !strings.Contains(out.UsageError, "unexpected response") {
			t.Fatalf("out = %+v", out)
		}
	})
}

func TestGetRuntimeMetricsBothFailingIsAnError(t *testing.T) {
	f := metricsFake(t, "acme/site")
	f.reply("/runtimes/"+idA+"/metrics", 500, `{"detail":"metrics-server down"}`)
	f.reply("/runtimes/"+idA+"/usage", 403, `{"detail":"not your runtime"}`)
	res, err := call(t, session(t, f), "get_runtime_metrics", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
	if err != nil || !res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	text := resultText(res)
	if !strings.Contains(text, "metrics unavailable: upstream status 500: metrics-server down") ||
		!strings.Contains(text, "usage unavailable: upstream status 403: not your runtime") {
		t.Fatalf("text = %s", text)
	}
	if res.StructuredContent != nil {
		t.Fatalf("structuredContent on error: %v", res.StructuredContent)
	}
}

// /metrics has no authorization of its own (contract §4.1): the Runtime
// must be visible in the workspace before it is requested at all.
func TestGetRuntimeMetricsGatedOnVisibility(t *testing.T) {
	notFound := func() string {
		f := newFakeCompute(t)
		f.reply("/runtimes/"+idA, 404, `{"detail":"Workspace not found"}`)
		res, err := call(t, session(t, f), "get_runtime_metrics", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if err != nil || !res.IsError {
			t.Fatalf("%v %+v", err, res)
		}
		return resultText(res)
	}()
	for name, projectRef := range map[string]any{"other workspace": "other/site", "unattributed": nil, "prefix collision": "acme2/site"} {
		t.Run(name, func(t *testing.T) {
			f := metricsFake(t, projectRef)
			f.reply("/runtimes/"+idA+"/metrics", 200, metricsOK)
			f.reply("/runtimes/"+idA+"/usage", 200, usageOK)
			res, err := call(t, session(t, f), "get_runtime_metrics", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
			if err != nil || !res.IsError || resultText(res) != notFound {
				t.Fatalf("%v %q, want %q", err, resultText(res), notFound)
			}
			if res.StructuredContent != nil {
				t.Fatalf("structuredContent leaked: %v", res.StructuredContent)
			}
			for _, rq := range f.requests() {
				if strings.HasSuffix(rq.Path, "/metrics") || strings.HasSuffix(rq.Path, "/usage") {
					t.Fatalf("%s requested for a Runtime outside the workspace", rq.Path)
				}
			}
		})
	}
	t.Run("upstream 404 on the detail", func(t *testing.T) {
		f := newFakeCompute(t)
		f.reply("/runtimes/"+idA, 404, `{"detail":"Workspace not found"}`)
		f.reply("/runtimes/"+idA+"/metrics", 200, metricsOK)
		_, _ = call(t, session(t, f), "get_runtime_metrics", map[string]any{"workspace_ref": "acme", "runtime_id": idA})
		if reqs := f.requests(); len(reqs) != 1 {
			t.Fatalf("requests = %+v", reqs)
		}
	})
}

func TestGetRuntimeMetricsRejectsBadArgumentsBeforeAnyCall(t *testing.T) {
	f := newFakeCompute(t)
	cs := session(t, f)
	for _, args := range []map[string]any{
		{"workspace_ref": "acme", "runtime_id": "not-a-uuid"},
		{"workspace_ref": "acme", "runtime_id": strings.ToUpper(idA)},
		{"workspace_ref": "acme", "runtime_id": idA + "/../quota"},
		{"workspace_ref": "Acme!", "runtime_id": idA},
	} {
		if _, err := call(t, cs, "get_runtime_metrics", args); !isInvalidParams(err) {
			t.Errorf("%v: err = %v, want InvalidParams", args, err)
		}
	}
	if n := len(f.requests()); n != 0 {
		t.Fatalf("invalid arguments reached the upstream %d times", n)
	}
}

// Strip's deny-list would eat every *token* key; the projection is an
// allow-list instead, so the counts survive and nothing else does.
func TestGetRuntimeMetricsProjectsOnlyAllowlistedFields(t *testing.T) {
	f := metricsFake(t, "acme/site")
	f.reply("/runtimes/"+idA+"/metrics", 200, `{"cpu_millicores":3,"memory_mib":10,"cpus":0.5,"memory_mb":512,
		"sampled_at":"2026-10-23T10:00:00Z","api_key":"pk_live_metricsleak","pod":"catalyst-ws-acme-x","node":"compute2"}`)
	f.reply("/runtimes/"+idA+"/usage", 200, `{"runtime_minutes":1.5,"state":"pk_live_stateleak","exit_code":1,
		"token":"hunter2","api_key":"sk_live_abc","secret_x":"s3cr3t","access_token":"eyJhbGciOi.abc.def",
		"reaction_id":"r-1","slug":"acme-site-dev-x7k2","note":"pk_live_notekey",
		"tokens":{"requests":2,"prompt_tokens":10,"completion_tokens":5,"total_tokens":15,
			"token":"hunter2","secret_y":"zzz","api_key":"pk_live_nested"}}`)
	out, all := callMetrics(t, f)
	for _, banned := range []string{"pk_live_", "sk_live_", "hunter2", "s3cr3t", "secret_", "api_key", "eyJhbGci",
		"reaction_id", "r-1", "catalyst-ws-", "compute2", "pod", "node", "note", "zzz", "access_token", "acme-site-dev-x7k2"} {
		if strings.Contains(all, banned) {
			t.Errorf("output contains %q:\n%s", banned, all)
		}
	}
	tk, _ := out.Usage["tokens"].(map[string]any)
	if len(tk) != 4 || tk["prompt_tokens"] != 10.0 || tk["completion_tokens"] != 5.0 || tk["total_tokens"] != 15.0 || tk["requests"] != 2.0 {
		t.Fatalf("token counts = %v", tk)
	}
	if out.Usage["runtime_minutes"] != 1.5 || out.Usage["exit_code"] != 1.0 {
		t.Fatalf("usage = %v", out.Usage)
	}
	if len(out.Metrics) != 5 || out.Metrics["sampled_at"] != "2026-10-23T10:00:00Z" {
		t.Fatalf("metrics = %v", out.Metrics)
	}
}

func TestGetRuntimeMetricsIgnoresMalformedNumbers(t *testing.T) {
	f := metricsFake(t, "acme/site")
	f.reply("/runtimes/"+idA+"/metrics", 200, `{"cpu_millicores":"12","memory_mib":null,"memory_mb":1.5}`)
	f.reply("/runtimes/"+idA+"/usage", 200, `{"tokens":{"total_tokens":"many"}}`)
	out, _ := callMetrics(t, f)
	if len(out.Metrics) != 0 || out.Usage["tokens"] != nil {
		t.Fatalf("out = %+v", out)
	}
}

func TestProjectUsageWithoutTokens(t *testing.T) {
	u := projectUsage(map[string]any{"runtime_minutes": 2.0, "tokens": "nope"})
	if u.Tokens != nil || u.RuntimeMinutes == nil || *u.RuntimeMinutes != 2 {
		t.Fatalf("u = %+v", u)
	}
}
