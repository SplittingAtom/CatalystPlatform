package introspect

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

// Sign-in (OAuth 2.1) for the MCP servers: docs/specs/mcp-sign-in.md, CAT-359.
//
// A sign-in access token is validated like every other credential, by
// introspection, with two differences. It is valid for one server only, so
// the gate tells introspection which server is asking and checks the audience
// in the answer. And it is never forwarded: the gate exchanges it for an
// internal token and the tools call upstream with that (decision D2).

const (
	// SignInPrefix marks every value of the sign-in token family.
	SignInPrefix = "cmcp_"
	// accessTokenPrefix marks the one member a client may present here.
	accessTokenPrefix = "cmcp_at_"

	tokenTypeSignIn   = "mcp_oauth"
	tokenTypeInternal = "mcp_internal"

	scopeRead  = "read"
	scopeWrite = "write"

	// signInCacheTTL caps how long an active sign-in answer is reused, so a
	// revoked connection stops within 30 s end to end (contract §5: the API
	// does not cache this token type at all).
	signInCacheTTL = 25 * time.Second

	// exchangeReuseMargin is how long before its expiry an internal token
	// stops being reused: a tool call that starts now must be able to finish.
	exchangeReuseMargin = 60 * time.Second

	grantTokenExchange = "urn:ietf:params:oauth:grant-type:token-exchange"
	tokenTypeAccess    = "urn:ietf:params:oauth:token-type:access_token"

	// ProtectedResourcePath is where the discovery document of a resource
	// whose address ends in /mcp lives (RFC 9728 section 3.1).
	ProtectedResourcePath = "/.well-known/oauth-protected-resource/mcp"
	// ProtectedResourceRootPath is the fallback clients try second.
	ProtectedResourceRootPath = "/.well-known/oauth-protected-resource"

	methodToolsCall = "tools/call"
)

// IsSignInValue reports whether secret belongs to the sign-in token family.
func IsSignInValue(secret string) bool { return strings.HasPrefix(secret, SignInPrefix) }

// SignIn is the gate's sign-in configuration.
type SignIn struct {
	// Resource is this server's public MCP address: the audience.
	Resource string
	// ChallengeScope is the scope a 401 asks for.
	ChallengeScope string
	// Exchanger trades a validated sign-in token for an internal one.
	Exchanger *Exchanger
	// ReadOnlyTools names the tools a read-only connection may call.
	ReadOnlyTools map[string]bool
	// MaxBodyBytes bounds the request body read to find the tool name.
	MaxBodyBytes int64
}

// metadataURL is the discovery document's address, on the resource's own origin.
func (s *SignIn) metadataURL() string {
	u, err := url.Parse(s.Resource)
	if err != nil {
		return ""
	}
	return u.Scheme + "://" + u.Host + ProtectedResourcePath
}

// challenge builds a WWW-Authenticate value. Parameters are comma-separated:
// strict clients read nothing after a parameter that is not followed by one.
func (s *SignIn) challenge(oauthError, description, scope string) string {
	parts := []string{`realm="catalyst"`}
	if oauthError != "" {
		parts = append(parts, `error="`+oauthError+`"`)
	}
	if description != "" {
		parts = append(parts, `error_description="`+description+`"`)
	}
	if scope != "" {
		parts = append(parts, `scope="`+scope+`"`)
	}
	parts = append(parts, `resource_metadata="`+s.metadataURL()+`"`)
	return "Bearer " + strings.Join(parts, ", ")
}

// audienceMatches compares the answer's audience with this server, exactly.
func (s *SignIn) audienceMatches(aud string) bool {
	return aud != "" && subtle.ConstantTimeCompare([]byte(aud), []byte(s.Resource)) == 1
}

// hasScope reports whether scopes (space-separated) grants want. write
// includes read.
func hasScope(scopes, want string) bool {
	for _, s := range strings.Fields(scopes) {
		if s == want || (want == scopeRead && s == scopeWrite) {
			return true
		}
	}
	return false
}

// errBodyTooLarge is a request body over the limit, found while looking for
// the tool name.
var errBodyTooLarge = errors.New("request body too large")

// rpcCall is the part of a JSON-RPC message the scope check reads.
type rpcCall struct {
	Method string `json:"method"`
	Params struct {
		Name string `json:"name"`
	} `json:"params"`
}

// calledTools returns the names of the tools a request body calls (none when
// it holds no tools/call) and restores the body for the next handler. A body
// may be one message or, on older protocol versions, an array of them. A
// tools/call without a usable name is reported as the empty name, which no
// connection may call.
func calledTools(r *http.Request, max int64) ([]string, error) {
	if r.Method != http.MethodPost || r.Body == nil {
		return nil, nil
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, max+1))
	if err != nil {
		return nil, err
	}
	if int64(len(raw)) > max {
		return nil, errBodyTooLarge
	}
	_ = r.Body.Close()
	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	var calls []rpcCall
	if trimmed := bytes.TrimLeft(raw, " \t\r\n"); len(trimmed) > 0 && trimmed[0] == '[' {
		var batch []json.RawMessage
		if err := json.Unmarshal(raw, &batch); err != nil {
			return nil, nil // not JSON-RPC: the protocol layer refuses it
		}
		for _, item := range batch {
			var call rpcCall
			_ = json.Unmarshal(item, &call) // a non-object keeps the method it parsed, if any
			calls = append(calls, call)
		}
	} else {
		var call rpcCall
		_ = json.Unmarshal(raw, &call)
		calls = append(calls, call)
	}
	var names []string
	for _, call := range calls {
		if call.Method == methodToolsCall {
			names = append(names, call.Params.Name)
		}
	}
	return names, nil
}

// ErrExchangeRefused means the API will not exchange this token: it is no
// longer active. The caller answers 401.
var ErrExchangeRefused = errors.New("token exchange refused")

// ErrExchangeMisconfigured means the API refused this server, not the token:
// its service key is wrong or it is not registered on the resource.
var ErrExchangeMisconfigured = errors.New("token exchange misconfigured")

// Exchanger trades sign-in tokens for internal tokens (RFC 8693) and reuses
// each internal token until shortly before it expires.
type Exchanger struct {
	http    *http.Client
	url     string
	key     string
	timeout time.Duration
	now     func() time.Time
	max     int

	mu      sync.Mutex
	entries map[[sha256.Size]byte]exchanged
}

type exchanged struct {
	token   string
	expires time.Time
}

// NewExchanger builds an Exchanger for the token endpoint at tokenURL,
// authenticating with this server's service key. It never follows redirects.
func NewExchanger(httpClient *http.Client, tokenURL, serviceKey string, timeout time.Duration, maxEntries int, now func() time.Time) *Exchanger {
	noRedirects := *httpClient
	noRedirects.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return &Exchanger{http: &noRedirects, url: tokenURL, key: serviceKey, timeout: timeout, now: now,
		max: max(maxEntries, 1), entries: make(map[[sha256.Size]byte]exchanged)}
}

// Internal returns an internal token for the validated sign-in token.
func (e *Exchanger) Internal(ctx context.Context, signInToken string) (string, error) {
	key := sha256.Sum256([]byte(signInToken))
	now := e.now()
	e.mu.Lock()
	if hit, ok := e.entries[key]; ok {
		if now.Add(exchangeReuseMargin).Before(hit.expires) {
			e.mu.Unlock()
			return hit.token, nil
		}
		delete(e.entries, key)
	}
	e.mu.Unlock()

	token, expires, err := e.exchange(ctx, signInToken)
	if err != nil {
		return "", err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if len(e.entries) >= e.max {
		for k, v := range e.entries {
			if !now.Before(v.expires) || len(e.entries) >= e.max {
				delete(e.entries, k)
			}
		}
	}
	e.entries[key] = exchanged{token: token, expires: expires}
	return token, nil
}

// Forget drops the cached internal token of a sign-in token that is no
// longer active.
func (e *Exchanger) Forget(signInToken string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	delete(e.entries, sha256.Sum256([]byte(signInToken)))
}

func (e *Exchanger) exchange(ctx context.Context, signInToken string) (string, time.Time, error) {
	ctx, cancel := context.WithTimeout(ctx, e.timeout)
	defer cancel()
	form := url.Values{
		"grant_type":         {grantTokenExchange},
		"subject_token":      {signInToken},
		"subject_token_type": {tokenTypeAccess},
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, e.url, strings.NewReader(form.Encode()))
	if err != nil {
		return "", time.Time{}, ErrUnavailable
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("Accept", "application/json")
	req.Header.Set("X-API-Key", e.key)
	resp, err := e.http.Do(req)
	if err != nil {
		return "", time.Time{}, ErrUnavailable
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseBytes))
	if err != nil {
		return "", time.Time{}, ErrUnavailable
	}
	var wire struct {
		AccessToken string `json:"access_token"`
		ExpiresIn   int64  `json:"expires_in"`
		Error       string `json:"error"`
	}
	_ = json.Unmarshal(body, &wire)
	switch {
	case resp.StatusCode == http.StatusOK:
		if wire.AccessToken == "" || wire.ExpiresIn <= 0 || !strings.HasPrefix(wire.AccessToken, SignInPrefix) {
			return "", time.Time{}, ErrUnavailable
		}
		return wire.AccessToken, e.now().Add(time.Duration(wire.ExpiresIn) * time.Second), nil
	case resp.StatusCode == http.StatusTooManyRequests:
		return "", time.Time{}, &RateLimitedError{RetryAfter: delaySeconds(resp.Header.Get("Retry-After"))}
	case wire.Error == "invalid_grant":
		return "", time.Time{}, ErrExchangeRefused
	case wire.Error == "invalid_client" || wire.Error == "invalid_target" || wire.Error == "unauthorized_client":
		return "", time.Time{}, ErrExchangeMisconfigured
	default:
		return "", time.Time{}, ErrUnavailable
	}
}

// internalCredential is the credential the tools send upstream in place of
// the sign-in token.
func internalCredential(token string) (auth.Credential, error) {
	h := http.Header{}
	h.Set("Authorization", "Bearer "+token)
	cred, ok, err := auth.FromHeader(h)
	if err != nil || !ok {
		return auth.Credential{}, ErrUnavailable
	}
	return cred, nil
}
