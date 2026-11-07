// create_project: POST /foundry/workspaces/{ref}/projects.
package foundrytools

import (
	"context"
	"fmt"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const maxProjectDescriptionRunes = 500

type createProjectArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	Name         string `json:"name" jsonschema:"the Project's repository name: letters, digits, '.', '_' and '-', at most 100"`
	Private      *bool  `json:"private,omitempty" jsonschema:"whether the repository is private (default true)"`
	Description  string `json:"description,omitempty" jsonschema:"what the Project is, at most 500 characters"`
}

type createProjectBody struct {
	Name        string `json:"name"`
	Private     *bool  `json:"private,omitempty"`
	Description string `json:"description,omitempty"`
}

// CreateProjectOutput is create_project's structuredContent.
type CreateProjectOutput struct {
	WorkspaceRef string  `json:"workspace_ref"`
	Project      Project `json:"project"`
	CloneURL     string  `json:"clone_url,omitempty" jsonschema:"the repository's clone URL"`
}

func registerCreateProject(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "create_project", description: descCreateProject, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in createProjectArgs) (*mcp.CallToolResult, CreateProjectOutput, error) {
			if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
				return nil, CreateProjectOutput{}, err
			}
			if !repoRefPattern.MatchString(in.Name) || in.Name == "." || in.Name == ".." {
				return nil, CreateProjectOutput{}, invalidParams("name is not a valid project (repository) name: letters, digits, '.', '_' and '-', at most 100 characters")
			}
			if utf8.RuneCountInString(in.Description) > maxProjectDescriptionRunes {
				return nil, CreateProjectOutput{}, invalidParams("description must be at most 500 characters")
			}
			p, err := workspaceProjectsPath(in.WorkspaceRef)
			if err != nil {
				return nil, CreateProjectOutput{}, err
			}
			body := createProjectBody{Name: in.Name, Private: in.Private, Description: in.Description}
			obj, err := postJSON(ctx, req, d, p, routeWorkspaceProjects, body)
			if err != nil {
				return nil, CreateProjectOutput{}, err
			}
			ref, _ := obj["ref"].(string)
			if checkRepoRef(ref) != nil {
				return nil, CreateProjectOutput{}, unexpected(routeWorkspaceProjects)
			}
			out := CreateProjectOutput{WorkspaceRef: in.WorkspaceRef, CloneURL: text(obj, "clone_url", 1024),
				Project: Project{Ref: ref, ProjectRef: in.WorkspaceRef + "/" + ref, Name: ref,
					Description: text(obj, "description", maxDescriptionRunes), Private: boolean(obj, "private")}}
			summary := fmt.Sprintf("Created Project %s/%s. Add code with write_project_files, then create_runtime with project_ref=%s.",
				in.WorkspaceRef, ref, ref)
			return textResult(summary, out), out, nil
		})
}
