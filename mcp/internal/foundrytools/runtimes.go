package foundrytools

import (
	"context"
	"encoding/json"
	"fmt"
	"sort"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// Runtime enums of models/compute.py. Upstream may add values; they pass
// through in output, but filters accept only these. "terminated" never
// appears (the list excludes it). "agent" is deliberately absent: Foundry
// Agents are out of this server's scope (owner decision 2026-10-23) and
// agent Runtimes are hidden from every tool.
var (
	runtimeTypes    = []string{"development", "application", "model"}
	runtimeStatuses = []string{"pending", "provisioning", "ready", "stopped", "starting", "stopping", "paused", "terminating", "error"}
)

type listRuntimesArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	ProjectRef   string `json:"project_ref,omitempty" jsonschema:"only Runtimes of this project: the repository name within the workspace (not workspace/repo)"`
	Type         string `json:"type,omitempty" jsonschema:"only Runtimes of this type"`
	Status       string `json:"status,omitempty" jsonschema:"only Runtimes in this status"`
}

type getRuntimeArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the Runtime id (a UUID from list_runtimes)"`
}

// ListRuntimesOutput is list_runtimes' structuredContent.
type ListRuntimesOutput struct {
	WorkspaceRef string    `json:"workspace_ref"`
	Runtimes     []Runtime `json:"runtimes"`
	Count        int       `json:"count"`
	Truncated    bool      `json:"truncated,omitempty" jsonschema:"more Runtimes matched than the 500 returned"`
}

// GetRuntimeOutput is get_runtime's structuredContent.
type GetRuntimeOutput struct {
	WorkspaceRef string         `json:"workspace_ref"`
	Runtime      Runtime        `json:"runtime"`
	Health       *RuntimeHealth `json:"health,omitempty"`
	HealthError  string         `json:"health_error,omitempty" jsonschema:"why health is missing (for example only the owner may read it)"`
}

func registerRuntimes(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "list_runtimes", description: descListRuntimes, annotations: readOnly(),
		enums: map[string][]string{"type": runtimeTypes, "status": runtimeStatuses}},
		func(ctx context.Context, req *mcp.CallToolRequest, in listRuntimesArgs) (*mcp.CallToolResult, ListRuntimesOutput, error) {
			out, err := listRuntimes(ctx, req, d, in)
			if err != nil {
				return nil, ListRuntimesOutput{}, err
			}
			return textResult(listSummary(out), out), out, nil
		})
	addTyped(r, toolSpec{name: "get_runtime", description: descGetRuntime, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in getRuntimeArgs) (*mcp.CallToolResult, GetRuntimeOutput, error) {
			rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
			if err != nil {
				return nil, GetRuntimeOutput{}, err
			}
			health, healthErr, err := fetchHealth(ctx, req, d, rt.ID)
			if err != nil {
				return nil, GetRuntimeOutput{}, err
			}
			out := GetRuntimeOutput{WorkspaceRef: in.WorkspaceRef, Runtime: rt, Health: health, HealthError: healthErr}
			return textResult(getSummary(out), out), out, nil
		})
}

// Upstream routes of the membership-scoped Runtime reads (F3).
const (
	routeWorkspaceRuntimes = "/foundry/workspaces/{ref}/runtimes"
	routeWorkspaceRuntime  = "/foundry/workspaces/{ref}/runtimes/{id}"
)

// listRuntimes is GET /foundry/workspaces/{ref}/runtimes (compute scopes it
// to the caller's membership; never ?all=true) narrowed by the filters.
func listRuntimes(ctx context.Context, req *mcp.CallToolRequest, d Deps, in listRuntimesArgs) (ListRuntimesOutput, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return ListRuntimesOutput{}, err
	}
	if in.ProjectRef != "" {
		if err := checkRepoRef(in.ProjectRef); err != nil {
			return ListRuntimesOutput{}, err
		}
	}
	listPath, err := workspaceRuntimesPath(in.WorkspaceRef)
	if err != nil {
		return ListRuntimesOutput{}, err
	}
	body, err := getJSON(ctx, req, d, listPath, routeWorkspaceRuntimes)
	if err != nil {
		return ListRuntimesOutput{}, err
	}
	var rows []json.RawMessage
	if trimmed := strings.TrimSpace(string(body)); !strings.HasPrefix(trimmed, "[") || json.Unmarshal(body, &rows) != nil {
		return ListRuntimesOutput{}, unexpected(routeWorkspaceRuntimes)
	}
	out := ListRuntimesOutput{WorkspaceRef: in.WorkspaceRef, Runtimes: []Runtime{}}
	for _, raw := range rows {
		var row map[string]any
		if json.Unmarshal(raw, &row) != nil || row == nil {
			continue
		}
		rt, ok := projectRuntime(row)
		if !ok || hiddenRuntime(rt) || !matches(rt, in) {
			continue
		}
		if len(out.Runtimes) == maxListedRuntimes {
			out.Truncated = true
			break
		}
		// Where a Secret goes is detail: get_runtime has it.
		rt.SecretNamespace, rt.SecretNames = "", nil
		out.Runtimes = append(out.Runtimes, withAppURL(rt, d.AppsBaseDomain))
	}
	out.Count = len(out.Runtimes)
	return out, nil
}

func matches(rt Runtime, in listRuntimesArgs) bool {
	return rt.WorkspaceRef == in.WorkspaceRef &&
		(in.ProjectRef == "" || (rt.ProjectRef != "" && repoOf(rt.ProjectRef) == in.ProjectRef)) &&
		(in.Type == "" || rt.Type == in.Type) &&
		(in.Status == "" || rt.Status == in.Status)
}

// fetchRuntime validates the arguments, reads
// GET /foundry/workspaces/{ref}/runtimes/{id} with the caller's credential and returns its projection, or the upstream's own
// not-found failure when the Runtime is not attributed to workspaceRef.
// Every per-Runtime tool goes through it first (get_runtime_metrics uses it
// to gate the unauthenticated /metrics route, contract §15.5).
func fetchRuntime(ctx context.Context, req *mcp.CallToolRequest, d Deps, workspaceRef, runtimeID string) (Runtime, error) {
	if err := checkWorkspaceRef(workspaceRef); err != nil {
		return Runtime{}, err
	}
	if err := checkRuntimeID(runtimeID); err != nil {
		return Runtime{}, err
	}
	p, err := workspaceRuntimesPath(workspaceRef, runtimeID)
	if err != nil {
		return Runtime{}, err
	}
	body, err := getJSON(ctx, req, d, p, routeWorkspaceRuntime)
	if err != nil {
		return Runtime{}, err
	}
	row, err := decodeObject(body, routeWorkspaceRuntime)
	if err != nil {
		return Runtime{}, err
	}
	rt, ok := projectRuntime(row)
	if !ok || hiddenRuntime(rt) || rt.ID != runtimeID || rt.WorkspaceRef != workspaceRef {
		return Runtime{}, runtimeNotFound()
	}
	return withAppURL(rt, d.AppsBaseDomain), nil
}

// agentRuntimeType is the Runtime type of Foundry Agents (headless and
// conversational agent pods).
const agentRuntimeType = "agent"

// hiddenRuntime reports whether a Runtime is outside this server's scope.
// Agent Runtimes are: they are never listed and every per-Runtime tool
// reports them as not found, exactly like a Runtime in another workspace.
func hiddenRuntime(rt Runtime) bool {
	return rt.Type == agentRuntimeType
}

// fetchHealth reads GET /runtimes/{id}/health. Its failures do not fail the
// tool (group-granted readers get 403 here, contract §2.2): they come back
// as healthErr. Only a cancelled call returns an error.
func fetchHealth(ctx context.Context, req *mcp.CallToolRequest, d Deps, runtimeID string) (*RuntimeHealth, string, error) {
	p, err := runtimePath(runtimeID, "health")
	if err != nil {
		return nil, "", err
	}
	resp, err := d.Proxy.CallRaw(ctx, req, proxyGet(p, "/runtimes/{id}/health"))
	if err != nil {
		if ctx.Err() != nil {
			return nil, "", err
		}
		return nil, "health unavailable: " + cleanLine(err.Error(), maxStatusMessageRunes), nil
	}
	if resp.Status >= 400 {
		msg := fmt.Sprintf("health unavailable: upstream status %d", resp.Status)
		if detail := upstreamDetail(resp.Body); detail != "" {
			msg += ": " + detail
		}
		return nil, msg, nil
	}
	obj, err := decodeObject(resp.Body, "/runtimes/{id}/health")
	if err != nil {
		return nil, "health unavailable: unexpected response from the compute service", nil
	}
	h := projectHealth(obj)
	return &h, "", nil
}

// textResult is a short summary for the model plus the output as JSON, for
// clients that read content blocks only.
func textResult(summary string, out any) *mcp.CallToolResult {
	raw, err := json.MarshalIndent(out, "", "  ")
	if err != nil {
		raw = []byte("{}")
	}
	return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: summary}, &mcp.TextContent{Text: string(raw)}}}
}

// listSummary counts Runtimes by status; names stay out of it (they are
// other users' text).
func listSummary(out ListRuntimesOutput) string {
	if out.Count == 0 {
		return fmt.Sprintf("No matching Runtimes in workspace %s.", out.WorkspaceRef)
	}
	byStatus := map[string]int{}
	for _, r := range out.Runtimes {
		byStatus[r.Status]++
	}
	parts := make([]string, 0, len(byStatus))
	for s, n := range byStatus {
		parts = append(parts, fmt.Sprintf("%d %s", n, s))
	}
	sort.Strings(parts)
	s := fmt.Sprintf("%d Runtime(s) in workspace %s (%s).", out.Count, out.WorkspaceRef, strings.Join(parts, ", "))
	if out.Truncated {
		s += fmt.Sprintf(" Only the first %d are listed; narrow with project_ref, type or status.", maxListedRuntimes)
	}
	return s
}

func getSummary(out GetRuntimeOutput) string {
	health := "unavailable"
	if out.Health != nil {
		health = out.Health.Health
	}
	return fmt.Sprintf("Runtime %s in workspace %s: type %s, status %s, health %s.",
		out.Runtime.ID, out.WorkspaceRef, out.Runtime.Type, out.Runtime.Status, health)
}
