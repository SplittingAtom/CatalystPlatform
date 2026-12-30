package config

import (
	"testing"
	"time"
)

func loadFoundry(t *testing.T, env map[string]string) Config {
	t.Helper()
	cfg, err := LoadWith(envFrom(env), FoundryDefaults())
	if err != nil {
		t.Fatalf("LoadWith(foundry): %v", err)
	}
	return cfg
}

func TestFoundryDefaults(t *testing.T) {
	cfg := loadFoundry(t, nil)
	if cfg.ProxyBaseURL != "http://compute:8000" {
		t.Errorf("ProxyBaseURL = %q, want http://compute:8000", cfg.ProxyBaseURL)
	}
	if cfg.ListenAddr() != "0.0.0.0:8820" {
		t.Errorf("ListenAddr = %q, want 0.0.0.0:8820", cfg.ListenAddr())
	}
	if cfg.IntrospectURL != "http://api:8000/auth/introspect" {
		t.Errorf("IntrospectURL = %q, want the API's (compute serves no /auth/introspect)", cfg.IntrospectURL)
	}
	if cfg.HealthPath != "/healthz" {
		t.Errorf("HealthPath = %q, want /healthz", cfg.HealthPath)
	}
	if cfg.ProxyTimeout != 120*time.Second {
		t.Errorf("ProxyTimeout = %v, want 120s", cfg.ProxyTimeout)
	}
	want := Foundry{EnableMutations: true, MutationConcurrency: 2, MutationRatePerMinute: 10, LogTailLines: 500, LogMaxBytes: 262144,
		GitBaseURL: "https://git.atom.splittingatom.io", AppsBaseDomain: "app.foundry.atom.splittingatom.io", WorkspaceNSPrefix: "catalyst-ws-",
		ServingBaseURL: "http://serving:8000", ServingPublicURL: "https://serve.foundry.atom.splittingatom.io"}
	if cfg.Foundry != want {
		t.Errorf("Foundry = %+v, want %+v", cfg.Foundry, want)
	}
	// The shared knobs keep the shared defaults.
	if cfg.MaxResponseBytes != 16<<20 || cfg.IntrospectCacheTTL != 60*time.Second || cfg.Limits.QuerySlots != 4 {
		t.Errorf("shared defaults drifted: %+v", cfg)
	}
}

// The introspection URL is fixed for foundry: moving the upstream to another
// compute address must not move introspection with it.
func TestFoundryIntrospectURLIsNotDerivedFromUpstream(t *testing.T) {
	cfg := loadFoundry(t, map[string]string{"MCP_PROXY_BASE_URL": "http://compute.other:9000/"})
	if cfg.ProxyBaseURL != "http://compute.other:9000" {
		t.Errorf("ProxyBaseURL = %q", cfg.ProxyBaseURL)
	}
	if cfg.IntrospectURL != "http://api:8000/auth/introspect" {
		t.Errorf("IntrospectURL = %q, want the fixed API default", cfg.IntrospectURL)
	}
	cfg = loadFoundry(t, map[string]string{"MCP_INTROSPECT_URL": "http://auth:7000/auth/introspect"})
	if cfg.IntrospectURL != "http://auth:7000/auth/introspect" {
		t.Errorf("MCP_INTROSPECT_URL override = %q", cfg.IntrospectURL)
	}
}

func TestFoundryOverrides(t *testing.T) {
	cfg := loadFoundry(t, map[string]string{
		"MCP_PORT":                             "9100",
		"MCP_PROXY_TIMEOUT_SECONDS":            "45",
		"MCP_FOUNDRY_ENABLE_MUTATIONS":         " false ",
		"MCP_FOUNDRY_MUTATION_CONCURRENCY":     "3",
		"MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE": "20",
		"MCP_FOUNDRY_LOG_TAIL_LINES":           "100",
		"MCP_FOUNDRY_LOG_MAX_BYTES":            "1024",
		"MCP_FOUNDRY_GIT_BASE_URL":             "https://forge.example:8443/",
		"MCP_FOUNDRY_SERVING_BASE_URL":         "http://serving.catalyst.svc:8000/",
		"MCP_FOUNDRY_SERVING_PUBLIC_URL":       " https://serve.example ",
	})
	if cfg.Port != 9100 || cfg.ProxyTimeout != 45*time.Second {
		t.Errorf("port/timeout = %d %v", cfg.Port, cfg.ProxyTimeout)
	}
	want := Foundry{EnableMutations: false, MutationConcurrency: 3, MutationRatePerMinute: 20, LogTailLines: 100, LogMaxBytes: 1024,
		GitBaseURL: "https://forge.example:8443", AppsBaseDomain: "app.foundry.atom.splittingatom.io", WorkspaceNSPrefix: "catalyst-ws-",
		ServingBaseURL: "http://serving.catalyst.svc:8000", ServingPublicURL: "https://serve.example"}
	if cfg.Foundry != want {
		t.Errorf("Foundry = %+v, want %+v", cfg.Foundry, want)
	}
	if cfg := loadFoundry(t, map[string]string{"MCP_FOUNDRY_ENABLE_MUTATIONS": "1"}); !cfg.Foundry.EnableMutations {
		t.Errorf("MCP_FOUNDRY_ENABLE_MUTATIONS=1 not true")
	}
}

func TestFoundryRejectsInvalid(t *testing.T) {
	cases := map[string]map[string]string{
		"bad bool":           {"MCP_FOUNDRY_ENABLE_MUTATIONS": "maybe"},
		"zero concurrency":   {"MCP_FOUNDRY_MUTATION_CONCURRENCY": "0"},
		"bad concurrency":    {"MCP_FOUNDRY_MUTATION_CONCURRENCY": "two"},
		"negative rate":      {"MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE": "-1"},
		"zero tail lines":    {"MCP_FOUNDRY_LOG_TAIL_LINES": "0"},
		"bad log max bytes":  {"MCP_FOUNDRY_LOG_MAX_BYTES": "256KiB"},
		"bad ns prefix":      {"MCP_FOUNDRY_WORKSPACE_NS_PREFIX": "Evil.svc/"},
		"ns prefix no dash":  {"MCP_FOUNDRY_WORKSPACE_NS_PREFIX": "catalyst"},
		"zero log max bytes": {"MCP_FOUNDRY_LOG_MAX_BYTES": "0"},
		"shared knob":        {"MCP_PORT": "0"},
		"relative upstream":  {"MCP_PROXY_BASE_URL": "compute:8000"},
		"relative git base":  {"MCP_FOUNDRY_GIT_BASE_URL": "git.atom.splittingatom.io"},
		"git base userinfo":  {"MCP_FOUNDRY_GIT_BASE_URL": "https://oauth2:tok@git.example"},
		"git base query":     {"MCP_FOUNDRY_GIT_BASE_URL": "https://git.example/?x=1"},
		"git base ftp":       {"MCP_FOUNDRY_GIT_BASE_URL": "ftp://git.example"},
		"git base http":      {"MCP_FOUNDRY_GIT_BASE_URL": "http://git.example"},
		"git base path":      {"MCP_FOUNDRY_GIT_BASE_URL": "https://git.example/sub"},
		"git base bare ?":    {"MCP_FOUNDRY_GIT_BASE_URL": "https://git.example/?"},
		"git base fragment":  {"MCP_FOUNDRY_GIT_BASE_URL": "https://git.example/#x"},
		"git base no host":   {"MCP_FOUNDRY_GIT_BASE_URL": "https:///acme"},
		"serving relative":   {"MCP_FOUNDRY_SERVING_BASE_URL": "serving:8000"},
		"serving path":       {"MCP_FOUNDRY_SERVING_BASE_URL": "http://serving:8000/internal"},
		"serving userinfo":   {"MCP_FOUNDRY_SERVING_BASE_URL": "http://u:p@serving:8000"},
		"serving ftp":        {"MCP_FOUNDRY_SERVING_BASE_URL": "ftp://serving"},
		"public http":        {"MCP_FOUNDRY_SERVING_PUBLIC_URL": "http://serve.example"},
		"public path":        {"MCP_FOUNDRY_SERVING_PUBLIC_URL": "https://serve.example/x"},
	}
	for name, env := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := LoadWith(envFrom(env), FoundryDefaults()); err == nil {
				t.Fatalf("LoadWith(%v, foundry) succeeded, want error", env)
			}
		})
	}
}

// catalyst-mcp neither reads nor validates the MCP_FOUNDRY_* knobs, and its
// defaults are exactly today's.
func TestCatalystProfileIsUntouched(t *testing.T) {
	foundryEnv := map[string]string{"MCP_FOUNDRY_ENABLE_MUTATIONS": "maybe", "MCP_FOUNDRY_LOG_TAIL_LINES": "0"}
	cfg, err := Load(envFrom(foundryEnv))
	if err != nil {
		t.Fatalf("Load with foundry knobs set: %v", err)
	}
	if cfg.Foundry != (Foundry{}) {
		t.Errorf("catalyst Foundry = %+v, want zero", cfg.Foundry)
	}
	if cfg.HealthPath != "/health" {
		t.Errorf("catalyst HealthPath = %q, want /health", cfg.HealthPath)
	}
	viaDefaults, err := LoadWith(envFrom(foundryEnv), CatalystDefaults())
	if err != nil {
		t.Fatal(err)
	}
	if viaDefaults.ProxyBaseURL != cfg.ProxyBaseURL || viaDefaults.ListenAddr() != cfg.ListenAddr() ||
		viaDefaults.IntrospectURL != cfg.IntrospectURL || viaDefaults.HealthPath != cfg.HealthPath {
		t.Errorf("Load and LoadWith(CatalystDefaults) differ: %+v vs %+v", cfg, viaDefaults)
	}
}
