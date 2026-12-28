// Package config reads the server's settings from the environment.
//
// Variable names mirror the Python mcp_server so a Deployment can switch
// images without renaming anything. Both binaries (catalyst-mcp and
// foundry-mcp) parse the same knobs; only their defaults differ (Defaults).
package config

import (
	"errors"
	"fmt"
	"net"
	"net/url"
	"strconv"
	"strings"
	"time"
)

const (
	defaultHost           = "0.0.0.0"
	defaultReadyTimeout   = 2 * time.Second
	defaultMaxResponse    = 16 << 20 // 16 MiB (spec M16)
	defaultIntrospectPath = "/auth/introspect"
	defaultIntrospectTO   = 3 * time.Second // as rust-flight INTROSPECTION_TIMEOUT_MS
	defaultCacheTTL       = 60 * time.Second
	maxCacheTTL           = 60 * time.Second // contract §5: TTL <= 60 s
	defaultCacheEntries   = 10000
	defaultMaxInflight    = 64
	defaultMaxBodyBytes   = 1 << 20 // 1 MiB (spec M16)
	defaultRateRPS        = 10.0
	defaultRateBurst      = 50
	defaultQuerySlots     = 4
	defaultQueryWait      = 15 * time.Second // owner decision 2026-10-18
	defaultRatePrincipals = 10000
	defaultPreviewMaxRows = 200 // spec M16
	maxPort               = 65535
	envProxyBaseURL       = "MCP_PROXY_BASE_URL"
	envProxyTimeoutSecond = "MCP_PROXY_TIMEOUT_SECONDS"
	envAllowedHosts       = "MCP_ALLOWED_HOSTS"
	envHost               = "MCP_HOST"
	envPort               = "MCP_PORT"
	envMaxResponseBytes   = "MCP_MAX_RESPONSE_BYTES"
	envIntrospectURL      = "MCP_INTROSPECT_URL"
	envIntrospectTimeout  = "MCP_INTROSPECT_TIMEOUT_MS"
	envCacheTTL           = "MCP_INTROSPECT_CACHE_TTL_SECONDS"
	envCacheEntries       = "MCP_INTROSPECT_CACHE_MAX_ENTRIES"
	envMaxInflight        = "MCP_INTROSPECT_MAX_INFLIGHT"
	envEdgeProxySecret    = "EDGE_PROXY_SECRET"
	envMaxBodyBytes       = "MCP_MAX_REQUEST_BODY_BYTES"
	envRateRPS            = "MCP_RATE_LIMIT_RPS"
	envRateBurst          = "MCP_RATE_LIMIT_BURST"
	envQuerySlots         = "MCP_QUERY_CONCURRENCY"
	envQueryWait          = "MCP_QUERY_WAIT_SECONDS"
	envPreviewMaxRows     = "MCP_PREVIEW_MAX_ROWS"
	envFlightBaseURL      = "MCP_FLIGHT_BASE_URL"
)

// Config is immutable once loaded; callers receive it by value.
type Config struct {
	// ProxyBaseURL is the REST API every tool proxies to, without a trailing slash.
	ProxyBaseURL string
	// ProxyTimeout bounds one upstream request.
	ProxyTimeout time.Duration
	// FlightBaseURL is rust-flight's HTTP API (DataFusion engine), without a
	// trailing slash; empty when not configured (the tool then refuses).
	FlightBaseURL string
	// AllowedHosts, when non-empty, enables Host-header validation on /mcp.
	AllowedHosts []string
	Host         string
	Port         int
	// ReadyTimeout bounds the readiness probe's GET on the upstream.
	ReadyTimeout time.Duration
	// HealthPath is the upstream route the readiness probe checks.
	HealthPath string
	// MaxResponseBytes caps one upstream response body (response_too_large).
	MaxResponseBytes int64
	// IntrospectURL is POST /auth/introspect on the API (contract v1).
	IntrospectURL string
	// IntrospectTimeout bounds one introspection; a timeout denies (503).
	IntrospectTimeout time.Duration
	// IntrospectCacheTTL is how long an ACTIVE result is reused (1..60 s).
	IntrospectCacheTTL time.Duration
	// IntrospectCacheEntries bounds the introspection cache.
	IntrospectCacheEntries int
	// IntrospectMaxInflight caps concurrent introspection calls (503 beyond).
	IntrospectMaxInflight int
	// EdgeProxySecret (EDGE_PROXY_SECRET) attests X-Forwarded-For; secret, never log.
	EdgeProxySecret string
	// Limits holds the per-pod limits of spec M16.
	Limits Limits
	// Foundry holds the foundry-mcp knobs; zero for catalyst-mcp.
	Foundry Foundry
	// OAuth holds the sign-in settings; zero means sign-in is off.
	OAuth OAuth
}

// Limits are per pod (two replicas allow twice as much); see mcp/README.md.
type Limits struct {
	MaxBodyBytes   int64
	RateRPS        float64
	RateBurst      int
	RatePrincipals int
	QuerySlots     int
	QueryWait      time.Duration
	PreviewMaxRows int
}

// ListenAddr is the host:port the HTTP server binds.
func (c Config) ListenAddr() string {
	return net.JoinHostPort(c.Host, strconv.Itoa(c.Port))
}

// Load builds catalyst-mcp's Config from getenv (os.Getenv in production).
// It fails on any malformed value rather than falling back to a default.
func Load(getenv func(string) string) (Config, error) {
	return LoadWith(getenv, CatalystDefaults())
}

// LoadWith builds a Config from getenv over the given profile defaults. The
// MCP_FOUNDRY_* knobs are read only when d.Foundry is set.
func LoadWith(getenv func(string) string, d Defaults) (Config, error) {
	base, err := parseBaseURL(valueOr(getenv(envProxyBaseURL), d.ProxyBaseURL))
	if err != nil {
		return Config{}, err
	}
	flight, err := optionalBaseURL(envFlightBaseURL, valueOr(getenv(envFlightBaseURL), d.FlightBaseURL))
	if err != nil {
		return Config{}, err
	}
	timeout, err := parseSeconds(envProxyTimeoutSecond, getenv(envProxyTimeoutSecond), d.ProxyTimeout)
	if err != nil {
		return Config{}, err
	}
	port, err := parsePort(getenv(envPort), d.Port)
	if err != nil {
		return Config{}, err
	}
	maxResponse, err := parsePositiveInt(envMaxResponseBytes, getenv(envMaxResponseBytes), defaultMaxResponse)
	if err != nil {
		return Config{}, err
	}
	introspect, err := introspectionConfig(getenv, d.introspectURL(base))
	if err != nil {
		return Config{}, err
	}
	lim, err := limitsConfig(getenv)
	if err != nil {
		return Config{}, err
	}
	foundry, err := d.foundryConfig(getenv)
	if err != nil {
		return Config{}, err
	}
	oauth, err := loadOAuth(getenv, introspect.IntrospectURL)
	if err != nil {
		return Config{}, err
	}
	return Config{
		OAuth:                  oauth,
		ProxyBaseURL:           base,
		ProxyTimeout:           timeout,
		FlightBaseURL:          flight,
		AllowedHosts:           splitList(getenv(envAllowedHosts)),
		Host:                   valueOr(getenv(envHost), defaultHost),
		Port:                   port,
		ReadyTimeout:           defaultReadyTimeout,
		HealthPath:             d.HealthPath,
		MaxResponseBytes:       maxResponse,
		IntrospectURL:          introspect.IntrospectURL,
		IntrospectTimeout:      introspect.IntrospectTimeout,
		IntrospectCacheTTL:     introspect.IntrospectCacheTTL,
		IntrospectCacheEntries: introspect.IntrospectCacheEntries,
		IntrospectMaxInflight:  introspect.IntrospectMaxInflight,
		EdgeProxySecret:        strings.TrimSpace(getenv(envEdgeProxySecret)),
		Limits:                 lim,
		Foundry:                foundry,
	}, nil
}

func limitsConfig(getenv func(string) string) (Limits, error) {
	body, err := parsePositiveInt(envMaxBodyBytes, getenv(envMaxBodyBytes), defaultMaxBodyBytes)
	if err != nil {
		return Limits{}, err
	}
	rps := defaultRateRPS
	if raw := strings.TrimSpace(getenv(envRateRPS)); raw != "" {
		v, err := strconv.ParseFloat(raw, 64)
		if err != nil || v <= 0 {
			return Limits{}, fmt.Errorf("%s must be a positive number, got %q", envRateRPS, raw)
		}
		rps = v
	}
	burst, err := parsePositiveInt(envRateBurst, getenv(envRateBurst), defaultRateBurst)
	if err != nil {
		return Limits{}, err
	}
	slots, err := parsePositiveInt(envQuerySlots, getenv(envQuerySlots), defaultQuerySlots)
	if err != nil {
		return Limits{}, err
	}
	wait, err := parseSeconds(envQueryWait, getenv(envQueryWait), defaultQueryWait)
	if err != nil {
		return Limits{}, err
	}
	preview, err := parsePositiveInt(envPreviewMaxRows, getenv(envPreviewMaxRows), defaultPreviewMaxRows)
	if err != nil {
		return Limits{}, err
	}
	return Limits{MaxBodyBytes: body, RateRPS: rps, RateBurst: int(burst), RatePrincipals: defaultRatePrincipals,
		QuerySlots: int(slots), QueryWait: wait, PreviewMaxRows: int(preview)}, nil
}

// introspectionConfig reads the introspection knobs; defaultURL applies when
// MCP_INTROSPECT_URL is unset.
func introspectionConfig(getenv func(string) string, defaultURL string) (Config, error) {
	url := defaultURL
	if raw := strings.TrimSpace(getenv(envIntrospectURL)); raw != "" {
		parsed, err := parseBaseURL(raw)
		if err != nil {
			return Config{}, fmt.Errorf("%s: %w", envIntrospectURL, err)
		}
		url = parsed
	}
	timeoutMs, err := parsePositiveInt(envIntrospectTimeout, getenv(envIntrospectTimeout), defaultIntrospectTO.Milliseconds())
	if err != nil {
		return Config{}, err
	}
	ttl, err := parseSeconds(envCacheTTL, getenv(envCacheTTL), defaultCacheTTL)
	if err != nil {
		return Config{}, err
	}
	if ttl > maxCacheTTL {
		return Config{}, fmt.Errorf("%s must be at most 60 (introspection contract §5)", envCacheTTL)
	}
	entries, err := parsePositiveInt(envCacheEntries, getenv(envCacheEntries), defaultCacheEntries)
	if err != nil {
		return Config{}, err
	}
	inflight, err := parsePositiveInt(envMaxInflight, getenv(envMaxInflight), defaultMaxInflight)
	if err != nil {
		return Config{}, err
	}
	return Config{
		IntrospectURL:          url,
		IntrospectTimeout:      time.Duration(timeoutMs) * time.Millisecond,
		IntrospectCacheTTL:     ttl,
		IntrospectCacheEntries: int(entries),
		IntrospectMaxInflight:  int(inflight),
	}, nil
}

func valueOr(v, fallback string) string {
	if strings.TrimSpace(v) == "" {
		return fallback
	}
	return strings.TrimSpace(v)
}

func parseBaseURL(raw string) (string, error) {
	return parseNamedBaseURL(envProxyBaseURL, raw)
}

// optionalBaseURL is parseNamedBaseURL, except that blank means "unset".
func optionalBaseURL(name, raw string) (string, error) {
	if strings.TrimSpace(raw) == "" {
		return "", nil
	}
	return parseNamedBaseURL(name, strings.TrimSpace(raw))
}

func parseNamedBaseURL(name, raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil {
		return "", fmt.Errorf("%s: %w", name, err)
	}
	if (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return "", fmt.Errorf("%s must be an absolute http(s) URL, got %q", name, raw)
	}
	if u.RawQuery != "" || u.Fragment != "" || u.User != nil {
		return "", fmt.Errorf("%s must not carry a query, fragment or userinfo", name)
	}
	return strings.TrimRight(u.String(), "/"), nil
}

func parseSeconds(name, raw string, fallback time.Duration) (time.Duration, error) {
	if strings.TrimSpace(raw) == "" {
		return fallback, nil
	}
	secs, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if err != nil {
		return 0, fmt.Errorf("%s: %w", name, err)
	}
	if secs <= 0 {
		return 0, fmt.Errorf("%s must be positive, got %v", name, secs)
	}
	return time.Duration(secs * float64(time.Second)), nil
}

func parsePort(raw string, fallback int) (int, error) {
	if strings.TrimSpace(raw) == "" {
		return fallback, nil
	}
	port, err := strconv.Atoi(strings.TrimSpace(raw))
	if err != nil {
		return 0, fmt.Errorf("%s: %w", envPort, err)
	}
	if port < 1 || port > maxPort {
		return 0, errors.New(envPort + " out of range")
	}
	return port, nil
}

func parsePositiveInt(name, raw string, fallback int64) (int64, error) {
	if strings.TrimSpace(raw) == "" {
		return fallback, nil
	}
	n, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64)
	if err != nil {
		return 0, fmt.Errorf("%s: %w", name, err)
	}
	if n <= 0 {
		return 0, fmt.Errorf("%s must be positive, got %d", name, n)
	}
	return n, nil
}

func splitList(raw string) []string {
	var out []string
	for _, part := range strings.Split(raw, ",") {
		if p := strings.TrimSpace(part); p != "" {
			out = append(out, p)
		}
	}
	return out
}
