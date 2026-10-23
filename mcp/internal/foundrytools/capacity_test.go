package foundrytools

import (
	"strings"
	"testing"
)

type capacityOut struct {
	MetricsAvailable bool           `json:"metrics_available"`
	Nodes            map[string]any `json:"nodes"`
	CPU              map[string]any `json:"cpu"`
	Memory           map[string]any `json:"memory"`
	Volumes          map[string]any `json:"volumes"`
}

const capacityOK = `{"query":"cluster_capacity","nodes":{"ready":4,"total":4},
	"cpu":{"used":3.21,"total":32.0,"unit":"cores","percent":10.0},
	"memory":{"used":41.3,"total":125.4,"unit":"GiB","percent":32.9},
	"volumes":{"count":13,"provisioned_gib":120.0}}`

func callCapacity(t *testing.T, f *fakeCompute, args map[string]any) (capacityOut, string) {
	t.Helper()
	res, err := call(t, session(t, f), "get_capacity", args)
	if err != nil || res.IsError {
		t.Fatalf("get_capacity: %v %s", err, resultText(res))
	}
	var out capacityOut
	structuredOf(t, res, &out)
	return out, resultText(res)
}

func TestGetCapacityHappyPath(t *testing.T) {
	for name, args := range map[string]map[string]any{"nil arguments": nil, "empty object": {}} {
		t.Run(name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.reply("/capacity", 200, capacityOK)
			out, text := callCapacity(t, f, args)
			if !out.MetricsAvailable || out.Nodes["ready"] != 4.0 || out.Nodes["total"] != 4.0 ||
				out.CPU["used"] != 3.21 || out.CPU["total"] != 32.0 || out.CPU["unit"] != "cores" || out.CPU["percent"] != 10.0 ||
				out.Memory["used"] != 41.3 || out.Memory["total"] != 125.4 || out.Memory["unit"] != "GiB" || out.Memory["percent"] != 32.9 ||
				out.Volumes["count"] != 13.0 || out.Volumes["provisioned_gib"] != 120.0 {
				t.Fatalf("out = %+v", out)
			}
			if !strings.Contains(text, "4 of 4 nodes ready") || !strings.Contains(text, "CPU 3.21 of 32 cores") {
				t.Errorf("summary = %s", text)
			}
			reqs := f.requests()
			if len(reqs) != 1 || reqs[0].Method != "GET" || reqs[0].Path != "/capacity" || reqs[0].Query != "" {
				t.Fatalf("upstream requests = %+v", reqs)
			}
			if rq := reqs[0]; rq.APIKey != testKey && rq.Authorization != "Bearer "+testKey {
				t.Errorf("request does not carry the caller's credential: %+v", rq)
			}
		})
	}
}

func TestGetCapacityMetricsAvailable(t *testing.T) {
	tests := []struct {
		name     string
		body     string
		want     bool
		wantText string // substring of the summary when unavailable
		notText  string
	}{
		{"all zeros (Prometheus down)", `{"query":"cluster_capacity","nodes":{"ready":0,"total":0},"cpu":{"used":0,"total":0,"unit":"cores","percent":0},
			"memory":{"used":0,"total":0,"unit":"GiB","percent":0},"volumes":{"count":0,"provisioned_gib":0}}`, false, "Prometheus", ""},
		{"zero nodes but other numbers", `{"nodes":{"ready":0,"total":0},"cpu":{"used":1,"total":2}}`, false, "Prometheus", ""},
		{"nodes missing", `{"cpu":{"used":1,"total":2}}`, false, "capacity rollup unavailable", "Prometheus"},
		{"node total not a number", `{"nodes":{"ready":1,"total":"4"}}`, false, "capacity rollup unavailable", "Prometheus"},
		{"one node", `{"nodes":{"ready":1,"total":1}}`, true, "", ""},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.reply("/capacity", 200, tt.body)
			res, err := call(t, session(t, f), "get_capacity", nil)
			if err != nil || res.IsError {
				t.Fatalf("get_capacity: %v %s", err, resultText(res))
			}
			var out map[string]any
			structuredOf(t, res, &out)
			text := resultText(res)
			if got, _ := out["metrics_available"].(bool); got != tt.want {
				t.Fatalf("metrics_available = %v, want %v", got, tt.want)
			}
			if tt.want {
				return
			}
			for _, k := range []string{"nodes", "cpu", "memory", "volumes"} {
				if _, ok := out[k]; ok {
					t.Errorf("placeholder section %q emitted while unavailable: %v", k, out)
				}
			}
			if !strings.Contains(text, "unavailable") || !strings.Contains(text, tt.wantText) {
				t.Errorf("summary = %s, want it to contain %q", text, tt.wantText)
			}
			if tt.notText != "" && strings.Contains(text, tt.notText) {
				t.Errorf("summary asserts %q without evidence: %s", tt.notText, text)
			}
		})
	}
}

func TestGetCapacityDropsUnknownFields(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/capacity", 200, `{"nodes":{"ready":1,"total":1,"names":["compute1.internal"],"token":"t0k"},
		"cpu":{"used":1,"total":2,"unit":"cores","percent":50,"api_key":"pk_live_leak"},
		"prometheus_url":"http://10.0.0.9:9090","secret":"s3cret","registry_password":"pw"}`)
	out, text := callCapacity(t, f, nil)
	if _, ok := out.Nodes["names"]; ok || strings.Contains(text, "compute1.internal") || strings.Contains(text, "pk_live_leak") ||
		strings.Contains(text, "10.0.0.9") || strings.Contains(text, "s3cret") || strings.Contains(text, "t0k") || strings.Contains(text, "pw\"") {
		t.Errorf("unlisted fields leaked: %s", text)
	}
}

func TestGetCapacityUnexpectedBodiesDoNotPanic(t *testing.T) {
	for name, body := range map[string]string{"array": `[]`, "null": `null`, "truncated": `{"nodes":`, "string": `"x"`, "empty": ``} {
		t.Run(name, func(t *testing.T) {
			f := newFakeCompute(t)
			f.reply("/capacity", 200, body)
			res, err := call(t, session(t, f), "get_capacity", nil)
			if err != nil || !res.IsError || !strings.Contains(resultText(res), "unexpected /capacity response") {
				t.Fatalf("err = %v res = %+v", err, res)
			}
		})
	}
}

func TestGetCapacityUpstreamErrorPassesThrough(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/capacity", 503, `{"detail":"Service Unavailable"}`)
	res, err := call(t, session(t, f), "get_capacity", nil)
	if err != nil || !res.IsError || !strings.Contains(resultText(res), "503") || !strings.Contains(resultText(res), "Service Unavailable") {
		t.Fatalf("err = %v res = %+v", err, res)
	}
}
