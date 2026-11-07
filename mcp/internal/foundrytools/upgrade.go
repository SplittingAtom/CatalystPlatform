// upgrade_runtime: POST /runtimes/{id}/upgrade to a newer Container version.
package foundrytools

import (
	"context"
	"fmt"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type upgradeRuntimeArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the Runtime id (a UUID from list_runtimes)"`
	VersionID    string `json:"version_id,omitempty" jsonschema:"the Container version to upgrade to (a UUID); default the latest"`
}

// UpgradeOutput is upgrade_runtime's structuredContent. The image reference
// compute returns is deliberately not projected.
type UpgradeOutput struct {
	WorkspaceRef  string `json:"workspace_ref"`
	RuntimeID     string `json:"runtime_id"`
	VersionID     string `json:"version_id,omitempty"`
	VersionNumber *int64 `json:"version_number,omitempty"`
	PVRetained    bool   `json:"pv_retained" jsonschema:"whether the Runtime's volume was kept"`
}

func registerUpgradeRuntime(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "upgrade_runtime", description: descUpgradeRuntime, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in upgradeRuntimeArgs) (*mcp.CallToolResult, UpgradeOutput, error) {
			body := map[string]any{}
			if in.VersionID != "" {
				if !validUUID(in.VersionID) {
					return nil, UpgradeOutput{}, invalidParams("version_id is not a Container version id (a lower-case UUID)")
				}
				body["version_id"] = in.VersionID
			}
			rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
			if err != nil {
				return nil, UpgradeOutput{}, err
			}
			p, err := runtimePath(rt.ID, "upgrade")
			if err != nil {
				return nil, UpgradeOutput{}, err
			}
			const route = "/runtimes/{id}/upgrade"
			obj, err := callRuntime(ctx, req, d, http.MethodPost, p, route, body)
			if err != nil {
				return nil, UpgradeOutput{}, err
			}
			if up, _ := obj["upgraded"].(bool); !up {
				return nil, UpgradeOutput{}, unexpected(route)
			}
			kept := boolean(obj, "pv_retained")
			out := UpgradeOutput{WorkspaceRef: in.WorkspaceRef, RuntimeID: rt.ID, VersionID: uuidField(obj, "version_id"),
				VersionNumber: integer(obj, "version_number"), PVRetained: kept != nil && *kept}
			summary := fmt.Sprintf("Upgraded Runtime %s to its new Container version; its volume was kept.", rt.ID)
			if !out.PVRetained {
				summary = fmt.Sprintf("Upgraded Runtime %s to its new Container version.", rt.ID)
			}
			return textResult(summary, out), out, nil
		})
}
