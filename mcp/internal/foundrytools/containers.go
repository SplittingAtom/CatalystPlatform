package foundrytools

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// The tool description, descListContainers, lives in descriptions.go and is
// frozen in testdata/foundry-tools-list.json.

// Caps on the Container catalog.
const (
	maxListedContainers = 200
	maxSupportedTypes   = 8
)

// containerFields is the allow-list of GET /containers rows (contract §6:
// id, slug, name, image, status, app_port, supported_types, supports_pause)
// plus the optional description. Everything else (image, dockerfile, build
// logs, registry credentials, env, smuggled extras) is never read.
var containerFields = []string{"id", "slug", "name", "description", "status", "app_port", "supported_types", "supports_pause"}

type listContainersArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case; the Container catalog itself is not workspace-scoped"`
}

// Container is the allow-listed projection of one compute Container.
type Container struct {
	ID             string   `json:"id" jsonschema:"the Container id (what a Runtime is provisioned from)"`
	Slug           string   `json:"slug,omitempty"`
	Name           string   `json:"name"`
	Description    string   `json:"description,omitempty"`
	Status         string   `json:"status,omitempty" jsonschema:"ready, building or failed; only ready Containers can be provisioned"`
	AppPort        *int64   `json:"app_port,omitempty"`
	SupportedTypes []string `json:"supported_types,omitempty" jsonschema:"the Runtime types it supports: development, application, agent or model"`
	SupportsPause  *bool    `json:"supports_pause,omitempty"`
}

// ListContainersOutput is list_containers' structuredContent.
type ListContainersOutput struct {
	WorkspaceRef string      `json:"workspace_ref"`
	Containers   []Container `json:"containers"`
	Count        int         `json:"count"`
	Truncated    bool        `json:"truncated,omitempty" jsonschema:"more Containers matched than the 200 returned"`
}

func registerContainers(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "list_containers", description: descListContainers, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in listContainersArgs) (*mcp.CallToolResult, ListContainersOutput, error) {
			out, err := listContainers(ctx, req, d, in)
			if err != nil {
				return nil, ListContainersOutput{}, err
			}
			return textResult(containersSummary(out), out), out, nil
		})
}

type openContainersArgs struct {
	WorkspaceRef string `json:"workspace_ref,omitempty" jsonschema:"optional: the Foundry workspace slug, validated and echoed; compute's Container catalog is the same for every workspace"`
}

// containersMeta points open_containers at the Containers template (CAT-248),
// visible to models and Apps hosts alike; the app refreshes by calling the
// tool again with the same workspace_ref.
func containersMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.ContainersURI, "visibility": []string{"model", "app"}}}
}

// registerOpenContainers adds open_containers (CAT-248): the Containers MCP
// App's launch tool. Its output is list_containers' from the same one
// upstream call; workspace_ref is optional here because the catalog is not
// workspace-scoped.
func registerOpenContainers(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "open_containers", description: descOpenContainers, annotations: readOnly(), meta: containersMeta()},
		func(ctx context.Context, req *mcp.CallToolRequest, in openContainersArgs) (*mcp.CallToolResult, ListContainersOutput, error) {
			if in.WorkspaceRef != "" {
				if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
					return nil, ListContainersOutput{}, err
				}
			}
			out, err := fetchContainers(ctx, req, d, in.WorkspaceRef)
			if err != nil {
				return nil, ListContainersOutput{}, err
			}
			return textResult(containersSummary(out)+" Select one in Foundry Containers for its details.", out), out, nil
		})
}

// listContainers is GET /containers (no query; contract §6), allow-listed.
func listContainers(ctx context.Context, req *mcp.CallToolRequest, d Deps, in listContainersArgs) (ListContainersOutput, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return ListContainersOutput{}, err
	}
	return fetchContainers(ctx, req, d, in.WorkspaceRef)
}

// fetchContainers reads and projects the catalog; workspaceRef is only echoed.
func fetchContainers(ctx context.Context, req *mcp.CallToolRequest, d Deps, workspaceRef string) (ListContainersOutput, error) {
	body, err := getJSON(ctx, req, d, "/containers", "/containers")
	if err != nil {
		return ListContainersOutput{}, err
	}
	var rows []json.RawMessage
	if !strings.HasPrefix(strings.TrimSpace(string(body)), "[") || json.Unmarshal(body, &rows) != nil {
		return ListContainersOutput{}, unexpected("/containers")
	}
	out := ListContainersOutput{WorkspaceRef: workspaceRef, Containers: []Container{}}
	for _, raw := range rows {
		var row map[string]any
		if json.Unmarshal(raw, &row) != nil || row == nil {
			continue
		}
		c, ok := projectContainer(row)
		if !ok {
			continue
		}
		if len(out.Containers) == maxListedContainers {
			out.Truncated = true
			break
		}
		out.Containers = append(out.Containers, c)
	}
	out.Count = len(out.Containers)
	return out, nil
}

// projectContainer builds the projection of one row; ok is false without a
// valid id.
func projectContainer(row map[string]any) (Container, bool) {
	m := Allow(row, containerFields)
	id, _ := m["id"].(string)
	if !validUUID(id) {
		return Container{}, false
	}
	return Container{
		ID: id, Slug: slugField(m, "slug"), Name: text(m, "name", maxNameRunes),
		Description: text(m, "description", maxDescriptionRunes), Status: token(m, "status"),
		AppPort: integer(m, "app_port"), SupportsPause: boolean(m, "supports_pause"),
		SupportedTypes: stringList(m["supported_types"], maxSupportedTypes),
	}, true
}

// stringList is the cleaned string elements of v, at most limit of them.
func stringList(v any, limit int) []string {
	items, _ := v.([]any)
	var out []string
	for _, it := range items {
		s, ok := it.(string)
		if !ok {
			continue
		}
		if s = cleanLine(s, maxTokenRunes); s != "" && len(out) < limit {
			out = append(out, s)
		}
	}
	return out
}

// containersSummary holds counts only (Container names are other people's text).
func containersSummary(out ListContainersOutput) string {
	scope := ""
	if out.WorkspaceRef != "" {
		scope = " to workspace " + out.WorkspaceRef
	}
	if out.Count == 0 {
		if scope == "" {
			return "No Containers listed."
		}
		return fmt.Sprintf("No Containers listed for workspace %s.", out.WorkspaceRef)
	}
	ready := 0
	for _, c := range out.Containers {
		if c.Status == "ready" {
			ready++
		}
	}
	return fmt.Sprintf("%d Containers available%s, %d ready to provision.", out.Count, scope, ready)
}
