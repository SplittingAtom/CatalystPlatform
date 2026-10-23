// Package foundrytools registers foundry-mcp's tools. Like the catalyst-mcp
// tools, every tool will be one upstream REST call to the Foundry compute
// service through the proxy client, making no authorization decision of its
// own: the caller's credential travels upstream and compute decides.
//
// F0 ships the server with no tools. The tool groups land in later tickets:
// F1 (read-only workspace, project and runtime discovery), F2 (runtime
// lifecycle mutations, gated by EnableMutations and MutationSlots) and F4
// (runtime logs, capped by LogTailLines and LogMaxBytes).
package foundrytools

import (
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// Deps are the collaborators every Foundry tool shares.
type Deps struct {
	// Proxy calls the Foundry compute service.
	Proxy *proxy.Client
	// MutationSlots limits concurrent mutating calls per principal; nil
	// means unlimited (tests).
	MutationSlots *limits.QuerySlots
	// EnableMutations registers the mutating tool groups (kill switch,
	// MCP_FOUNDRY_ENABLE_MUTATIONS).
	EnableMutations bool
	// LogTailLines caps the lines a log tool returns.
	LogTailLines int
	// LogMaxBytes caps the bytes a log tool returns.
	LogMaxBytes int64
}

// Register adds the Foundry tools to server and returns their names (for
// the metrics' tool label). It registers nothing yet; see the package doc.
func Register(_ *mcp.Server, _ Deps) []string {
	return nil
}
