package config

import (
	"fmt"
	"strings"
	"testing"
)

const testServiceKey = "sk_live_config_test_service_key"

func oauthEnv(extra map[string]string) func(string) string {
	env := map[string]string{
		envOAuthResource:   "https://catalyst-api.example.test/mcp",
		envOAuthIssuer:     "https://catalyst-api.example.test",
		envOAuthServiceKey: testServiceKey,
	}
	for k, v := range extra {
		if v == "" {
			delete(env, k)
		} else {
			env[k] = v
		}
	}
	return func(k string) string { return env[k] }
}

func TestSignInIsOffUnlessConfigured(t *testing.T) {
	cfg, err := Load(func(string) string { return "" })
	if err != nil {
		t.Fatal(err)
	}
	if cfg.OAuth.Enabled() || cfg.OAuth != (OAuth{}) {
		t.Fatalf("sign-in on by default: %v", cfg.OAuth)
	}
}

func TestSignInConfigLoads(t *testing.T) {
	cfg, err := Load(oauthEnv(nil))
	if err != nil {
		t.Fatal(err)
	}
	want := OAuth{Resource: "https://catalyst-api.example.test/mcp", Issuer: "https://catalyst-api.example.test",
		TokenURL: cfg.ProxyBaseURL + "/oauth/token", ServiceKey: testServiceKey, ChallengeScope: "read"}
	if cfg.OAuth != want || !cfg.OAuth.Enabled() {
		t.Fatalf("OAuth = %v", cfg.OAuth)
	}
	// foundry-mcp proxies to compute, but exchanges at the API: the token
	// endpoint follows the introspection address, not the proxy address.
	cfg, err = LoadWith(oauthEnv(map[string]string{envIntrospectURL: "http://api.test:8000/auth/introspect"}), FoundryDefaults())
	if err != nil {
		t.Fatal(err)
	}
	if cfg.OAuth.TokenURL != "http://api.test:8000/oauth/token" {
		t.Fatalf("TokenURL = %q", cfg.OAuth.TokenURL)
	}
	if strings.HasPrefix(cfg.OAuth.TokenURL, cfg.ProxyBaseURL) {
		t.Fatalf("foundry would exchange at compute: %q", cfg.OAuth.TokenURL)
	}
	cfg, err = Load(oauthEnv(map[string]string{envOAuthTokenURL: "http://api.test:8000/oauth/token", envOAuthChallengeScope: "read write"}))
	if err != nil || cfg.OAuth.TokenURL != "http://api.test:8000/oauth/token" || cfg.OAuth.ChallengeScope != "read write" {
		t.Fatalf("explicit values: %v %v", cfg.OAuth, err)
	}
}

func TestSignInConfigIsAllOrNothingAndExact(t *testing.T) {
	bad := map[string]map[string]string{
		"resource alone":           {envOAuthIssuer: "", envOAuthServiceKey: ""},
		"no resource":              {envOAuthResource: ""},
		"no issuer":                {envOAuthIssuer: ""},
		"no key":                   {envOAuthServiceKey: ""},
		"only a scope":             {envOAuthResource: "", envOAuthIssuer: "", envOAuthServiceKey: "", envOAuthChallengeScope: "read"},
		"resource not /mcp":        {envOAuthResource: "https://catalyst-api.example.test/"},
		"resource trailing slash":  {envOAuthResource: "https://catalyst-api.example.test/mcp/"},
		"resource with query":      {envOAuthResource: "https://catalyst-api.example.test/mcp?x=1"},
		"resource with fragment":   {envOAuthResource: "https://catalyst-api.example.test/mcp#x"},
		"resource with userinfo":   {envOAuthResource: "https://u:p@catalyst-api.example.test/mcp"},
		"resource not absolute":    {envOAuthResource: "/mcp"},
		"resource other scheme":    {envOAuthResource: "ftp://catalyst-api.example.test/mcp"},
		"issuer with path":         {envOAuthIssuer: "https://catalyst-api.example.test/oauth"},
		"issuer trailing slash":    {envOAuthIssuer: "https://catalyst-api.example.test/"},
		"issuer with query":        {envOAuthIssuer: "https://catalyst-api.example.test?x=1"},
		"key is a personal key":    {envOAuthServiceKey: "pk_live_personal_key_value"},
		"key with whitespace":      {envOAuthServiceKey: "sk_live_abc def"},
		"token url with query":     {envOAuthTokenURL: "http://api.test/oauth/token?x=1"},
		"token url not absolute":   {envOAuthTokenURL: "/oauth/token"},
		"unknown scope":            {envOAuthChallengeScope: "admin"},
		"introspect url elsewhere": {envIntrospectURL: "http://api.test:8000/somewhere/else"},
	}
	for name, extra := range bad {
		if cfg, err := Load(oauthEnv(extra)); err == nil {
			t.Errorf("%s: accepted as %v", name, cfg.OAuth)
		} else if strings.Contains(err.Error(), testServiceKey) || strings.Contains(err.Error(), "pk_live_personal_key_value") {
			t.Errorf("%s: the error quotes the key", name)
		}
	}
}

func TestSignInConfigNeverPrintsTheKey(t *testing.T) {
	cfg, err := Load(oauthEnv(nil))
	if err != nil {
		t.Fatal(err)
	}
	for _, text := range []string{fmt.Sprint(cfg.OAuth), fmt.Sprintf("%v %+v %#v %s", cfg.OAuth, cfg.OAuth, cfg.OAuth, cfg.OAuth),
		fmt.Sprintf("%v", &cfg.OAuth)} {
		if strings.Contains(text, testServiceKey) {
			t.Fatalf("the service key is printed: %s", text)
		}
	}
}
