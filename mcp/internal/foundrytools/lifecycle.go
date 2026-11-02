package foundrytools

import (
	"context"
	"fmt"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type startRuntimeArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the Runtime id (a UUID from list_runtimes)"`
}

type stopRuntimeArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the Runtime id (a UUID from list_runtimes)"`
	ConfirmSelf  bool   `json:"confirm_self,omitempty" jsonschema:"must be true to stop a Runtime you own (it may be the one you are working in)"`
}

// LifecycleOutput is start/stop/hibernate_runtime's structuredContent.
type LifecycleOutput struct {
	WorkspaceRef string  `json:"workspace_ref"`
	Runtime      Runtime `json:"runtime" jsonschema:"the Runtime as compute answered the action"`
	Action       string  `json:"action" jsonschema:"start, stop or hibernate"`
}

func registerLifecycle(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "start_runtime", description: descStartRuntime, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in startRuntimeArgs) (*mcp.CallToolResult, LifecycleOutput, error) {
			return runLifecycle(ctx, req, d, "start", stopRuntimeArgs{WorkspaceRef: in.WorkspaceRef, RuntimeID: in.RuntimeID, ConfirmSelf: true})
		})
	for _, action := range []string{"stop", "hibernate"} {
		desc := descStopRuntime
		if action == "hibernate" {
			desc = descHibernateRuntime
		}
		addTyped(r, toolSpec{name: action + "_runtime", description: desc, annotations: mutation(true)},
			func(ctx context.Context, req *mcp.CallToolRequest, in stopRuntimeArgs) (*mcp.CallToolResult, LifecycleOutput, error) {
				return runLifecycle(ctx, req, d, action, in)
			})
	}
}

// runLifecycle is POST /runtimes/{id}/{action} for a Runtime fetchRuntime
// can see in the workspace (agent Runtimes and other workspaces' ids are not
// found before anything is sent). Unless confirmed, a Runtime the caller
// owns is refused locally: stopping it may end the caller's own session.
func runLifecycle(ctx context.Context, req *mcp.CallToolRequest, d Deps, action string, in stopRuntimeArgs) (*mcp.CallToolResult, LifecycleOutput, error) {
	rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
	if err != nil {
		return nil, LifecycleOutput{}, err
	}
	if !in.ConfirmSelf {
		own := rt.Mine != nil && *rt.Mine
		if rt.Mine == nil {
			if own, err = isOwn(ctx, req, d, in.WorkspaceRef, rt.ID); err != nil {
				return nil, LifecycleOutput{}, err
			}
		}
		if own {
			return nil, LifecycleOutput{}, toolFailure{text: fmt.Sprintf(
				"Runtime %s is your own Runtime (or its owner could not be established), and it may be the one this session runs in. "+
					"Nothing was changed. To %s it anyway, call %s_runtime again with confirm_self=true.", rt.ID, action, action)}
		}
	}
	p, err := runtimePath(rt.ID, action)
	if err != nil {
		return nil, LifecycleOutput{}, err
	}
	route := "/runtimes/{id}/" + action
	after, err := postRuntime(ctx, req, d, p, route, nil)
	if err != nil {
		return nil, LifecycleOutput{}, err
	}
	if after.ID != rt.ID {
		return nil, LifecycleOutput{}, unexpected(route)
	}
	out := LifecycleOutput{WorkspaceRef: in.WorkspaceRef, Runtime: after, Action: action}
	summary := fmt.Sprintf("%s requested for Runtime %s in workspace %s; status now %s.", action, after.ID, in.WorkspaceRef, after.Status)
	return textResult(summary, out), out, nil
}

// isOwn reports whether the caller owns runtimeID, from the mine flag of the
// workspace's Runtime list (the detail route carries none for an owner). A
// Runtime the list does not show, or shows without the flag, counts as
// owned: the conservative answer asks for confirmation instead of stopping.
func isOwn(ctx context.Context, req *mcp.CallToolRequest, d Deps, workspaceRef, runtimeID string) (bool, error) {
	list, err := listRuntimes(ctx, req, d, listRuntimesArgs{WorkspaceRef: workspaceRef})
	if err != nil {
		return false, err
	}
	for _, rt := range list.Runtimes {
		if rt.ID == runtimeID {
			return rt.Mine == nil || *rt.Mine, nil
		}
	}
	return true, nil
}
