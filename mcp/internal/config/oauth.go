package config

import (
	"errors"
	"fmt"
	"net/url"
	"strings"
)

// Sign-in (OAuth 2.1) for this MCP server (docs/specs/mcp-sign-in.md). All
// unset means sign-in is off and the server behaves exactly as before: keys
// and session tokens only.
const (
	// envOAuthResource is this server's public MCP address, e.g.
	// https://catalyst-api.example.com/mcp. It is the token audience and what
	// the discovery document declares, so it must be exact.
	envOAuthResource = "MCP_OAUTH_RESOURCE"
	// envOAuthIssuer is the authorization server: Catalyst's public API origin.
	envOAuthIssuer = "MCP_OAUTH_ISSUER"
	// envOAuthTokenURL is where sign-in tokens are exchanged; defaults to
	// /oauth/token on the upstream API (in-cluster).
	envOAuthTokenURL = "MCP_OAUTH_TOKEN_URL"
	// envOAuthServiceKey is this server's own service account key (sk_live_),
	// registered on its resource in Catalyst. Secret: never log.
	envOAuthServiceKey = "MCP_OAUTH_SERVICE_KEY"
	// envOAuthChallengeScope is the scope a 401 asks clients to request.
	envOAuthChallengeScope = "MCP_OAUTH_CHALLENGE_SCOPE"

	mcpPath               = "/mcp"
	introspectPath        = "/auth/introspect"
	serviceKeyPrefix      = "sk_live_"
	defaultChallengeScope = "read"
)

// OAuth holds the sign-in settings; the zero value means off.
type OAuth struct {
	// Resource is the public MCP address (the audience), exactly as registered.
	Resource string
	// Issuer is the authorization server's issuer identifier.
	Issuer string
	// TokenURL is the token endpoint used for the exchange.
	TokenURL string
	// ServiceKey authenticates the exchange. Secret: never log.
	ServiceKey string
	// ChallengeScope is the scope named in a 401 ("read" or "read write").
	ChallengeScope string
}

// Enabled reports whether sign-in is configured.
func (o OAuth) Enabled() bool { return o.Resource != "" }

// String never reveals the service key.
func (o OAuth) String() string {
	return fmt.Sprintf("OAuth{resource=%s issuer=%s enabled=%t}", o.Resource, o.Issuer, o.Enabled())
}

// GoString never reveals the service key.
func (o OAuth) GoString() string { return o.String() }

// loadOAuth reads the sign-in settings. introspectURL locates the API: the
// token endpoint is its sibling there (foundry-mcp's tools proxy to compute,
// so the proxy base URL would be the wrong host).
func loadOAuth(getenv func(string) string, introspectURL string) (OAuth, error) {
	resource := strings.TrimSpace(getenv(envOAuthResource))
	issuer := strings.TrimSpace(getenv(envOAuthIssuer))
	key := strings.TrimSpace(getenv(envOAuthServiceKey))
	tokenURL := strings.TrimSpace(getenv(envOAuthTokenURL))
	scope := strings.TrimSpace(getenv(envOAuthChallengeScope))
	if resource == "" && issuer == "" && key == "" && tokenURL == "" && scope == "" {
		return OAuth{}, nil
	}
	// Half a configuration would advertise sign-in that cannot complete.
	if resource == "" || issuer == "" || key == "" {
		return OAuth{}, fmt.Errorf("%s, %s and %s must be set together", envOAuthResource, envOAuthIssuer, envOAuthServiceKey)
	}
	if err := checkResource(resource); err != nil {
		return OAuth{}, err
	}
	if err := checkIssuer(issuer); err != nil {
		return OAuth{}, err
	}
	if !strings.HasPrefix(key, serviceKeyPrefix) || strings.ContainsFunc(key, func(r rune) bool { return r <= ' ' || r == 0x7f }) {
		return OAuth{}, errors.New(envOAuthServiceKey + " must be a service account key")
	}
	if tokenURL == "" {
		api, ok := strings.CutSuffix(introspectURL, introspectPath)
		if !ok {
			return OAuth{}, fmt.Errorf("%s is required when %s does not end in %s", envOAuthTokenURL, envIntrospectURL, introspectPath)
		}
		tokenURL = api + "/oauth/token"
	} else if parsed, err := parseNamedBaseURL(envOAuthTokenURL, tokenURL); err != nil {
		return OAuth{}, err
	} else {
		tokenURL = parsed
	}
	switch scope {
	case "":
		scope = defaultChallengeScope
	case "read", "read write":
	default:
		return OAuth{}, fmt.Errorf(`%s must be "read" or "read write"`, envOAuthChallengeScope)
	}
	return OAuth{Resource: resource, Issuer: issuer, TokenURL: tokenURL, ServiceKey: key, ChallengeScope: scope}, nil
}

// checkResource requires the exact public address of the MCP endpoint: clients
// compare it with the address they connected to, character for character.
func checkResource(raw string) error {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Host == "" {
		return fmt.Errorf("%s must be an absolute http(s) URL", envOAuthResource)
	}
	if u.RawQuery != "" || u.Fragment != "" || u.User != nil || u.Path != mcpPath || u.String() != raw {
		return fmt.Errorf("%s must be the public MCP address ending in %s, without query, fragment or userinfo", envOAuthResource, mcpPath)
	}
	return nil
}

// checkIssuer requires an origin: the issuer identifier has no path (RFC 8414).
func checkIssuer(raw string) error {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Host == "" {
		return fmt.Errorf("%s must be an absolute http(s) URL", envOAuthIssuer)
	}
	if u.Path != "" || u.RawQuery != "" || u.Fragment != "" || u.User != nil || u.String() != raw {
		return fmt.Errorf("%s must be an origin without path, query or trailing slash", envOAuthIssuer)
	}
	return nil
}
