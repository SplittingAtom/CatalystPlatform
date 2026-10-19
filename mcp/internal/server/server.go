// Package server wires the MCP server and its HTTP surface.
package server

import (
	"context"
	"log/slog"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/guard"
)

// ServerName is the serverInfo name clients already know from the Python
// server; the binary is catalyst-mcp but the wire identity is unchanged.
const ServerName = "catalyst"

// Instructions are copied verbatim from mcp_server/server.py.
const Instructions = "Catalyst AI Datalake. Authenticate every call by sending your " +
	"X-API-Key (or Authorization bearer) header on the MCP HTTP " +
	"connection; your key's permissions bound what each tool can " +
	"touch. Table identifiers are catalog.namespace.table."

// Protocol revisions served (spec M4). 2025-03-26 and earlier are not.
const (
	ProtocolStateless = "2026-07-28"
	ProtocolNov2025   = "2025-11-25"
	ProtocolJun2025   = "2025-06-18"
)

// SupportedVersions returns a fresh copy of the served revisions, newest first.
func SupportedVersions() []string {
	return []string{ProtocolStateless, ProtocolNov2025, ProtocolJun2025}
}

// capabilities is static (spec M9): no list-changed notifications, no
// subscriptions, no logging, no completions.
func capabilities() *mcp.ServerCapabilities {
	return &mcp.ServerCapabilities{
		Tools:     &mcp.ToolCapabilities{ListChanged: false},
		Resources: &mcp.ResourceCapabilities{ListChanged: false, Subscribe: false},
		// MCP Apps (spec M12): advertised in initialize and server/discover alike.
		Extensions: map[string]any{uiExtension: map[string]any{"mimeTypes": []string{app.MIMEType}}},
	}
}

// Cache hints (spec M6). Lists are static per release, so hosts may cache
// them; ui:// templates are content-addressed (contentHash, CAT-230).
const (
	listTTLMs       = 300_000   // tools/list, resources/list: 5 minutes
	uiResourceTTLMs = 3_600_000 // resources/read of ui://: 1 hour
	cachePublic     = "public"
	cachePrivate    = "private"
)

// setCacheable decides ttlMs/cacheScope for every result that carries them
// (server/discover, the list methods, resources/read). Tool results carry no
// cache fields in 2026-07-28.
func setCacheable(_ context.Context, req mcp.Request, c *mcp.Cacheable) {
	switch r := req.(type) {
	case *mcp.ListToolsRequest, *mcp.ListResourcesRequest:
		c.TTLMs, c.CacheScope = listTTLMs, cachePublic
	case *mcp.ReadResourceRequest:
		if _, served := app.Lookup(uriOf(r)); served { // exactly the served templates
			c.TTLMs, c.CacheScope = uiResourceTTLMs, cachePublic
			return
		}
		c.TTLMs, c.CacheScope = 0, cachePrivate
	default:
		c.TTLMs, c.CacheScope = 0, cachePrivate
	}
}

func uriOf(r *mcp.ReadResourceRequest) string {
	if r.Params == nil {
		return ""
	}
	return r.Params.URI
}

// NewMCPServer builds the protocol server with its safety middleware. Tools
// and resources are registered by their own packages.
func NewMCPServer(version string, logger *slog.Logger, telemetry ...mcp.Middleware) *mcp.Server {
	server := mcp.NewServer(
		&mcp.Implementation{Name: ServerName, Version: version},
		&mcp.ServerOptions{
			Instructions:              Instructions,
			Capabilities:              capabilities(),
			SupportedProtocolVersions: SupportedVersions(),
			SetCacheable:              setCacheable,
		},
	)
	guard.Install(server, logger, telemetry...)
	registerUIResource(server)
	return server
}
