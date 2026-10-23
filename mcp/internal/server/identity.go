package server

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
	// Apps serves the MCP Apps ui:// templates and advertises the resources
	// capability and the ui extension (spec M12/M13).
	Apps bool
}

// CatalystIdentity is catalyst-mcp's identity: the lake tools plus MCP Apps.
func CatalystIdentity() Identity {
	return Identity{Name: ServerName, Instructions: Instructions, Apps: true}
}

// FoundryIdentity is foundry-mcp's identity: tools only, no ui:// resources.
func FoundryIdentity() Identity {
	return Identity{Name: FoundryServerName, Instructions: FoundryInstructions}
}
