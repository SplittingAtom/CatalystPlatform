package foundrytools

import (
	"context"
	"fmt"
	"strconv"
	"sync"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// The Foundry Runtimes MCP App (CAT-249): a workspace's deployed Runtimes
// with live CPU and memory use and start/stop controls. open_runtimes is the
// launch tool; get_runtimes_metrics is the one call the app polls for every
// row's live figures; start_runtime / stop_runtime are unchanged.

// Caps on get_runtimes_metrics.
const (
	maxMetricsRuntimes   = 24 // compute's own batch stream cap (MAX_STREAM_RUNTIMES)
	metricsFetchParallel = 6
)

type openRuntimesArgs struct {
	WorkspaceRef string `json:"workspace_ref,omitempty" jsonschema:"optional: the Foundry workspace slug whose Runtimes to show; defaults to the first of your workspaces"`
}

// OpenRuntimesOutput is open_runtimes' structuredContent: the caller's
// workspaces (for the app's selector) and one workspace's Runtimes.
type OpenRuntimesOutput struct {
	Workspaces   []Workspace `json:"workspaces" jsonschema:"the workspaces the caller belongs to"`
	WorkspaceRef string      `json:"workspace_ref" jsonschema:"the workspace whose Runtimes follow; empty when the caller has none"`
	Runtimes     []Runtime   `json:"runtimes"`
	Count        int         `json:"count"`
	Truncated    bool        `json:"truncated,omitempty" jsonschema:"more Runtimes matched than the 500 returned"`
	Identity     string      `json:"identity,omitempty" jsonschema:"how compute sees the caller: super_admin, member or none"`
	Reason       string      `json:"reason,omitempty" jsonschema:"why the workspace list is empty, when compute says"`
}

type getRuntimesMetricsArgs struct {
	WorkspaceRef string   `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeIDs   []string `json:"runtime_ids" jsonschema:"the Runtime ids to sample (UUIDs from list_runtimes or open_runtimes), at most 24"`
}

// RuntimeReading is one Runtime's live sample: its current status and the
// metrics-server reading, with the requested limits for context.
type RuntimeReading struct {
	RuntimeID     string   `json:"runtime_id"`
	Status        string   `json:"status"`
	CPUMillicores *float64 `json:"cpu_millicores,omitempty" jsonschema:"CPU in use, millicores (0 can mean no sample)"`
	MemoryMiB     *float64 `json:"memory_mib,omitempty" jsonschema:"memory in use, MiB (0 can mean no sample)"`
	CPUs          *float64 `json:"cpus,omitempty" jsonschema:"requested CPU limit"`
	MemoryMB      *int64   `json:"memory_mb,omitempty" jsonschema:"requested memory limit, MB"`
	SampledAt     string   `json:"sampled_at,omitempty"`
	Error         string   `json:"error,omitempty" jsonschema:"why the sample is missing: the Runtime is not visible in the workspace, or compute's metrics route failed"`
}

// GetRuntimesMetricsOutput is get_runtimes_metrics' structuredContent.
type GetRuntimesMetricsOutput struct {
	WorkspaceRef string           `json:"workspace_ref"`
	Readings     []RuntimeReading `json:"readings" jsonschema:"one per requested id, in request order"`
	Sampled      int              `json:"sampled" jsonschema:"readings that carry a metrics sample"`
}

// runtimesMeta points open_runtimes at the Runtimes template, visible to
// models and Apps hosts alike; the app refreshes by calling it again.
func runtimesMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.RuntimesURI, "visibility": []string{"model", "app"}}}
}

func registerRuntimesApp(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "open_runtimes", description: descOpenRuntimes, annotations: readOnly(), meta: runtimesMeta()},
		func(ctx context.Context, req *mcp.CallToolRequest, in openRuntimesArgs) (*mcp.CallToolResult, OpenRuntimesOutput, error) {
			out, err := openRuntimes(ctx, req, d, in)
			if err != nil {
				return nil, OpenRuntimesOutput{}, err
			}
			return textResult(openRuntimesSummary(out), out), out, nil
		})
	addTyped(r, toolSpec{name: "get_runtimes_metrics", description: descGetRuntimesMetrics, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in getRuntimesMetricsArgs) (*mcp.CallToolResult, GetRuntimesMetricsOutput, error) {
			out, err := runtimesMetrics(ctx, req, d, in)
			if err != nil {
				return nil, GetRuntimesMetricsOutput{}, err
			}
			return textResult(readingsSummary(out), out), out, nil
		})
}

// openRuntimes lists the caller's workspaces, then the Runtimes of the
// requested workspace, or of the first one when none was given.
func openRuntimes(ctx context.Context, req *mcp.CallToolRequest, d Deps, in openRuntimesArgs) (OpenRuntimesOutput, error) {
	if in.WorkspaceRef != "" {
		if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
			return OpenRuntimesOutput{}, err
		}
	}
	ws, err := listWorkspaces(ctx, req, d)
	if err != nil {
		return OpenRuntimesOutput{}, err
	}
	out := OpenRuntimesOutput{Workspaces: ws.Workspaces, WorkspaceRef: in.WorkspaceRef, Runtimes: []Runtime{},
		Identity: ws.Identity, Reason: ws.Reason}
	if out.Workspaces == nil {
		out.Workspaces = []Workspace{}
	}
	if out.WorkspaceRef == "" && len(ws.Workspaces) > 0 {
		out.WorkspaceRef = ws.Workspaces[0].Ref
	}
	if out.WorkspaceRef == "" {
		return out, nil
	}
	list, err := listRuntimes(ctx, req, d, listRuntimesArgs{WorkspaceRef: out.WorkspaceRef})
	if err != nil {
		return OpenRuntimesOutput{}, err
	}
	out.Runtimes, out.Count, out.Truncated = list.Runtimes, list.Count, list.Truncated
	return out, nil
}

func openRuntimesSummary(out OpenRuntimesOutput) string {
	if out.WorkspaceRef == "" {
		return workspacesSummary(ListWorkspacesOutput{Workspaces: out.Workspaces, Count: len(out.Workspaces), Identity: out.Identity, Reason: out.Reason})
	}
	list := listSummary(ListRuntimesOutput{WorkspaceRef: out.WorkspaceRef, Runtimes: out.Runtimes, Count: out.Count, Truncated: out.Truncated})
	return fmt.Sprintf("%s %d workspace(s) available. Start or stop a Runtime in Foundry Runtimes.", list, len(out.Workspaces))
}

// runtimesMetrics samples the requested Runtimes. The workspace list is the
// visibility gate (GET /runtimes/{id}/metrics answers for any id, contract
// §4.1): an id the caller cannot see in the workspace, an agent Runtime
// included, is reported as not found and never requested. Samples are read
// in parallel, a bounded number at a time; one failing sample degrades to
// its reading's error, only a cancelled call fails the tool.
func runtimesMetrics(ctx context.Context, req *mcp.CallToolRequest, d Deps, in getRuntimesMetricsArgs) (GetRuntimesMetricsOutput, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return GetRuntimesMetricsOutput{}, err
	}
	ids, err := checkRuntimeIDs(in.RuntimeIDs)
	if err != nil {
		return GetRuntimesMetricsOutput{}, err
	}
	list, err := listRuntimes(ctx, req, d, listRuntimesArgs{WorkspaceRef: in.WorkspaceRef})
	if err != nil {
		return GetRuntimesMetricsOutput{}, err
	}
	visible := make(map[string]Runtime, len(list.Runtimes))
	for _, rt := range list.Runtimes {
		visible[rt.ID] = rt
	}
	readings := make([]RuntimeReading, len(ids))
	errs := make([]error, len(ids))
	var wg sync.WaitGroup
	slots := make(chan struct{}, metricsFetchParallel)
	for i, id := range ids {
		rt, ok := visible[id]
		if !ok {
			readings[i] = RuntimeReading{RuntimeID: id, Error: "not found in workspace " + in.WorkspaceRef}
			continue
		}
		wg.Add(1)
		go func(i int, rt Runtime) {
			defer wg.Done()
			slots <- struct{}{}
			defer func() { <-slots }()
			readings[i], errs[i] = sampleRuntime(ctx, req, d, rt)
		}(i, rt)
	}
	wg.Wait()
	for _, err := range errs {
		if err != nil {
			return GetRuntimesMetricsOutput{}, err
		}
	}
	out := GetRuntimesMetricsOutput{WorkspaceRef: in.WorkspaceRef, Readings: readings}
	for _, r := range readings {
		if r.Error == "" {
			out.Sampled++
		}
	}
	return out, nil
}

// sampleRuntime reads one Runtime's metrics section into a reading; the
// list row supplies the limits when the sample does not carry them.
func sampleRuntime(ctx context.Context, req *mcp.CallToolRequest, d Deps, rt Runtime) (RuntimeReading, error) {
	reading := RuntimeReading{RuntimeID: rt.ID, Status: rt.Status, CPUs: rt.CPUs, MemoryMB: rt.MemoryMB}
	body, msg, err := fetchSection(ctx, req, d, rt.ID, "metrics")
	if err != nil {
		return reading, err
	}
	if msg != "" {
		reading.Error = msg
		return reading, nil
	}
	m := projectMetrics(body)
	reading.CPUMillicores, reading.MemoryMiB, reading.SampledAt = m.CPUMillicores, m.MemoryMiB, m.SampledAt
	if m.CPUs != nil {
		reading.CPUs = m.CPUs
	}
	if m.MemoryMB != nil {
		reading.MemoryMB = m.MemoryMB
	}
	return reading, nil
}

// checkRuntimeIDs validates and de-duplicates the ids, preserving order.
func checkRuntimeIDs(raw []string) ([]string, error) {
	if len(raw) == 0 {
		return nil, invalidParams("runtime_ids must name at least one Runtime")
	}
	if len(raw) > maxMetricsRuntimes {
		return nil, invalidParams(fmt.Sprintf("runtime_ids must name at most %d Runtimes", maxMetricsRuntimes))
	}
	seen := make(map[string]bool, len(raw))
	ids := make([]string, 0, len(raw))
	for _, id := range raw {
		if !runtimeIDPattern.MatchString(id) {
			return nil, invalidParams("runtime_ids must be canonical lower-case Runtime UUIDs")
		}
		if !seen[id] {
			seen[id] = true
			ids = append(ids, id)
		}
	}
	return ids, nil
}

// readingsSummary holds counts and totals only (no user text).
func readingsSummary(out GetRuntimesMetricsOutput) string {
	var cpu, mem float64
	for _, r := range out.Readings {
		if r.CPUMillicores != nil {
			cpu += *r.CPUMillicores
		}
		if r.MemoryMiB != nil {
			mem += *r.MemoryMiB
		}
	}
	return fmt.Sprintf("Sampled %d of %d Runtimes in workspace %s: CPU %s millicores, memory %s MiB in use.",
		out.Sampled, len(out.Readings), out.WorkspaceRef, strconv.FormatFloat(cpu, 'f', 1, 64), strconv.FormatFloat(mem, 'f', 1, 64))
}
