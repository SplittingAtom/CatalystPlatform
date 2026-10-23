package foundrytools

import (
	"context"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// descListContainers is the frozen description of list_containers.

// Caps on the Container catalog.
const (
	maxListedContainers  = 200
	maxContainerVersions = 50
	maxSupportedTypes    = 8
)

// containerFields and versionFields are the allow-lists of GET /containers
// rows (contract §6: id, slug, name, image, status, app_port, supported_types,
// supports_pause) plus the optional description/versions/deprecation keys the
// catalog may grow. Everything else (image, dockerfile, build logs, registry
// credentials, env, smuggled extras) is never read.
var (
	containerFields = []string{"id", "slug", "name", "description", "status", "app_port", "supported_types",
		"supports_pause", "deprecated", "deprecated_at", "versions"}
	versionFields = []string{"id", "build_id", "version", "version_number", "status", "deprecated", "deprecated_at",
		"is_active", "created_at"}
)

type listContainersArgs struct {
	WorkspaceRef      string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case; the Container catalog itself is not workspace-scoped"`
	IncludeDeprecated bool   `json:"include_deprecated,omitempty" jsonschema:"also list deprecated Containers and versions (default false)"`
}

// ContainerVersion is one allow-listed build of a Container.
type ContainerVersion struct {
	ID         string `json:"id,omitempty"`
	Version    string `json:"version,omitempty"`
	Status     string `json:"status,omitempty"`
	Active     *bool  `json:"active,omitempty"`
	Deprecated bool   `json:"deprecated,omitempty"`
	CreatedAt  string `json:"created_at,omitempty"`
}

// Container is the allow-listed projection of one compute Container.
type Container struct {
	ID             string             `json:"id" jsonschema:"the Container id (what a Runtime is provisioned from)"`
	Slug           string             `json:"slug,omitempty"`
	Name           string             `json:"name"`
	Description    string             `json:"description,omitempty"`
	Status         string             `json:"status,omitempty" jsonschema:"ready, building or failed; only ready Containers can be provisioned"`
	AppPort        *int64             `json:"app_port,omitempty"`
	SupportedTypes []string           `json:"supported_types,omitempty" jsonschema:"the Runtime types it supports: development, application, agent or model"`
	SupportsPause  *bool              `json:"supports_pause,omitempty"`
	Deprecated     bool               `json:"deprecated,omitempty"`
	Versions       []ContainerVersion `json:"versions,omitempty"`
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

// listContainers is GET /containers (no query; contract §6), allow-listed
// and filtered for deprecation.
func listContainers(ctx context.Context, req *mcp.CallToolRequest, d Deps, in listContainersArgs) (ListContainersOutput, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return ListContainersOutput{}, err
	}
	body, err := getJSON(ctx, req, d, "/containers", "/containers")
	if err != nil {
		return ListContainersOutput{}, err
	}
	var rows []json.RawMessage
	if !strings.HasPrefix(strings.TrimSpace(string(body)), "[") || json.Unmarshal(body, &rows) != nil {
		return ListContainersOutput{}, unexpected("/containers")
	}
	out := ListContainersOutput{WorkspaceRef: in.WorkspaceRef, Containers: []Container{}}
	for _, raw := range rows {
		var row map[string]any
		if json.Unmarshal(raw, &row) != nil || row == nil {
			continue
		}
		c, ok := projectContainer(row, in.IncludeDeprecated)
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

// projectContainer builds the projection of one row. ok is false for a row
// without a valid id or (unless includeDeprecated) a deprecated Container.
func projectContainer(row map[string]any, includeDeprecated bool) (Container, bool) {
	m := Allow(row, containerFields)
	id, _ := m["id"].(string)
	if !validUUID(id) {
		return Container{}, false
	}
	c := Container{
		ID: id, Slug: slugField(m, "slug"), Name: text(m, "name", maxNameRunes),
		Description: text(m, "description", maxDescriptionRunes), Status: token(m, "status"),
		AppPort: integer(m, "app_port"), SupportsPause: boolean(m, "supports_pause"),
		SupportedTypes: stringList(m["supported_types"], maxSupportedTypes),
		Deprecated:     isDeprecated(m),
	}
	if c.Deprecated && !includeDeprecated {
		return Container{}, false
	}
	if vs, ok := m["versions"].([]any); ok {
		for _, v := range vs {
			vm, ok := v.(map[string]any)
			if !ok {
				continue
			}
			ver := projectVersion(vm)
			if ver.Deprecated && !includeDeprecated {
				continue
			}
			if len(c.Versions) == maxContainerVersions {
				break
			}
			c.Versions = append(c.Versions, ver)
		}
	}
	return c, true
}

func projectVersion(row map[string]any) ContainerVersion {
	m := Allow(row, versionFields)
	label := token(m, "version")
	if label == "" {
		if n := integer(m, "version_number"); n != nil {
			label = strconv.FormatInt(*n, 10)
		}
	}
	return ContainerVersion{ID: firstText(m, maxLabelRunes, "id", "build_id"), Version: label, Status: token(m, "status"),
		Active: boolean(m, "is_active"), Deprecated: isDeprecated(m), CreatedAt: stamp(m, "created_at")}
}

// isDeprecated reads either a deprecated flag or a deprecated_at stamp.
func isDeprecated(m map[string]any) bool {
	if b := boolean(m, "deprecated"); b != nil && *b {
		return true
	}
	s, _ := m["deprecated_at"].(string)
	return strings.TrimSpace(s) != ""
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
	if out.Count == 0 {
		return fmt.Sprintf("No Containers listed for workspace %s.", out.WorkspaceRef)
	}
	ready := 0
	for _, c := range out.Containers {
		if c.Status == "ready" {
			ready++
		}
	}
	return fmt.Sprintf("%d Containers available to workspace %s, %d ready to provision.", out.Count, out.WorkspaceRef, ready)
}
