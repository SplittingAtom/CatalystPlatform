package config

import "time"

// Profile defaults (the knob names are shared; see Load and LoadWith).
const (
	catalystProxyBaseURL = "http://api:8000"
	// catalystFlightBaseURL is rust-flight's HTTP API (DataFusion), the
	// upstream of query_sql_datafusion.
	catalystFlightBaseURL = "http://flight-rust:8817"
	catalystPort          = 8819
	catalystHealthPath    = "/health"
	foundryProxyBaseURL   = "http://compute:8000"
	foundryPort           = 8820
	foundryHealthPath     = "/healthz"
	// foundryIntrospectURL is the API's: the compute service the foundry
	// binary proxies does not serve /auth/introspect.
	foundryIntrospectURL = "http://api:8000" + defaultIntrospectPath
	sharedProxyTimeout   = 120 * time.Second
)

// Defaults are one binary's values for knobs left unset.
type Defaults struct {
	// ProxyBaseURL is the default MCP_PROXY_BASE_URL.
	ProxyBaseURL string
	// ProxyTimeout is the default MCP_PROXY_TIMEOUT_SECONDS.
	ProxyTimeout time.Duration
	// Port is the default MCP_PORT.
	Port int
	// IntrospectURL is the default MCP_INTROSPECT_URL; empty derives it from
	// the upstream base URL (catalyst-mcp, whose upstream is the API).
	IntrospectURL string
	// HealthPath is the upstream route /readyz checks.
	HealthPath string
	// Foundry enables the MCP_FOUNDRY_* knobs (Config.Foundry).
	Foundry bool
	// FlightBaseURL is the default MCP_FLIGHT_BASE_URL; empty means the
	// DataFusion tools have no upstream unless the env var sets one.
	FlightBaseURL string
}

// CatalystDefaults are catalyst-mcp's defaults: the REST API upstream.
func CatalystDefaults() Defaults {
	return Defaults{
		ProxyBaseURL:  catalystProxyBaseURL,
		ProxyTimeout:  sharedProxyTimeout,
		Port:          catalystPort,
		HealthPath:    catalystHealthPath,
		FlightBaseURL: catalystFlightBaseURL,
	}
}

// FoundryDefaults are foundry-mcp's defaults: the Foundry compute upstream,
// introspection still on the API.
func FoundryDefaults() Defaults {
	return Defaults{
		ProxyBaseURL:  foundryProxyBaseURL,
		ProxyTimeout:  sharedProxyTimeout,
		Port:          foundryPort,
		IntrospectURL: foundryIntrospectURL,
		HealthPath:    foundryHealthPath,
		Foundry:       true,
	}
}

func (d Defaults) introspectURL(base string) string {
	if d.IntrospectURL != "" {
		return d.IntrospectURL
	}
	return base + defaultIntrospectPath
}
