// delete_runtime: DELETE /runtimes/{id}, refused locally without confirm.
package foundrytools

import (
	"context"
	"fmt"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type deleteRuntimeArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the Runtime id (a UUID from list_runtimes)"`
	Confirm      bool   `json:"confirm,omitempty" jsonschema:"must be true: deleting destroys the Runtime's volume and any app URL"`
}

// DeleteOutput is delete_runtime's structuredContent.
type DeleteOutput struct {
	WorkspaceRef string `json:"workspace_ref"`
	RuntimeID    string `json:"runtime_id"`
	Name         string `json:"name"`
	Deleted      bool   `json:"deleted"`
}

func registerDeleteRuntime(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "delete_runtime", description: descDeleteRuntime, annotations: mutation(true)},
		func(ctx context.Context, req *mcp.CallToolRequest, in deleteRuntimeArgs) (*mcp.CallToolResult, DeleteOutput, error) {
			rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
			if err != nil {
				return nil, DeleteOutput{}, err
			}
			if !in.Confirm {
				return nil, DeleteOutput{}, toolFailure{text: fmt.Sprintf(
					"Deleting Runtime %s (%s) permanently destroys its volume and any app URL. "+
						"Nothing was sent. To delete it, call delete_runtime again with confirm=true.", rt.ID, rt.Name)}
			}
			p, err := runtimePath(rt.ID)
			if err != nil {
				return nil, DeleteOutput{}, err
			}
			if _, err := callRuntime(ctx, req, d, http.MethodDelete, p, "/runtimes/{id}", nil); err != nil {
				return nil, DeleteOutput{}, err
			}
			out := DeleteOutput{WorkspaceRef: in.WorkspaceRef, RuntimeID: rt.ID, Name: rt.Name, Deleted: true}
			return textResult(fmt.Sprintf("Deleted Runtime %s (%s); its volume is gone.", rt.ID, rt.Name), out), out, nil
		})
}
