// update_runtime: PATCH /runtimes/{id}/settings with only the fields given.
package foundrytools

import (
	"context"
	"fmt"
	"net/http"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type updateRuntimeArgs struct {
	WorkspaceRef  string   `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID     string   `json:"runtime_id" jsonschema:"the Runtime id (a UUID from list_runtimes)"`
	AppCommand    string   `json:"app_command,omitempty" jsonschema:"application only: the command that starts the app"`
	AppPort       *int64   `json:"app_port,omitempty" jsonschema:"application only: the port the app listens on, 1-65535"`
	AppHealthPath string   `json:"app_health_path,omitempty" jsonschema:"application only: the health check path, starting with /"`
	CPUs          *float64 `json:"cpus,omitempty" jsonschema:"CPU cores, more than 0 and at most 64"`
	MemoryMB      *int64   `json:"memory_mb,omitempty" jsonschema:"memory in MiB, 128-262144"`
	SecretNames   []string `json:"secret_names,omitempty" jsonschema:"application only: the whole list of Secret names (never values) it reads as environment variables, at most 10; an empty list removes them"`
}

// updateRuntimeBody is the PATCH body: only the fields the caller gave.
type updateRuntimeBody struct {
	AppCommand    *string  `json:"app_command,omitempty"`
	AppPort       *int64   `json:"app_port,omitempty"`
	AppHealthPath *string  `json:"app_health_path,omitempty"`
	CPUs          *float64 `json:"cpus,omitempty"`
	MemoryMB      *int64   `json:"memory_mb,omitempty"`
	// A pointer, so that an empty list is sent and clears the references.
	SecretNames *[]string `json:"secret_names,omitempty"`
}

// UpdateRuntimeOutput is update_runtime's structuredContent.
type UpdateRuntimeOutput struct {
	WorkspaceRef string   `json:"workspace_ref"`
	Runtime      Runtime  `json:"runtime" jsonschema:"the Runtime as compute answered"`
	Rolled       bool     `json:"rolled" jsonschema:"whether the running pod was re-rolled to apply the change"`
	Changed      []string `json:"changed" jsonschema:"the settings that were sent"`
}

// buildUpdateBody validates the given fields (create_runtime's rules) and
// returns the body plus the names of the fields set.
func buildUpdateBody(in updateRuntimeArgs) (updateRuntimeBody, []string, error) {
	create := createRuntimeArgs{CPUs: in.CPUs, MemoryMB: in.MemoryMB, AppCommand: in.AppCommand, AppPort: in.AppPort, AppHealthPath: in.AppHealthPath}
	if err := checkCreateSizing(create); err != nil {
		return updateRuntimeBody{}, nil, err
	}
	if err := checkCreateApp(create); err != nil {
		return updateRuntimeBody{}, nil, err
	}
	body := updateRuntimeBody{AppPort: in.AppPort, CPUs: in.CPUs, MemoryMB: in.MemoryMB}
	changed := []string{}
	if c := strings.TrimSpace(in.AppCommand); c != "" {
		body.AppCommand = &c
		changed = append(changed, "app_command")
	}
	if in.AppPort != nil {
		changed = append(changed, "app_port")
	}
	if h := strings.TrimSpace(in.AppHealthPath); h != "" {
		body.AppHealthPath = &h
		changed = append(changed, "app_health_path")
	}
	if in.CPUs != nil {
		changed = append(changed, "cpus")
	}
	if in.MemoryMB != nil {
		changed = append(changed, "memory_mb")
	}
	if in.SecretNames != nil {
		if err := checkSecretNames(in.SecretNames); err != nil {
			return updateRuntimeBody{}, nil, err
		}
		body.SecretNames = &in.SecretNames
		changed = append(changed, "secret_names")
	}
	if len(changed) == 0 {
		return updateRuntimeBody{}, nil, invalidParams("give at least one of app_command, app_port, app_health_path, cpus, memory_mb, secret_names")
	}
	return body, changed, nil
}

func registerUpdateRuntime(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "update_runtime", description: descUpdateRuntime, annotations: mutation(false)},
		func(ctx context.Context, req *mcp.CallToolRequest, in updateRuntimeArgs) (*mcp.CallToolResult, UpdateRuntimeOutput, error) {
			body, changed, err := buildUpdateBody(in)
			if err != nil {
				return nil, UpdateRuntimeOutput{}, err
			}
			rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
			if err != nil {
				return nil, UpdateRuntimeOutput{}, err
			}
			p, err := runtimePath(rt.ID, "settings")
			if err != nil {
				return nil, UpdateRuntimeOutput{}, err
			}
			const route = "/runtimes/{id}/settings"
			obj, err := callRuntime(ctx, req, d, http.MethodPatch, p, route, body)
			if err != nil {
				return nil, UpdateRuntimeOutput{}, err
			}
			after, ok := projectRuntime(obj)
			if !ok || after.ID != rt.ID {
				return nil, UpdateRuntimeOutput{}, unexpected(route)
			}
			rolled, _ := obj["rolled"].(bool)
			out := UpdateRuntimeOutput{WorkspaceRef: in.WorkspaceRef, Runtime: after, Rolled: rolled, Changed: changed}
			when := "the values apply on its next start"
			if rolled {
				when = "the running pod was re-rolled to apply them"
			}
			summary := fmt.Sprintf("Updated %s on Runtime %s; %s.", strings.Join(changed, ", "), rt.ID, when)
			return textResult(summary, out), out, nil
		})
}
