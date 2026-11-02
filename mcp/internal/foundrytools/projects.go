package foundrytools

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"sort"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// maxListedProjects caps list_projects' output.
const maxListedProjects = 500

// routeWorkspaceProjects is the membership-enforced Project listing (WS
// 79b07e43): compute answers the workspace's Forgejo repositories as the
// caller may see them.
const routeWorkspaceProjects = "/foundry/workspaces/{ref}/projects"

type listProjectsArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
}

// Project is one Foundry Project: a repository of the workspace.
type Project struct {
	Ref         string `json:"ref" jsonschema:"the repository name; pass it as project_ref to list_runtimes"`
	ProjectRef  string `json:"project_ref" jsonschema:"<workspace_ref>/<repo>, as Runtimes carry it"`
	Name        string `json:"name"`
	Description string `json:"description,omitempty"`
	Private     *bool  `json:"private,omitempty"`
	UpdatedAt   string `json:"updated_at,omitempty"`
}

// ListProjectsOutput is list_projects' structuredContent.
type ListProjectsOutput struct {
	WorkspaceRef string    `json:"workspace_ref"`
	Projects     []Project `json:"projects"`
	Count        int       `json:"count"`
	Truncated    bool      `json:"truncated,omitempty" jsonschema:"more Projects existed than the 500 returned"`
}

func registerProjects(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "list_projects", description: descListProjects, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in listProjectsArgs) (*mcp.CallToolResult, ListProjectsOutput, error) {
			out, err := listProjects(ctx, req, d, in)
			if err != nil {
				return nil, ListProjectsOutput{}, err
			}
			return textResult(projectsSummary(out), out), out, nil
		})
}

// workspaceProjectsPath is /foundry/workspaces/{ref}/projects for an already
// validated workspace ref.
func workspaceProjectsPath(workspaceRef string) (string, error) {
	p, err := proxy.Path("foundry", "workspaces", workspaceRef, "projects")
	if errors.Is(err, proxy.ErrBadSegment) {
		return "", invalidParams("workspace_ref contains characters that are not allowed in an identifier")
	}
	return p, err
}

// listProjects is GET /foundry/workspaces/{ref}/projects with the caller's
// credential. Compute decides membership and repository visibility; rows
// whose ref is not a valid repository name are dropped so the result can
// feed project_ref.
func listProjects(ctx context.Context, req *mcp.CallToolRequest, d Deps, in listProjectsArgs) (ListProjectsOutput, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return ListProjectsOutput{}, err
	}
	p, err := workspaceProjectsPath(in.WorkspaceRef)
	if err != nil {
		return ListProjectsOutput{}, err
	}
	body, err := getJSON(ctx, req, d, p, routeWorkspaceProjects)
	if err != nil {
		return ListProjectsOutput{}, err
	}
	var env struct {
		Projects *[]json.RawMessage `json:"projects"`
	}
	if json.Unmarshal(body, &env) != nil || env.Projects == nil {
		return ListProjectsOutput{}, unexpected(routeWorkspaceProjects)
	}
	seen := map[string]bool{}
	list := []Project{}
	for _, raw := range *env.Projects {
		var row map[string]any
		if json.Unmarshal(raw, &row) != nil || row == nil {
			continue
		}
		ref, _ := row["ref"].(string)
		if checkRepoRef(ref) != nil || seen[ref] {
			continue
		}
		seen[ref] = true
		list = append(list, Project{
			Ref: ref, ProjectRef: in.WorkspaceRef + "/" + ref, Name: ref,
			Description: text(row, "description", maxDescriptionRunes),
			Private:     boolean(row, "private"), UpdatedAt: stamp(row, "updated_at"),
		})
	}
	sort.Slice(list, func(i, j int) bool { return list[i].Ref < list[j].Ref })
	out := ListProjectsOutput{WorkspaceRef: in.WorkspaceRef, Projects: list}
	if len(list) > maxListedProjects {
		out.Projects, out.Truncated = list[:maxListedProjects], true
	}
	out.Count = len(out.Projects)
	return out, nil
}

// projectsSummary counts only: repository names are the workspace's text and
// appear in the structured output, not in the model summary.
func projectsSummary(out ListProjectsOutput) string {
	if out.Count == 0 {
		return fmt.Sprintf("No Projects in workspace %s.", out.WorkspaceRef)
	}
	s := fmt.Sprintf("%d Project(s) in workspace %s. Pass a Project's ref as project_ref to list_runtimes.", out.Count, out.WorkspaceRef)
	if out.Truncated {
		s += fmt.Sprintf(" Only the first %d are listed.", maxListedProjects)
	}
	return s
}
