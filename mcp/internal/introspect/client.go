// Package introspect authenticates every MCP request against the API's
// POST /auth/introspect (contract v1, docs/external-integration/auth-introspection.md;
// spec M14). It authenticates only: no permission is evaluated here.
package introspect

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

// contractVersion is the only `ver` this client accepts (contract §1: fail
// closed on any other).
const contractVersion = "1"

// maxResponseBytes bounds the introspection body we read.
const maxResponseBytes = 64 << 10

// ErrUnavailable means the credential could not be validated: introspect was
// unreachable, timed out, answered non-200, or with an unknown version or a
// malformed body. Callers deny (HTTP 503).
var ErrUnavailable = errors.New("introspection unavailable")

// RateLimitedError is introspect's own 429; RetryAfter is passed through.
type RateLimitedError struct{ RetryAfter string }

func (e *RateLimitedError) Error() string { return "introspection rate limited" }

// Principal is who the credential belongs to. It is used for limits,
// metrics and logs only (spec M14).
type Principal struct {
	Sub           string
	PrincipalType string
	TokenType     string
	// Audience and Scope are set for sign-in tokens only: the one MCP
	// server the token is for, and what the person consented to.
	Audience string
	Scope    string
}

// Result is one introspection outcome. Expires is set for JWTs only.
// Cacheable is false for a JWT without exp: its lifetime is unknown.
type Result struct {
	Active    bool
	Principal Principal
	Expires   time.Time
	Cacheable bool
}

// Client calls POST /auth/introspect with self-introspection.
type Client struct {
	http    *http.Client
	url     string
	timeout time.Duration
	// edgeSecret is EDGE_PROXY_SECRET: sent as X-Catalyst-Edge with the
	// resolved client IP so the API honours it, and used by the gate to
	// verify that an inbound request crossed the edge proxy (CAT-204).
	edgeSecret string
}

// WithEdgeSecret returns a copy of the client that attests forwarded IPs.
func (c *Client) WithEdgeSecret(secret string) *Client {
	cp := *c
	cp.edgeSecret = secret
	return &cp
}

// EdgeSecret is the configured edge secret ("" = XFF is never trusted).
func (c *Client) EdgeSecret() string { return c.edgeSecret }

// NewClient builds a Client for the absolute introspect URL. It never
// follows redirects: the credential must not travel to another host, and
// another host's answer must not be trusted (any 3xx is ErrUnavailable).
func NewClient(httpClient *http.Client, url string, timeout time.Duration) *Client {
	noRedirects := *httpClient
	noRedirects.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return &Client{http: &noRedirects, url: url, timeout: timeout}
}

type wireResponse struct {
	Active        *bool  `json:"active"`
	Ver           string `json:"ver"`
	Sub           string `json:"sub"`
	PrincipalType string `json:"principal_type"`
	TokenType     string `json:"token_type"`
	Exp           int64  `json:"exp"`
	Aud           string `json:"aud"`
	OAuthScope    string `json:"oauth_scope"`
}

// Introspect validates cred by sending it in its own header. forwardedFor,
// when non-empty, is sent as X-Forwarded-For so the API's per-IP budget is
// the end client's, not this server's (contract §6).
func (c *Client) Introspect(ctx context.Context, cred auth.Credential, forwardedFor string) (Result, error) {
	return c.IntrospectFor(ctx, cred, forwardedFor, "")
}

// IntrospectFor is Introspect by the MCP server at address resource. A
// sign-in token is active only for the server it was issued for, so the
// request names the server asking (contract §2.2). resource is sent for
// sign-in tokens alone: keys and session tokens are introspected with exactly
// the request they always were.
func (c *Client) IntrospectFor(ctx context.Context, cred auth.Credential, forwardedFor, resource string) (Result, error) {
	ctx, cancel := context.WithTimeout(ctx, c.timeout)
	defer cancel()
	var sent io.Reader
	named := resource != "" && IsSignInValue(cred.Secret())
	if named {
		raw, err := json.Marshal(map[string]string{"resource": resource})
		if err != nil {
			return Result{}, ErrUnavailable
		}
		sent = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.url, sent)
	if err != nil {
		return Result{}, ErrUnavailable
	}
	cred.Apply(req.Header)
	if named {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Header.Set("Accept", "application/json")
	if forwardedFor != "" {
		req.Header.Set("X-Forwarded-For", forwardedFor)
		if c.edgeSecret != "" {
			req.Header.Set("X-Catalyst-Edge", c.edgeSecret)
		}
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return Result{}, ErrUnavailable
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseBytes))
	if err != nil {
		return Result{}, ErrUnavailable
	}
	switch resp.StatusCode {
	case http.StatusOK:
		return parse(body)
	case http.StatusTooManyRequests:
		return Result{}, &RateLimitedError{RetryAfter: delaySeconds(resp.Header.Get("Retry-After"))}
	default:
		return Result{}, ErrUnavailable
	}
}

func parse(body []byte) (Result, error) {
	var w wireResponse
	if err := json.Unmarshal(body, &w); err != nil || w.Active == nil {
		return Result{}, ErrUnavailable
	}
	if !*w.Active {
		return Result{Active: false}, nil
	}
	if w.Ver != contractVersion || w.Sub == "" {
		return Result{}, ErrUnavailable
	}
	res := Result{Active: true, Principal: Principal{Sub: w.Sub, PrincipalType: w.PrincipalType, TokenType: w.TokenType,
		Audience: w.Aud, Scope: w.OAuthScope}, Cacheable: true}
	if w.Exp > 0 {
		res.Expires = time.Unix(w.Exp, 0)
	} else if w.TokenType == tokenTypeJWT {
		res.Cacheable = false // a JWT's lifetime bounds every cache entry (contract §5)
	}
	return res, nil
}

const tokenTypeJWT = "jwt"

// delaySeconds passes through a delta-seconds Retry-After and drops anything else.
func delaySeconds(v string) string {
	v = strings.TrimSpace(v)
	if v == "" || len(v) > maxRetryAfterDigits || strings.Trim(v, "0123456789") != "" {
		return ""
	}
	return v
}

const maxRetryAfterDigits = 6
