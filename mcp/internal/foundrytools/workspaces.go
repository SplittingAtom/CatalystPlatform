package foundrytools

import (
	"context"
	"encoding/json"
	"fmt"
	"sort"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// maxListedWorkspaces caps list_workspaces' output (a super-admin sees
// every organization).
const maxListedWorkspaces = 500

type listWorkspacesArgs struct{}

// Workspace is one Foundry workspace the caller belongs to.
type Workspace struct {
	Ref  string `json:"ref" jsonschema:"the workspace slug to pass as workspace_ref"`
	Name string `json:"name,omitempty" jsonschema:"the workspace's display name"`
}

// ListWorkspacesOutput is list_workspaces' structuredContent.
type ListWorkspacesOutput struct {
	Workspaces []Workspace `json:"workspaces"`
	Count      int         `json:"count"`
	Truncated  bool        `json:"truncated,omitempty" jsonschema:"more workspaces existed than the 500 returned"`
	Identity   string      `json:"identity,omitempty" jsonschema:"how compute sees the caller: super_admin, member or none"`
	Reason     string      `json:"reason,omitempty" jsonschema:"why the list is empty, when compute says"`
}

func registerWorkspaces(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "list_workspaces", description: descListWorkspaces, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ listWorkspacesArgs) (*mcp.CallToolResult, ListWorkspacesOutput, error) {
			out, err := listWorkspaces(ctx, req, d)
			if err != nil {
				return nil, ListWorkspacesOutput{}, err
			}
			return textResult(workspacesSummary(out), out), out, nil
		})
}

// listWorkspaces is GET /foundry/workspaces with the caller's credential.
// Compute decides which workspaces the caller belongs to; rows whose ref is
// not a valid slug are dropped so the result can feed workspace_ref.
func listWorkspaces(ctx context.Context, req *mcp.CallToolRequest, d Deps) (ListWorkspacesOutput, error) {
	const route = "/foundry/workspaces"
	body, err := getJSON(ctx, req, d, route, route)
	if err != nil {
		return ListWorkspacesOutput{}, err
	}
	var env struct {
		Workspaces *[]json.RawMessage `json:"workspaces"`
		Identity   any                `json:"identity"`
		Reason     any                `json:"reason"`
	}
	if json.Unmarshal(body, &env) != nil || env.Workspaces == nil {
		return ListWorkspacesOutput{}, unexpected(route)
	}
	seen := map[string]bool{}
	list := []Workspace{}
	for _, raw := range *env.Workspaces {
		var row map[string]any
		if json.Unmarshal(raw, &row) != nil || row == nil {
			continue
		}
		ref, _ := row["ref"].(string)
		if checkWorkspaceRef(ref) != nil || seen[ref] {
			continue
		}
		seen[ref] = true
		list = append(list, Workspace{Ref: ref, Name: text(row, "name", maxLabelRunes)})
	}
	sort.Slice(list, func(i, j int) bool { return list[i].Ref < list[j].Ref })
	out := ListWorkspacesOutput{Workspaces: list, Identity: anyToken(env.Identity), Reason: anyText(env.Reason, maxStatusMessageRunes)}
	if len(list) > maxListedWorkspaces {
		out.Workspaces, out.Truncated = list[:maxListedWorkspaces], true
	}
	out.Count = len(out.Workspaces)
	return out, nil
}

func anyText(v any, maxRunes int) string {
	s, _ := v.(string)
	return cleanLine(s, maxRunes)
}

func anyToken(v any) string { return anyText(v, maxTokenRunes) }

func workspacesSummary(out ListWorkspacesOutput) string {
	if out.Count == 0 {
		s := "No workspaces."
		if out.Reason != "" {
			s += " " + out.Reason
		}
		return s
	}
	refs := make([]string, 0, out.Count)
	for _, w := range out.Workspaces {
		refs = append(refs, w.Ref)
	}
	s := fmt.Sprintf("%d workspace(s): %s.", out.Count, strings.Join(refs, ", "))
	if out.Truncated {
		s += fmt.Sprintf(" Only the first %d are listed.", maxListedWorkspaces)
	}
	return s
}
