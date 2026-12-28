package introspect

import (
	"context"
	"crypto/subtle"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"net/netip"
	"strings"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

// PrincipalHeader carries the authenticated sub from the gate to tool
// handlers (they see HTTP headers, not the request context). The gate strips
// any inbound value first, so a client can never supply it; the proxy builds
// fresh upstream requests, so it never leaves the process.
const PrincipalHeader = "X-Catalyst-Mcp-Principal"

// PrincipalTypeHeader carries principal_type the same way (metrics label).
const PrincipalTypeHeader = "X-Catalyst-Mcp-Principal-Type"

// wwwAuthenticate is the 401 challenge while sign-in is off: no
// resource_metadata, because the server then offers no OAuth (spec M22).
const wwwAuthenticate = `Bearer realm="catalyst"`

type principalKey struct{}

// WithPrincipal returns a context carrying p.
func WithPrincipal(ctx context.Context, p Principal) context.Context {
	return context.WithValue(ctx, principalKey{}, p)
}

// FromContext returns the authenticated principal of the request.
func FromContext(ctx context.Context) (Principal, bool) {
	p, ok := ctx.Value(principalKey{}).(Principal)
	return p, ok
}

// Gate authenticates every request before any JSON-RPC is read. It runs
// after auth.RequireSingleCredential, which has already refused two or
// malformed credentials.
type Gate struct {
	client   *Client
	cache    *Cache
	logger   *slog.Logger
	inflight chan struct{}
	onCache  func(hit bool)
	// signIn is nil when sign-in is off: the gate then behaves exactly as it
	// did before sign-in existed.
	signIn *SignIn
}

// WithSignIn returns a copy of the gate that also accepts sign-in tokens
// issued for this server (CAT-359).
func (g *Gate) WithSignIn(s *SignIn) *Gate {
	cp := *g
	cp.signIn = s
	return &cp
}

// WithCacheObserver returns a copy of the gate that reports cache hits and misses.
func (g *Gate) WithCacheObserver(f func(hit bool)) *Gate {
	cp := *g
	cp.onCache = f
	return &cp
}

// DefaultMaxInflight caps concurrent introspection calls per pod.
const DefaultMaxInflight = 64

// NewGate builds a Gate.
func NewGate(client *Client, cache *Cache, logger *slog.Logger) *Gate {
	return &Gate{client: client, cache: cache, logger: logger, inflight: make(chan struct{}, DefaultMaxInflight)}
}

// WithMaxInflight returns a copy of the gate allowing at most n concurrent
// introspection calls; beyond that requests fail closed with 503 rather than
// piling onto the API (security review, CAT-224).
func (g *Gate) WithMaxInflight(n int) *Gate {
	cp := *g
	cp.inflight = make(chan struct{}, max(n, 1))
	return &cp
}

// Wrap returns next behind the gate.
func (g *Gate) Wrap(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, in *http.Request) {
		r := in.Clone(in.Context()) // headers are edited below; never the caller's map
		r.Header.Del(PrincipalHeader)
		r.Header.Del(PrincipalTypeHeader)
		cred, ok := auth.FromContext(r.Context())
		if !ok {
			g.unauthorized(w, "")
			return
		}
		principal, cached := g.cache.Get(cred.Secret())
		if g.onCache != nil {
			g.onCache(cached)
		}
		if !cached {
			var err error
			principal, err = g.introspect(r, cred)
			if err != nil {
				if errors.Is(err, errInactive) && g.signIn != nil && IsSignInValue(cred.Secret()) {
					// The connection has ended: its internal token is not kept.
					g.signIn.Exchanger.Forget(cred.Secret())
				}
				g.deny(w, err)
				return
			}
		}
		if IsSignInValue(cred.Secret()) || principal.TokenType == tokenTypeSignIn || principal.TokenType == tokenTypeInternal {
			internal, proceed := g.admitSignIn(w, r, cred, principal)
			if !proceed {
				return
			}
			// The tools read the credential from the request's headers: from
			// here on it is the internal token, never the sign-in token.
			internal.Apply(r.Header)
			r = r.WithContext(auth.WithCredential(r.Context(), internal))
		}
		r.Header.Set(PrincipalHeader, principal.Sub)
		if principal.PrincipalType != "" {
			r.Header.Set(PrincipalTypeHeader, principal.PrincipalType)
		}
		next.ServeHTTP(w, r.WithContext(WithPrincipal(r.Context(), principal)))
	})
}

var (
	errInactive = errors.New("credential inactive")
	errBusy     = errors.New("too many concurrent introspections")
)

func (g *Gate) introspect(r *http.Request, cred auth.Credential) (Principal, error) {
	select {
	case g.inflight <- struct{}{}:
		defer func() { <-g.inflight }()
	default:
		return Principal{}, errBusy
	}
	resource := ""
	if g.signIn != nil {
		resource = g.signIn.Resource
	}
	res, err := g.client.IntrospectFor(r.Context(), cred, forwardedFor(r, g.client.EdgeSecret()), resource)
	if err != nil {
		return Principal{}, err
	}
	if !res.Active {
		return Principal{}, errInactive
	}
	if res.Cacheable {
		expires := res.Expires
		if res.Principal.TokenType == tokenTypeSignIn {
			if limit := g.cache.now().Add(signInCacheTTL); expires.IsZero() || limit.Before(expires) {
				expires = limit
			}
		}
		g.cache.Put(cred.Secret(), res.Principal, expires)
	}
	g.logger.Debug("authenticated", "sub", res.Principal.Sub)
	return res.Principal, nil
}

// admitSignIn applies the sign-in rules to an active credential from the
// sign-in token family and returns the internal credential to call upstream
// with. When it returns false the response has been written.
func (g *Gate) admitSignIn(w http.ResponseWriter, r *http.Request, cred auth.Credential, p Principal) (auth.Credential, bool) {
	s := g.signIn
	// Only a sign-in access token, answered as one, issued for this server.
	// An internal token is for Catalyst's own services and is refused here.
	if s == nil || p.TokenType != tokenTypeSignIn || !strings.HasPrefix(cred.Secret(), accessTokenPrefix) || !s.audienceMatches(p.Audience) {
		g.logger.Info("credential rejected", "reason", "not_for_this_server")
		g.cache.Delete(cred.Secret())
		g.unauthorized(w, "invalid_token")
		return auth.Credential{}, false
	}
	if !hasScope(p.Scope, scopeRead) {
		g.forbidden(w, scopeRead, "This connection does not include the read scope.")
		return auth.Credential{}, false
	}
	if !hasScope(p.Scope, scopeWrite) {
		tools, err := calledTools(r, s.MaxBodyBytes)
		if errors.Is(err, errBodyTooLarge) {
			http.Error(w, "request body too large", http.StatusRequestEntityTooLarge)
			return auth.Credential{}, false
		}
		if err != nil {
			http.Error(w, "bad request", http.StatusBadRequest)
			return auth.Credential{}, false
		}
		for _, tool := range tools {
			if !s.ReadOnlyTools[tool] {
				g.logger.Info("tool refused", "reason", "insufficient_scope", "sub", p.Sub)
				g.forbidden(w, scopeWrite, "This tool changes data. The connection is read-only.")
				return auth.Credential{}, false
			}
		}
	}
	token, err := s.Exchanger.Internal(r.Context(), cred.Secret())
	if err != nil {
		g.denyExchange(w, cred, err)
		return auth.Credential{}, false
	}
	internal, err := internalCredential(token)
	if err != nil {
		g.deny(w, err)
		return auth.Credential{}, false
	}
	return internal, true
}

func (g *Gate) denyExchange(w http.ResponseWriter, cred auth.Credential, err error) {
	switch {
	case errors.Is(err, ErrExchangeRefused):
		// Revoked or expired since it was introspected.
		g.cache.Delete(cred.Secret())
		g.logger.Info("credential rejected", "reason", "inactive")
		g.unauthorized(w, "invalid_token")
	case errors.Is(err, ErrExchangeMisconfigured):
		g.logger.Error("token exchange refused this server: check its service key and its resource registration")
		http.Error(w, "authentication unavailable", http.StatusServiceUnavailable)
	default:
		g.deny(w, err)
	}
}

// forbidden answers 403 insufficient_scope, naming the scope needed (RFC 6750
// section 3.1; MCP authorization, scope step-up).
func (g *Gate) forbidden(w http.ResponseWriter, scope, description string) {
	w.Header().Set("WWW-Authenticate", g.signIn.challenge("insufficient_scope", description, scope))
	http.Error(w, "insufficient scope", http.StatusForbidden)
}

func (g *Gate) deny(w http.ResponseWriter, err error) {
	var limited *RateLimitedError
	switch {
	case errors.Is(err, errInactive):
		g.logger.Info("credential rejected", "reason", "inactive")
		g.unauthorized(w, "invalid_token")
	case errors.As(err, &limited):
		g.logger.Warn("introspection rate limited")
		if limited.RetryAfter != "" {
			w.Header().Set("Retry-After", limited.RetryAfter)
		}
		http.Error(w, "rate limited", http.StatusTooManyRequests)
	case errors.Is(err, errBusy):
		g.logger.Warn("introspection saturated; failing closed")
		http.Error(w, "authentication busy", http.StatusServiceUnavailable)
	default:
		g.logger.Warn("introspection unavailable; failing closed")
		http.Error(w, "authentication unavailable", http.StatusServiceUnavailable)
	}
}

// unauthorized answers 401. With sign-in on, the challenge tells a client
// where this server's discovery document is and which scope to ask for;
// oauthError is "invalid_token" when a credential was presented and refused,
// empty when there was none (RFC 6750 section 3).
func (g *Gate) unauthorized(w http.ResponseWriter, oauthError string) {
	challenge := wwwAuthenticate
	if g.signIn != nil {
		challenge = g.signIn.challenge(oauthError, "", g.signIn.ChallengeScope)
	}
	w.Header().Set("WWW-Authenticate", challenge)
	http.Error(w, "unauthorized", http.StatusUnauthorized)
}

// EdgeHeader is set by Traefik (overwriting any client value) to the shared
// edge secret on public routes.
const EdgeHeader = "X-Catalyst-Edge"

// forwardedFor resolves the end client's IP (CAT-204). The inbound
// X-Forwarded-For is honoured only when X-Catalyst-Edge matches the configured
// secret (constant-time); then the RIGHT-most hop is the client, since Traefik
// appends the real peer and hops to its left are caller-supplied. Otherwise
// (or when the chain is garbled) it is this hop's transport peer. A single IP
// is returned, never a client-supplied chain.
func forwardedFor(r *http.Request, edgeSecret string) string {
	peer := r.RemoteAddr
	if host, _, err := net.SplitHostPort(peer); err == nil {
		peer = host
	}
	presented := r.Header.Get(EdgeHeader)
	if edgeSecret == "" || presented == "" ||
		subtle.ConstantTimeCompare([]byte(presented), []byte(edgeSecret)) != 1 {
		return peer
	}
	inbound := r.Header.Get("X-Forwarded-For")
	if inbound == "" {
		return peer
	}
	hops := strings.Split(inbound, ",")
	last := strings.TrimSpace(hops[len(hops)-1])
	if ip, err := netip.ParseAddr(last); err == nil {
		return ip.String()
	}
	return peer
}
