package server

import "github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"

// ServerName is the serverInfo name clients already know from the Python
// server; the binary is catalyst-mcp but the wire identity is unchanged.
const ServerName = "catalyst"

// Instructions are copied verbatim from mcp_server/server.py.
const Instructions = "Catalyst AI Datalake. Authenticate every call by sending your " +
	"X-API-Key (or Authorization bearer) header on the MCP HTTP " +
	"connection; your key's permissions bound what each tool can " +
	"touch. Table identifiers are catalog.namespace.table."

// FoundryServerName is foundry-mcp's serverInfo name.
const FoundryServerName = "foundry"

// FoundryInstructions are foundry-mcp's initialize instructions.
const FoundryInstructions = "Catalyst Foundry. Authenticate every call by sending your " +
	"X-API-Key (or Authorization bearer) header on the MCP HTTP " +
	"connection; your credential's workspace memberships bound what each " +
	"tool can see. Workspace-scoped tools take workspace_ref."

// Identity is the wire identity one binary serves.
type Identity struct {
	// Name is serverInfo.name.
	Name string
	// Instructions are the initialize instructions.
	Instructions string
	// Templates are the MCP App ui:// templates this server serves. A
	// non-empty set advertises the resources capability and the ui
	// extension (spec M12/M13); resources/list is exactly these.
	Templates []app.Template
}

// Apps reports whether the identity serves MCP Apps.
func (id Identity) Apps() bool { return len(id.Templates) > 0 }

// CatalystIdentity is catalyst-mcp's identity: the lake tools plus the lake
// MCP Apps (Explorer, Lakehouse Picker, Lake Query, Storage).
func CatalystIdentity() Identity {
	return Identity{Name: ServerName, Instructions: Instructions, Templates: app.Templates()}
}

// FoundryIdentity is foundry-mcp's identity: the Foundry tools plus its MCP
// Apps (the Workspace Picker, WS 79b07e43; Cluster Stats and Containers,
// CAT-248; Runtimes, CAT-249; Application Picker, CAT-250).
func FoundryIdentity() Identity {
	return Identity{Name: FoundryServerName, Instructions: FoundryInstructions, Templates: app.FoundryTemplates()}
}
