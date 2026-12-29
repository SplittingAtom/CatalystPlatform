package server

import (
	"context"
	"fmt"
	"log/slog"
	"net/http"
	"time"

	"github.com/modelcontextprotocol/go-sdk/auth"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/modelcontextprotocol/go-sdk/oauthex"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/config"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/introspect"
)

// Sign-in (OAuth 2.1) wiring shared by both binaries (CAT-359).

const (
	exchangeCacheEntries = 10000
)

// SignIn is what a binary adds to its gate and handler when sign-in is on.
type SignIn struct {
	// Gate is the gate's sign-in configuration.
	Gate *introspect.SignIn
	// ProtectedResource serves the discovery document.
	ProtectedResource http.Handler
}

// NewSignIn builds the sign-in wiring for server from cfg, or returns nil
// when sign-in is not configured. displayName is the name a client shows.
func NewSignIn(ctx context.Context, cfg config.Config, server *mcp.Server, displayName string, logger *slog.Logger) (*SignIn, error) {
	if !cfg.OAuth.Enabled() {
		return nil, nil
	}
	readOnly, err := ReadOnlyTools(ctx, server)
	if err != nil {
		return nil, fmt.Errorf("sign-in: classify tools: %w", err)
	}
	maxBody := cfg.Limits.MaxBodyBytes
	if maxBody <= 0 {
		maxBody = DefaultMaxBodyBytes
	}
	logger.Info("sign-in enabled", "resource", cfg.OAuth.Resource, "issuer", cfg.OAuth.Issuer,
		"read_only_tools", len(readOnly))
	return &SignIn{
		Gate: &introspect.SignIn{
			Resource:       cfg.OAuth.Resource,
			ChallengeScope: cfg.OAuth.ChallengeScope,
			Exchanger: introspect.NewExchanger(&http.Client{}, cfg.OAuth.TokenURL, cfg.OAuth.ServiceKey,
				cfg.IntrospectTimeout, exchangeCacheEntries, time.Now),
			ReadOnlyTools: readOnly,
			MaxBodyBytes:  maxBody,
		},
		ProtectedResource: ProtectedResourceHandler(cfg.OAuth, displayName),
	}, nil
}

// ProtectedResourceHandler serves the RFC 9728 document: this server's own
// address as the resource, Catalyst as its one authorization server, and the
// two scopes (decision D5).
func ProtectedResourceHandler(o config.OAuth, displayName string) http.Handler {
	return auth.ProtectedResourceMetadataHandler(&oauthex.ProtectedResourceMetadata{
		Resource:               o.Resource,
		AuthorizationServers:   []string{o.Issuer},
		ScopesSupported:        []string{"read", "write"},
		BearerMethodsSupported: []string{"header"},
		ResourceName:           displayName,
	})
}

// ReadOnlyTools lists the server's tools and returns the names of those
// annotated read-only. It asks the server itself, over an in-memory session,
// so the answer is what clients are told and no tool can be forgotten: a tool
// without the annotation counts as changing data.
func ReadOnlyTools(ctx context.Context, server *mcp.Server) (map[string]bool, error) {
	serverSide, clientSide := mcp.NewInMemoryTransports()
	ss, err := server.Connect(ctx, serverSide, nil)
	if err != nil {
		return nil, err
	}
	defer ss.Close()
	cs, err := mcp.NewClient(&mcp.Implementation{Name: "tool-classifier", Version: "0"}, nil).Connect(ctx, clientSide, nil)
	if err != nil {
		return nil, err
	}
	defer cs.Close()
	readOnly := make(map[string]bool)
	for tool, err := range cs.Tools(ctx, nil) {
		if err != nil {
			return nil, err
		}
		if tool.Annotations != nil && tool.Annotations.ReadOnlyHint {
			readOnly[tool.Name] = true
		}
	}
	return readOnly, nil
}
