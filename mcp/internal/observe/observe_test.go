package observe_test

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/testutil"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/observe"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const (
	traceID  = "4bf92f3577b34da6a3ce929d0e0e4736"
	parentID = "00f067aa0ba902b7"
	sentinel = "SENTINEL_ARGUMENT_9f1c"
)

type harness struct {
	cs       *mcp.ClientSession
	metrics  *observe.Metrics
	reg      *prometheus.Registry
	logs     *bytes.Buffer
	upstream atomic.Value // http.Header seen upstream
	status   atomic.Int32
}

func newHarness(t *testing.T) *harness {
	t.Helper()
	h := &harness{logs: &bytes.Buffer{}, reg: prometheus.NewRegistry()}
	h.status.Store(http.StatusOK)
	logger := slog.New(slog.NewJSONHandler(h.logs, nil))
	h.metrics = observe.NewMetrics(h.reg)
	h.metrics.KnowTools("query_sql")
	shutdown, err := observe.SetupTracing(context.Background(), func(string) string { return "" })
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = shutdown(context.Background()) })

	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h.upstream.Store(r.Header.Clone())
		w.WriteHeader(int(h.status.Load()))
		_, _ = io.WriteString(w, `{"ok":true}`)
	}))
	t.Cleanup(api.Close)
	client := proxy.New(proxy.Options{BaseURL: api.URL, Timeout: time.Second, MaxResponseBytes: 1 << 20,
		Logger: slog.New(slog.NewTextHandler(io.Discard, nil)), UserAgent: "t"})

	server := mcp.NewServer(&mcp.Implementation{Name: "s", Version: "0"}, nil)
	server.AddReceivingMiddleware(observe.Middleware(h.metrics, logger))
	server.AddTool(&mcp.Tool{Name: "query_sql", InputSchema: map[string]any{"type": "object"}},
		func(ctx context.Context, req *mcp.CallToolRequest) (*mcp.CallToolResult, error) {
			return client.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/query/sql", Route: "/query/sql", JSON: map[string]any{"sql": "x"}})
		})
	ts := httptest.NewServer(mcp.NewStreamableHTTPHandler(func(*http.Request) *mcp.Server { return server },
		&mcp.StreamableHTTPOptions{Stateless: true}))
	t.Cleanup(ts.Close)
	stamp := roundTripper(func(r *http.Request) (*http.Response, error) {
		r = r.Clone(r.Context())
		r.Header.Set(introspect.PrincipalHeader, "user-7")
		r.Header.Set(introspect.PrincipalTypeHeader, "user")
		return http.DefaultTransport.RoundTrip(r)
	})
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "c", Version: "0"}, nil).Connect(context.Background(),
		&mcp.StreamableClientTransport{Endpoint: ts.URL, HTTPClient: &http.Client{Transport: stamp}}, nil)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cs.Close() })
	h.cs = cs
	return h
}

type roundTripper func(*http.Request) (*http.Response, error)

func (f roundTripper) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func (h *harness) callQuery(t *testing.T, meta mcp.Meta) {
	t.Helper()
	_, err := h.cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "query_sql",
		Arguments: map[string]any{"sql": "SELECT '" + sentinel + "'"}, Meta: meta})
	if err != nil {
		t.Fatal(err)
	}
}

// ac-2: a traceparent in _meta continues upstream with the same trace id.
func TestTraceparentFromMetaContinuesUpstream(t *testing.T) {
	h := newHarness(t)
	h.callQuery(t, mcp.Meta{"traceparent": "00-" + traceID + "-" + parentID + "-01", "tracestate": "kobe=run1"})
	got := h.upstream.Load().(http.Header).Get("traceparent")
	parts := strings.Split(got, "-")
	if len(parts) != 4 || parts[1] != traceID {
		t.Fatalf("upstream traceparent = %q, want trace id %s", got, traceID)
	}
	if parts[2] == parentID {
		t.Fatalf("upstream span id equals the caller's; no server span was started")
	}
	if ts := h.upstream.Load().(http.Header).Get("tracestate"); ts != "kobe=run1" {
		t.Fatalf("tracestate = %q", ts)
	}
}

func TestNoTraceparentStartsAFreshTrace(t *testing.T) {
	h := newHarness(t)
	h.callQuery(t, nil)
	if got := h.upstream.Load().(http.Header).Get("traceparent"); len(strings.Split(got, "-")) != 4 {
		t.Fatalf("no traceparent upstream for an untraced call: %q", got)
	}
}

// ac-3: every log line is JSON and carries no argument value.
func TestLogLinesAreJSONWithoutArguments(t *testing.T) {
	h := newHarness(t)
	h.callQuery(t, mcp.Meta{"traceparent": "00-" + traceID + "-" + parentID + "-01"})
	sc := bufio.NewScanner(bytes.NewReader(h.logs.Bytes()))
	var call map[string]any
	lines := 0
	for sc.Scan() {
		lines++
		var m map[string]any
		if err := json.Unmarshal(sc.Bytes(), &m); err != nil {
			t.Fatalf("not JSON: %q", sc.Text())
		}
		if m["tool"] == "query_sql" {
			call = m
		}
	}
	if lines == 0 || call == nil {
		t.Fatalf("no request log line: %s", h.logs.String())
	}
	if strings.Contains(h.logs.String(), sentinel) {
		t.Fatalf("argument value logged: %s", h.logs.String())
	}
	for _, key := range []string{"mcp_method", "tool", "sub", "outcome", "duration_ms", "upstream_status", "trace_id"} {
		if _, ok := call[key]; !ok {
			t.Errorf("log line lacks %q: %v", key, call)
		}
	}
	if call["sub"] != "user-7" || call["trace_id"] != traceID || call["upstream_status"] != float64(200) {
		t.Errorf("log line = %v", call)
	}
}

// ac-1: the request counter and upstream histogram carry the listed labels.
func TestRequestAndUpstreamMetrics(t *testing.T) {
	h := newHarness(t)
	h.callQuery(t, nil)
	h.status.Store(http.StatusForbidden)
	h.callQuery(t, nil)
	if got := testutil.ToFloat64(h.metrics.Requests.WithLabelValues("tools/call", "query_sql", "user", "ok")); got != 1 {
		t.Errorf("ok counter = %v", got)
	}
	if got := testutil.ToFloat64(h.metrics.Requests.WithLabelValues("tools/call", "query_sql", "user", "tool_error")); got != 1 {
		t.Errorf("tool_error counter = %v", got)
	}
	if n := testutil.CollectAndCount(h.metrics.UpstreamDuration, "catalyst_mcp_upstream_duration_seconds"); n != 1 {
		t.Errorf("upstream histogram series = %d", n)
	}
}

func TestUnknownToolNamesDoNotExplodeCardinality(t *testing.T) {
	h := newHarness(t)
	for i := range 5 {
		_, _ = h.cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "bogus_" + string(rune('a'+i)), Arguments: map[string]any{}})
	}
	if got := testutil.ToFloat64(h.metrics.Requests.WithLabelValues("tools/call", "other", "user", "rpc_error")); got != 5 {
		t.Fatalf("unknown tools counter = %v, want 5 under tool=other", got)
	}
}

// ac-4: OTLP export is off unless OTEL_EXPORTER_OTLP_ENDPOINT is set.
func TestOTLPExportIsOptIn(t *testing.T) {
	if observe.ExportEnabled(func(string) string { return "" }) {
		t.Fatal("export enabled without an endpoint")
	}
	env := map[string]string{"OTEL_EXPORTER_OTLP_ENDPOINT": "http://otel-collector:4318"}
	if !observe.ExportEnabled(func(k string) string { return env[k] }) {
		t.Fatal("export not enabled with an endpoint")
	}
	shutdown, err := observe.SetupTracing(context.Background(), func(k string) string { return env[k] })
	if err != nil {
		t.Fatalf("setup with endpoint: %v", err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer cancel()
	_ = shutdown(ctx) // no collector here; shutdown must not hang
}

func TestHTTPRejectionsAreCounted(t *testing.T) {
	reg := prometheus.NewRegistry()
	m := observe.NewMetrics(reg)
	h := observe.CountRejections(m)(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusTooManyRequests)
	}))
	h.ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(http.MethodPost, "/mcp", nil))
	if got := testutil.ToFloat64(m.Rejections.WithLabelValues("429")); got != 1 {
		t.Fatalf("429 rejections = %v", got)
	}
}

// CAT-233 soak: errors are classed so the error rate can exclude upstream
// 4xx and client mistakes (spec §9).
func TestErrorsAreClassified(t *testing.T) {
	h := newHarness(t)
	h.callQuery(t, nil) // ok: not counted
	h.status.Store(http.StatusNotFound)
	h.callQuery(t, nil)
	h.status.Store(http.StatusBadGateway)
	h.callQuery(t, nil)
	_, _ = h.cs.CallTool(context.Background(), &mcp.CallToolParams{Name: "bogus", Arguments: map[string]any{}})

	for _, c := range []struct {
		tool, class string
		want        float64
	}{
		{"query_sql", "upstream_4xx", 1},
		{"query_sql", "upstream_5xx", 1},
		{"other", "client", 1},
	} {
		if got := testutil.ToFloat64(h.metrics.Errors.WithLabelValues(c.tool, c.class)); got != c.want {
			t.Errorf("errors{%s,%s} = %v, want %v", c.tool, c.class, got, c.want)
		}
	}
	if n := testutil.CollectAndCount(h.metrics.Errors, "catalyst_mcp_errors_total"); n != 3 {
		t.Errorf("error series = %d, want 3 (ok requests are not errors)", n)
	}
}

func TestErrorClassOfJSONRPCCodes(t *testing.T) {
	for code, want := range map[int64]string{
		-32010: "proxy", -32011: "proxy", -32012: "proxy", -32013: "throttled", -32014: "throttled",
		-32603: "internal", -32602: "client", -32601: "client", -32020: "client",
	} {
		if got := observe.ErrorClassOf(&jsonrpc.Error{Code: code}, 0, false); got != want {
			t.Errorf("code %d → %q, want %q", code, got, want)
		}
	}
	if got := observe.ErrorClassOf(errors.New("plain"), 0, false); got != "internal" {
		t.Errorf("non-JSON-RPC error → %q", got)
	}
	if got := observe.ErrorClassOf(nil, 0, true); got != "client" {
		t.Errorf("tool error without upstream → %q (local validation failure)", got)
	}
	if got := observe.ErrorClassOf(nil, 200, false); got != "" {
		t.Errorf("success → %q", got)
	}
}

// The proxy codes observe duplicates must stay in step with internal/proxy.
func TestErrorClassMatchesProxyCodes(t *testing.T) {
	if got := observe.ErrorClassOf(proxy.TooManyQueries(), 0, false); got != observe.ErrorClassThrottled {
		t.Errorf("TooManyQueries → %q", got)
	}
	for _, code := range []int64{proxy.CodeUpstreamTimeout, proxy.CodeUpstreamUnavailable, proxy.CodeResponseTooLarge} {
		if got := observe.ErrorClassOf(&jsonrpc.Error{Code: code}, 0, false); got != observe.ErrorClassProxy {
			t.Errorf("proxy code %d → %q", code, got)
		}
	}
}
