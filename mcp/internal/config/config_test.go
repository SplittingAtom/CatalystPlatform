package config

import (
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
	}
	for name, env := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := Load(envFrom(env)); err == nil {
				t.Fatalf("Load(%v) succeeded, want error", env)
			}
		})
	}
}
