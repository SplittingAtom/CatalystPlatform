package foundrytools

import (
	"context"
	"fmt"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// pickerMeta makes open_workspace_picker the Foundry server's only UI-bearing
// tool. It is app-only, as the Lakehouse Picker is (CAT-241): no model in any
// host is offered it; an Apps host launches it from its own UI. The
// deprecated flat _meta["ui/resourceUri"] key is deliberately not emitted.
func pickerMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.WorkspacePickerURI, "visibility": []string{"app"}}}
}

// registerPicker adds open_workspace_picker (WS 79b07e43): the Workspace
// Picker MCP App's launch tool. Its output is list_workspaces' (the tree's
// first level), from the same one upstream call.
func registerPicker(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "open_workspace_picker", description: descOpenWorkspacePicker, annotations: readOnly(), meta: pickerMeta()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ listWorkspacesArgs) (*mcp.CallToolResult, ListWorkspacesOutput, error) {
			out, err := listWorkspaces(ctx, req, d)
			if err != nil {
				return nil, ListWorkspacesOutput{}, err
			}
			return textResult(pickerSummary(out), out), out, nil
		})
}

func pickerSummary(out ListWorkspacesOutput) string {
	if out.Count == 0 {
		return workspacesSummary(out)
	}
	return fmt.Sprintf("%d workspace(s). Click an item in the Workspace Picker to insert its identifier into the chat.", out.Count)
}
