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

// wwwAuthenticate is the 401 challenge. No resource_metadata: there is no
// OAuth authorization server (spec M22).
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
			unauthorized(w)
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
				g.deny(w, err)
				return
			}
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
	res, err := g.client.Introspect(r.Context(), cred, forwardedFor(r, g.client.EdgeSecret()))
	if err != nil {
		return Principal{}, err
	}
	if !res.Active {
		return Principal{}, errInactive
	}
	if res.Cacheable {
		g.cache.Put(cred.Secret(), res.Principal, res.Expires)
	}
	g.logger.Debug("authenticated", "sub", res.Principal.Sub)
	return res.Principal, nil
}

func (g *Gate) deny(w http.ResponseWriter, err error) {
	var limited *RateLimitedError
	switch {
	case errors.Is(err, errInactive):
		g.logger.Info("credential rejected", "reason", "inactive")
		unauthorized(w)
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

func unauthorized(w http.ResponseWriter) {
	w.Header().Set("WWW-Authenticate", wwwAuthenticate)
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
