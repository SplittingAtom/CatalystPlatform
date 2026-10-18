// Package server wires the MCP server and its HTTP surface.
package server

import (
	"log/slog"

	"github.com/modelcontextprotocol/go-sdk/mcp"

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
	}
}

// NewMCPServer builds the protocol server with its safety middleware. Tools
// and resources are registered by their own packages.
func NewMCPServer(version string, logger *slog.Logger) *mcp.Server {
	server := mcp.NewServer(
		&mcp.Implementation{Name: ServerName, Version: version},
		&mcp.ServerOptions{
			Instructions:              Instructions,
			Capabilities:              capabilities(),
			SupportedProtocolVersions: SupportedVersions(),
		},
	)
	guard.Install(server, logger)
	return server
}
