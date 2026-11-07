// create_workspace: POST /foundry/workspaces.
package foundrytools

import (
	"context"
	"fmt"
	"regexp"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const routeFoundryWorkspaces = "/foundry/workspaces"

// newWorkspaceNamePattern is the slug rule for a new workspace (2-40 chars).
var newWorkspaceNamePattern = regexp.MustCompile(`^[a-z][a-z0-9-]{1,39}$`)

type createWorkspaceArgs struct {
	Name string `json:"name" jsonschema:"the new workspace's slug: 2-40 characters, lower case letters, digits and '-', starting with a letter"`
}

type createWorkspaceBody struct {
	Name string `json:"name"`
}

// CreateWorkspaceOutput is create_workspace's structuredContent.
type CreateWorkspaceOutput struct {
	Workspace Workspace `json:"workspace"`
	Owner     string    `json:"owner" jsonschema:"the workspace's owner (you)"`
}

func registerCreateWorkspace(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "create_workspace", description: descCreateWorkspace, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in createWorkspaceArgs) (*mcp.CallToolResult, CreateWorkspaceOutput, error) {
			if !newWorkspaceNamePattern.MatchString(in.Name) {
				return nil, CreateWorkspaceOutput{}, invalidParams("name must be 2-40 characters: lower case letters, digits and '-', starting with a letter")
			}
			obj, err := postJSON(ctx, req, d, routeFoundryWorkspaces, routeFoundryWorkspaces, createWorkspaceBody{Name: in.Name})
			if err != nil {
				return nil, CreateWorkspaceOutput{}, err
			}
			ref, _ := obj["ref"].(string)
			if checkWorkspaceRef(ref) != nil {
				return nil, CreateWorkspaceOutput{}, unexpected(routeFoundryWorkspaces)
			}
			name := text(obj, "name", maxCreateNameRunes)
			if name == "" {
				name = ref
			}
			out := CreateWorkspaceOutput{Workspace: Workspace{Ref: ref, Name: name}, Owner: text(obj, "owner", 200)}
			summary := fmt.Sprintf("Created workspace %s; you are its owner. Create a Project in it with create_project.", ref)
			return textResult(summary, out), out, nil
		})
}
