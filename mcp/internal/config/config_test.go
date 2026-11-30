package config

import (
	"strings"
	"testing"
	"time"
)

func envFrom(m map[string]string) func(string) string {
	return func(k string) string { return m[k] }
}

func TestLoadDefaults(t *testing.T) {
	cfg, err := Load(envFrom(nil))
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.ProxyBaseURL != "http://api:8000" {
		t.Errorf("ProxyBaseURL = %q, want http://api:8000", cfg.ProxyBaseURL)
	}
	if cfg.ProxyTimeout != 120*time.Second {
		t.Errorf("ProxyTimeout = %v, want 120s", cfg.ProxyTimeout)
	}
	if cfg.ListenAddr() != "0.0.0.0:8819" {
		t.Errorf("ListenAddr = %q, want 0.0.0.0:8819", cfg.ListenAddr())
	}
	if len(cfg.AllowedHosts) != 0 {
		t.Errorf("AllowedHosts = %v, want empty", cfg.AllowedHosts)
	}
	if cfg.MaxResponseBytes != 16<<20 {
		t.Errorf("MaxResponseBytes = %d, want 16 MiB", cfg.MaxResponseBytes)
	}
	if cfg.ReadyTimeout != 2*time.Second {
		t.Errorf("ReadyTimeout = %v, want 2s", cfg.ReadyTimeout)
	}
	if cfg.IntrospectURL != "http://api:8000/auth/introspect" || cfg.IntrospectTimeout != 3*time.Second ||
		cfg.IntrospectCacheTTL != 60*time.Second || cfg.IntrospectCacheEntries != 10000 || cfg.IntrospectMaxInflight != 64 {
		t.Errorf("introspection defaults = %q %v %v %d", cfg.IntrospectURL, cfg.IntrospectTimeout, cfg.IntrospectCacheTTL, cfg.IntrospectCacheEntries)
	}
}

func TestIntrospectionOverrides(t *testing.T) {
	cfg, err := Load(envFrom(map[string]string{
		"MCP_PROXY_BASE_URL":               "http://localhost:9000",
		"MCP_INTROSPECT_URL":               "http://auth:8000/auth/introspect",
		"MCP_INTROSPECT_TIMEOUT_MS":        "1500",
		"MCP_INTROSPECT_CACHE_TTL_SECONDS": "30",
		"MCP_INTROSPECT_CACHE_MAX_ENTRIES": "50",
	}))
	if err != nil {
		t.Fatal(err)
	}
	if cfg.IntrospectURL != "http://auth:8000/auth/introspect" || cfg.IntrospectTimeout != 1500*time.Millisecond ||
		cfg.IntrospectCacheTTL != 30*time.Second || cfg.IntrospectCacheEntries != 50 {
		t.Errorf("overrides = %+v", cfg)
	}
	cfg, _ = Load(envFrom(map[string]string{"MCP_PROXY_BASE_URL": "http://localhost:9000/"}))
	if cfg.IntrospectURL != "http://localhost:9000/auth/introspect" {
		t.Errorf("derived introspect URL = %q", cfg.IntrospectURL)
	}
}

func TestLoadOverrides(t *testing.T) {
	cfg, err := Load(envFrom(map[string]string{
		"MCP_PROXY_BASE_URL":        "http://localhost:9000/",
		"MCP_PROXY_TIMEOUT_SECONDS": "30.5",
		"MCP_ALLOWED_HOSTS":         " a.example , ,b.example ",
		"MCP_HOST":                  "127.0.0.1",
		"MCP_PORT":                  "9999",
		"MCP_MAX_RESPONSE_BYTES":    "1024",
	}))
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.ProxyBaseURL != "http://localhost:9000" {
		t.Errorf("ProxyBaseURL = %q, want trailing slash trimmed", cfg.ProxyBaseURL)
	}
	if cfg.ProxyTimeout != 30500*time.Millisecond {
		t.Errorf("ProxyTimeout = %v, want 30.5s", cfg.ProxyTimeout)
	}
	want := []string{"a.example", "b.example"}
	if len(cfg.AllowedHosts) != 2 || cfg.AllowedHosts[0] != want[0] || cfg.AllowedHosts[1] != want[1] {
		t.Errorf("AllowedHosts = %v, want %v", cfg.AllowedHosts, want)
	}
	if cfg.MaxResponseBytes != 1024 {
		t.Errorf("MaxResponseBytes = %d", cfg.MaxResponseBytes)
	}
	if cfg.ListenAddr() != "127.0.0.1:9999" {
		t.Errorf("ListenAddr = %q", cfg.ListenAddr())
	}
}

func TestLoadRejectsInvalid(t *testing.T) {
	cases := map[string]map[string]string{
		"bad timeout":      {"MCP_PROXY_TIMEOUT_SECONDS": "soon"},
		"zero timeout":     {"MCP_PROXY_TIMEOUT_SECONDS": "0"},
		"negative timeout": {"MCP_PROXY_TIMEOUT_SECONDS": "-1"},
		"bad port":         {"MCP_PORT": "http"},
		"port range":       {"MCP_PORT": "70000"},
		"relative url":     {"MCP_PROXY_BASE_URL": "api:8000"},
		"ftp url":          {"MCP_PROXY_BASE_URL": "ftp://api"},
		"url with query":   {"MCP_PROXY_BASE_URL": "http://api:8000?x=1"},
		"zero max bytes":   {"MCP_MAX_RESPONSE_BYTES": "0"},
		"bad max bytes":    {"MCP_MAX_RESPONSE_BYTES": "16MiB"},
		"cache ttl > 60":   {"MCP_INTROSPECT_CACHE_TTL_SECONDS": "61"},
		"zero cache ttl":   {"MCP_INTROSPECT_CACHE_TTL_SECONDS": "0"},
		"bad timeout ms":   {"MCP_INTROSPECT_TIMEOUT_MS": "-5"},
		"zero entries":     {"MCP_INTROSPECT_CACHE_MAX_ENTRIES": "0"},
		"zero inflight":    {"MCP_INTROSPECT_MAX_INFLIGHT": "0"},
		"relative intro":   {"MCP_INTROSPECT_URL": "auth/introspect"},
	}
	for name, env := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := Load(envFrom(env)); err == nil {
				t.Fatalf("Load(%v) succeeded, want error", env)
			}
		})
	}
}

func TestLimitsDefaultsAndOverrides(t *testing.T) {
	cfg, err := Load(envFrom(nil))
	if err != nil {
		t.Fatal(err)
	}
	want := Limits{MaxBodyBytes: 1 << 20, RateRPS: 10, RateBurst: 50, RatePrincipals: 10000, QuerySlots: 4, QueryWait: 15 * time.Second, PreviewMaxRows: 200}
	if cfg.Limits != want {
		t.Fatalf("defaults = %+v, want %+v", cfg.Limits, want)
	}
	cfg, err = Load(envFrom(map[string]string{"MCP_MAX_REQUEST_BODY_BYTES": "2048", "MCP_RATE_LIMIT_RPS": "2.5",
		"MCP_RATE_LIMIT_BURST": "5", "MCP_QUERY_CONCURRENCY": "2", "MCP_QUERY_WAIT_SECONDS": "3"}))
	if err != nil {
		t.Fatal(err)
	}
	if cfg.Limits.MaxBodyBytes != 2048 || cfg.Limits.RateRPS != 2.5 || cfg.Limits.RateBurst != 5 || cfg.Limits.QuerySlots != 2 || cfg.Limits.QueryWait != 3*time.Second {
		t.Fatalf("overrides = %+v", cfg.Limits)
	}
	for _, bad := range []map[string]string{{"MCP_RATE_LIMIT_RPS": "0"}, {"MCP_RATE_LIMIT_RPS": "fast"}, {"MCP_RATE_LIMIT_BURST": "0"},
		{"MCP_QUERY_CONCURRENCY": "-1"}, {"MCP_QUERY_WAIT_SECONDS": "0"}, {"MCP_MAX_REQUEST_BODY_BYTES": "0"}} {
		if _, err := Load(envFrom(bad)); err == nil {
			t.Errorf("Load(%v) accepted", bad)
		}
	}
}

func TestFlightBaseURL(t *testing.T) {
	env := func(kv map[string]string) func(string) string { return func(k string) string { return kv[k] } }

	cfg, err := Load(env(nil))
	if err != nil || cfg.FlightBaseURL != "http://flight-rust:8817" {
		t.Fatalf("catalyst default = %q, %v; want http://flight-rust:8817", cfg.FlightBaseURL, err)
	}
	cfg, err = Load(env(map[string]string{"MCP_FLIGHT_BASE_URL": "http://flight:8817/"}))
	if err != nil || cfg.FlightBaseURL != "http://flight:8817" {
		t.Fatalf("override = %q, %v; want trailing slash trimmed", cfg.FlightBaseURL, err)
	}
	if _, err := Load(env(map[string]string{"MCP_FLIGHT_BASE_URL": "flight:8817"})); err == nil ||
		!strings.Contains(err.Error(), "MCP_FLIGHT_BASE_URL") {
		t.Fatalf("relative URL: err = %v, want one naming MCP_FLIGHT_BASE_URL", err)
	}
	cfg, err = LoadWith(env(nil), FoundryDefaults())
	if err != nil || cfg.FlightBaseURL != "" {
		t.Fatalf("foundry default = %q, %v; want unset", cfg.FlightBaseURL, err)
	}
}

func TestEdgeProxySecret(t *testing.T) {
	cfg, err := Load(envFrom(map[string]string{"MCP_PROXY_BASE_URL": "http://localhost:9000", "EDGE_PROXY_SECRET": " s3cret "}))
	if err != nil || cfg.EdgeProxySecret != "s3cret" {
		t.Fatalf("secret = %q err = %v", cfg.EdgeProxySecret, err)
	}
	cfg, err = Load(envFrom(map[string]string{"MCP_PROXY_BASE_URL": "http://localhost:9000"}))
	if err != nil || cfg.EdgeProxySecret != "" {
		t.Fatalf("unset secret = %q err = %v", cfg.EdgeProxySecret, err)
	}
}
