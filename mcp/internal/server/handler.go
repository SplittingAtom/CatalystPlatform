package server

import (
	"bufio"
	"bytes"
	"io"
	"log/slog"
	"net"
	"net/http"
	"slices"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/auth"
)

// MCP endpoint paths. Both are served (spec M3; CAT-194's trailing-slash quirk).
const (
	PathMCP      = "/mcp"
	PathMCPSlash = "/mcp/"
	PathHealthz  = "/healthz"
	PathReadyz   = "/readyz"
	PathMetrics  = "/metrics"
	// The OAuth discovery document of a resource at /mcp (RFC 9728 section
	// 3.1), and the root form clients fall back to.
	PathProtectedResource     = "/.well-known/oauth-protected-resource/mcp"
	PathProtectedResourceRoot = "/.well-known/oauth-protected-resource"
)

// DefaultMaxBodyBytes is the request body limit (spec M16: 1 MiB).
const DefaultMaxBodyBytes = 1 << 20

// HandlerOptions carries the dependencies of the HTTP surface.
type HandlerOptions struct {
	MCP *mcp.Server
	// Readyz answers the readiness probe; nil means always ready (tests).
	Readyz http.HandlerFunc
	// Healthz answers the liveness probe; nil means always 200.
	Healthz http.HandlerFunc
	// AllowedHosts, when non-empty, rejects /mcp requests whose Host is not listed (421).
	AllowedHosts []string
	// Logger receives request-level warnings; nil discards them.
	Logger *slog.Logger
	// MaxBodyBytes caps a request body (413); zero means DefaultMaxBodyBytes.
	MaxBodyBytes int64
	// RateLimit wraps the endpoint after authentication (spec M16); nil
	// means no rate limit (tests).
	RateLimit func(http.Handler) http.Handler
	// Metrics serves GET /metrics (outside the gate; in-cluster scrape only,
	// the ingress routes /mcp alone). Nil means no /metrics.
	Metrics http.Handler
	// CountRejections wraps the endpoint to count refusals before JSON-RPC;
	// nil means none.
	CountRejections func(http.Handler) http.Handler
	// ProtectedResource serves this server's OAuth discovery document (RFC
	// 9728) when sign-in is on. It is public by definition, so it sits
	// outside the gate, behind the Host policy only. Nil means sign-in is
	// off and the paths answer 404.
	ProtectedResource http.Handler
	// Authenticate wraps the MCP endpoint with the introspection gate
	// (spec M14). Required: NewHandler panics without it, so the server can
	// never start unauthenticated by omission.
	Authenticate func(http.Handler) http.Handler
}

// NewHandler returns the process's root handler.
func NewHandler(opts HandlerOptions) http.Handler {
	server := opts.MCP
	maxBody := opts.MaxBodyBytes
	if maxBody <= 0 {
		maxBody = DefaultMaxBodyBytes
	}
	streamable := mcp.NewStreamableHTTPHandler(
		func(*http.Request) *mcp.Server { return server },
		&mcp.StreamableHTTPOptions{Stateless: true, MaxRequestBodyBytes: maxBody},
	)
	logger := opts.Logger
	if logger == nil {
		logger = slog.New(slog.NewTextHandler(io.Discard, nil))
	}
	if opts.Authenticate == nil {
		panic("server: HandlerOptions.Authenticate is required")
	}
	rateLimit := opts.RateLimit
	if rateLimit == nil {
		rateLimit = func(next http.Handler) http.Handler { return next }
	}
	// Order: Host policy, body size, exactly one credential, introspection,
	// rate limit, then JSON-RPC.
	count := opts.CountRejections
	if count == nil {
		count = func(next http.Handler) http.Handler { return next }
	}
	mcpHandler := requireAllowedHost(slices.Clone(opts.AllowedHosts), count(
		limitDeclaredBody(maxBody,
			auth.RequireSingleCredential(logger, opts.Authenticate(rateLimit(streamable))))))

	mux := http.NewServeMux()
	mux.Handle(PathMCP, mcpHandler)
	mux.Handle(PathMCPSlash, exactPath(PathMCPSlash, mcpHandler))
	mux.HandleFunc("GET "+PathHealthz, orOK(opts.Healthz))
	mux.HandleFunc("GET "+PathReadyz, orOK(opts.Readyz))
	if opts.Metrics != nil {
		mux.Handle("GET "+PathMetrics, opts.Metrics)
	}
	if opts.ProtectedResource != nil {
		discovery := requireAllowedHost(slices.Clone(opts.AllowedHosts), opts.ProtectedResource)
		mux.Handle(PathProtectedResource, discovery)
		mux.Handle(PathProtectedResourceRoot, discovery)
	}
	return mux
}

// exactPath stops a subtree pattern such as "/mcp/" from matching "/mcp/x".
func exactPath(path string, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != path {
			http.NotFound(w, r)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// batchPeekBytes bounds the leading whitespace inspected for a batch.
const batchPeekBytes = 512

// limitDeclaredBody refuses, before the credential is introspected, a
// declared oversized body (413) and any JSON-RPC batch (400): batches left the
// protocol in 2025-06-18, the oldest revision served, and one would otherwise
// spend a single rate-limit token on many calls (CAT-225 review). Undeclared
// (chunked) bodies are capped by the SDK while it reads them.
func limitDeclaredBody(max int64, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.ContentLength > max {
			http.Error(w, "request body too large", http.StatusRequestEntityTooLarge)
			return
		}
		if r.Method != http.MethodPost || r.Body == nil {
			next.ServeHTTP(w, r)
			return
		}
		peeked := bufio.NewReaderSize(r.Body, batchPeekBytes)
		if isBatch(peeked) {
			http.Error(w, "JSON-RPC batches are not supported", http.StatusBadRequest)
			return
		}
		body := struct {
			io.Reader
			io.Closer
		}{peeked, r.Body}
		out := r.Clone(r.Context())
		out.Body = body
		next.ServeHTTP(w, out)
	})
}

// isBatch reports whether the first non-whitespace byte is '['.
func isBatch(br *bufio.Reader) bool {
	buf, _ := br.Peek(batchPeekBytes)
	trimmed := bytes.TrimLeft(buf, " \t\r\n")
	return len(trimmed) > 0 && trimmed[0] == '['
}

func orOK(h http.HandlerFunc) http.HandlerFunc {
	if h != nil {
		return h
	}
	return func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) }
}

func requireAllowedHost(allowed []string, next http.Handler) http.Handler {
	if len(allowed) == 0 {
		return next
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !hostAllowed(r, allowed) {
			http.Error(w, "misdirected request", http.StatusMisdirectedRequest)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// hostAllowed compares the request Host case-insensitively, ignoring any
// port, IPv6 brackets and a trailing root dot.
func hostAllowed(r *http.Request, allowed []string) bool {
	host := normalizeHost(r.Host)
	return slices.ContainsFunc(allowed, func(a string) bool { return strings.EqualFold(normalizeHost(a), host) })
}

func normalizeHost(host string) string {
	if h, _, err := net.SplitHostPort(host); err == nil {
		host = h
	}
	host = strings.TrimSuffix(strings.TrimPrefix(host, "["), "]")
	return strings.TrimSuffix(host, ".")
}
