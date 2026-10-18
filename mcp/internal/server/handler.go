package server

import (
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
)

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
	// Authenticate wraps the MCP endpoint with the introspection gate
	// (spec M14). Required: NewHandler panics without it, so the server can
	// never start unauthenticated by omission.
	Authenticate func(http.Handler) http.Handler
}

// NewHandler returns the process's root handler.
func NewHandler(opts HandlerOptions) http.Handler {
	server := opts.MCP
	streamable := mcp.NewStreamableHTTPHandler(
		func(*http.Request) *mcp.Server { return server },
		&mcp.StreamableHTTPOptions{Stateless: true},
	)
	logger := opts.Logger
	if logger == nil {
		logger = slog.New(slog.NewTextHandler(io.Discard, nil))
	}
	if opts.Authenticate == nil {
		panic("server: HandlerOptions.Authenticate is required")
	}
	// Order: Host policy, exactly one credential, introspection, then JSON-RPC.
	mcpHandler := requireAllowedHost(slices.Clone(opts.AllowedHosts),
		auth.RequireSingleCredential(logger, opts.Authenticate(streamable)))

	mux := http.NewServeMux()
	mux.Handle(PathMCP, mcpHandler)
	mux.Handle(PathMCPSlash, exactPath(PathMCPSlash, mcpHandler))
	mux.HandleFunc("GET "+PathHealthz, orOK(opts.Healthz))
	mux.HandleFunc("GET "+PathReadyz, orOK(opts.Readyz))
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
