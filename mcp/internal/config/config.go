// Package config reads the server's settings from the environment.
//
// Variable names mirror the Python mcp_server so a Deployment can switch
// images without renaming anything.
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
	defaultProxyBaseURL   = "http://api:8000"
	defaultProxyTimeout   = 120 * time.Second
	defaultHost           = "0.0.0.0"
	defaultPort           = 8819
	defaultReadyTimeout   = 2 * time.Second
	defaultMaxResponse    = 16 << 20 // 16 MiB (spec M16)
	defaultIntrospectPath = "/auth/introspect"
	defaultIntrospectTO   = 3 * time.Second // as rust-flight INTROSPECTION_TIMEOUT_MS
	defaultCacheTTL       = 60 * time.Second
	maxCacheTTL           = 60 * time.Second // contract §5: TTL <= 60 s
	defaultCacheEntries   = 10000
	defaultMaxInflight    = 64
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
)

// Config is immutable once loaded; callers receive it by value.
type Config struct {
	// ProxyBaseURL is the REST API every tool proxies to, without a trailing slash.
	ProxyBaseURL string
	// ProxyTimeout bounds one upstream request.
	ProxyTimeout time.Duration
	// AllowedHosts, when non-empty, enables Host-header validation on /mcp.
	AllowedHosts []string
	Host         string
	Port         int
	// ReadyTimeout bounds the readiness probe's GET /health on the API.
	ReadyTimeout time.Duration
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
}

// ListenAddr is the host:port the HTTP server binds.
func (c Config) ListenAddr() string {
	return net.JoinHostPort(c.Host, strconv.Itoa(c.Port))
}

// Load builds a Config from getenv (os.Getenv in production). It fails on any
// malformed value rather than falling back to a default.
func Load(getenv func(string) string) (Config, error) {
	base, err := parseBaseURL(valueOr(getenv(envProxyBaseURL), defaultProxyBaseURL))
	if err != nil {
		return Config{}, err
	}
	timeout, err := parseSeconds(envProxyTimeoutSecond, getenv(envProxyTimeoutSecond), defaultProxyTimeout)
	if err != nil {
		return Config{}, err
	}
	port, err := parsePort(getenv(envPort))
	if err != nil {
		return Config{}, err
	}
	maxResponse, err := parsePositiveInt(envMaxResponseBytes, getenv(envMaxResponseBytes), defaultMaxResponse)
	if err != nil {
		return Config{}, err
	}
	introspect, err := introspectionConfig(getenv, base)
	if err != nil {
		return Config{}, err
	}
	return Config{
		ProxyBaseURL:           base,
		ProxyTimeout:           timeout,
		AllowedHosts:           splitList(getenv(envAllowedHosts)),
		Host:                   valueOr(getenv(envHost), defaultHost),
		Port:                   port,
		ReadyTimeout:           defaultReadyTimeout,
		MaxResponseBytes:       maxResponse,
		IntrospectURL:          introspect.IntrospectURL,
		IntrospectTimeout:      introspect.IntrospectTimeout,
		IntrospectCacheTTL:     introspect.IntrospectCacheTTL,
		IntrospectCacheEntries: introspect.IntrospectCacheEntries,
		IntrospectMaxInflight:  introspect.IntrospectMaxInflight,
	}, nil
}

func introspectionConfig(getenv func(string) string, base string) (Config, error) {
	url := base + defaultIntrospectPath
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
	u, err := url.Parse(raw)
	if err != nil {
		return "", fmt.Errorf("%s: %w", envProxyBaseURL, err)
	}
	if (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return "", fmt.Errorf("%s must be an absolute http(s) URL, got %q", envProxyBaseURL, raw)
	}
	if u.RawQuery != "" || u.Fragment != "" || u.User != nil {
		return "", fmt.Errorf("%s must not carry a query, fragment or userinfo", envProxyBaseURL)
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

func parsePort(raw string) (int, error) {
	if strings.TrimSpace(raw) == "" {
		return defaultPort, nil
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
