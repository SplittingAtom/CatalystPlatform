// Package observe is the server's telemetry (spec M15): Prometheus metrics,
// one structured log line per request, and OpenTelemetry trace context
// continued from the request _meta (SEP-414) to the upstream API.
//
// Nothing here logs or labels tool arguments or credentials.
package observe

import (
	"slices"
	"sync"

	"github.com/prometheus/client_golang/prometheus"
)

// Label values for bounded cardinality.
const (
	labelOther   = "other"
	labelNone    = "none"
	OutcomeOK    = "ok"
	OutcomeTool  = "tool_error"
	OutcomeRPC   = "rpc_error"
	metricPrefix = "catalyst_mcp_" // follows the API's catalyst_* naming
)

// upstreamBuckets match the API's catalyst_http_request_duration_seconds,
// extended to the 120 s proxy timeout.
var upstreamBuckets = []float64{0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120}

// knownMethods bounds the mcp_method label.
var knownMethods = map[string]bool{
	"initialize": true, "ping": true, "server/discover": true, "subscriptions/listen": true,
	"tools/list": true, "tools/call": true, "resources/list": true, "resources/read": true,
	"resources/templates/list": true, "notifications/initialized": true, "notifications/cancelled": true,
}

var knownPrincipalTypes = map[string]bool{"user": true, "service_account": true}

// Metrics are the series of spec M15.
type Metrics struct {
	Requests         *prometheus.CounterVec
	UpstreamDuration *prometheus.HistogramVec
	IntrospectCache  *prometheus.CounterVec
	NamespacesCache  *prometheus.CounterVec
	Rejections       *prometheus.CounterVec
	Errors           *prometheus.CounterVec

	mu    sync.RWMutex
	tools map[string]bool
}

// NewMetrics registers the series on reg.
func NewMetrics(reg prometheus.Registerer) *Metrics {
	m := &Metrics{
		Requests: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: metricPrefix + "requests_total",
			Help: "MCP requests by method, tool, principal type and outcome (ok, tool_error, rpc_error).",
		}, []string{"mcp_method", "tool", "principal_type", "outcome"}),
		UpstreamDuration: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name:    metricPrefix + "upstream_duration_seconds",
			Help:    "Latency of the REST API call behind each tool.",
			Buckets: upstreamBuckets,
		}, []string{"tool"}),
		IntrospectCache: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: metricPrefix + "introspect_cache_total",
			Help: "Introspection cache lookups by result (hit, miss).",
		}, []string{"result"}),
		NamespacesCache: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: metricPrefix + "namespaces_cache_total",
			Help: "GET /namespaces cache lookups by result (hit, miss).",
		}, []string{"result"}),
		Rejections: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: metricPrefix + "http_rejections_total",
			Help: "Requests refused before JSON-RPC, by HTTP status (400, 401, 413, 429, 503).",
		}, []string{"code"}),
		Errors: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: metricPrefix + "errors_total",
			Help: "Failed MCP requests by tool and class (upstream_4xx, upstream_5xx, client, proxy, throttled, internal).",
		}, []string{"tool", "error_class"}),
		tools: map[string]bool{},
	}
	reg.MustRegister(m.Requests, m.UpstreamDuration, m.IntrospectCache, m.NamespacesCache, m.Rejections, m.Errors)
	return m
}

// KnowTools declares the registered tool names; any other name is labelled "other".
func (m *Metrics) KnowTools(names ...string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, n := range names {
		m.tools[n] = true
	}
}

// CacheObserver returns a hit/miss recorder for a cache counter.
func CacheObserver(c *prometheus.CounterVec) func(hit bool) {
	return func(hit bool) {
		if hit {
			c.WithLabelValues("hit").Inc()
			return
		}
		c.WithLabelValues("miss").Inc()
	}
}

func (m *Metrics) toolLabel(name string) string {
	if name == "" {
		return labelNone
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	if m.tools[name] {
		return name
	}
	return labelOther
}

func methodLabel(method string) string {
	if knownMethods[method] {
		return method
	}
	return labelOther
}

func principalTypeLabel(t string) string {
	if t == "" {
		return labelNone
	}
	if knownPrincipalTypes[t] {
		return t
	}
	return labelOther
}

var rejectionCodes = []int{400, 401, 413, 429, 503}

func isRejection(code int) bool { return slices.Contains(rejectionCodes, code) }
