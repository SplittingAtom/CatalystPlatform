package foundrytools

import (
	"strings"
	"testing"
)

// CAT-248: open_cluster_stats answers exactly like get_capacity from the
// same one upstream call, with the capacity summary as its text block.
func TestOpenClusterStatsIsGetCapacityWithAUIResource(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/capacity", 200, capacityOK)
	res, err := call(t, session(t, f), "open_cluster_stats", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("open_cluster_stats: %v %s", err, resultText(res))
	}
	var out capacityOut
	structuredOf(t, res, &out)
	if !out.MetricsAvailable || out.Nodes == nil || out.CPU == nil || out.Memory == nil {
		t.Fatalf("out = %+v", out)
	}
	if text := resultText(res); !strings.Contains(text, "Cluster capacity:") {
		t.Errorf("summary = %s", text)
	}
	if reqs := f.requests(); len(reqs) != 1 || reqs[0].Path != "/capacity" {
		t.Fatalf("upstream requests = %+v", reqs)
	}
}

// Compute's all-zero answer (Prometheus down) is flagged, never shown as an
// empty cluster, on the dashboard's launch tool too.
func TestOpenClusterStatsFlagsUnavailableMetrics(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/capacity", 200, `{"nodes":{"ready":0,"total":0},"cpu":{"used":0,"total":0},"memory":{"used":0,"total":0},"volumes":{"count":0,"provisioned_gib":0}}`)
	res, err := call(t, session(t, f), "open_cluster_stats", nil)
	if err != nil || res.IsError {
		t.Fatalf("open_cluster_stats: %v %s", err, resultText(res))
	}
	var out capacityOut
	structuredOf(t, res, &out)
	if out.MetricsAvailable || out.Nodes != nil {
		t.Fatalf("out = %+v", out)
	}
	if text := resultText(res); !strings.Contains(text, "unavailable") {
		t.Errorf("summary = %s", text)
	}
}

func TestOpenClusterStatsUpstreamErrorIsAToolError(t *testing.T) {
	f := newFakeCompute(t)
	f.reply("/capacity", 503, `{"detail":"metrics backend down"}`)
	res, err := call(t, session(t, f), "open_cluster_stats", nil)
	if err != nil || !res.IsError {
		t.Fatalf("open_cluster_stats: %v %+v", err, res)
	}
	if res.StructuredContent != nil {
		t.Errorf("isError result carries structuredContent: %v", res.StructuredContent)
	}
}
