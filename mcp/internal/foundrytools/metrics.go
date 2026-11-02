package foundrytools

import (
	"context"
	"fmt"
	"strconv"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// metricsFields and usageFields are the allow-lists of GET
// /runtimes/{id}/metrics and /usage (contract §4). The usage body's agent
// run state, exit code and model token counts are agent-only and are not
// projected (Foundry Agents are out of scope).
var (
	metricsFields = []string{"cpu_millicores", "memory_mib", "cpus", "memory_mb", "sampled_at", "timestamp"}
	usageFields   = []string{"runtime_minutes"}
)

type getRuntimeMetricsArgs struct {
	WorkspaceRef string `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	RuntimeID    string `json:"runtime_id" jsonschema:"the Runtime id (a UUID from list_runtimes)"`
}

// RuntimeMetrics is the instantaneous metrics-server reading of a Runtime.
type RuntimeMetrics struct {
	CPUMillicores *float64 `json:"cpu_millicores,omitempty" jsonschema:"CPU in use, millicores (0 can mean no sample)"`
	MemoryMiB     *float64 `json:"memory_mib,omitempty" jsonschema:"memory in use, MiB (0 can mean no sample)"`
	CPUs          *float64 `json:"cpus,omitempty" jsonschema:"requested CPU limit"`
	MemoryMB      *int64   `json:"memory_mb,omitempty" jsonschema:"requested memory limit, MB"`
	SampledAt     string   `json:"sampled_at,omitempty"`
}

// RuntimeUsage is the runtime-minute rollup of a Runtime.
type RuntimeUsage struct {
	RuntimeMinutes *float64 `json:"runtime_minutes,omitempty"`
}

// GetRuntimeMetricsOutput is get_runtime_metrics' structuredContent.
type GetRuntimeMetricsOutput struct {
	WorkspaceRef string          `json:"workspace_ref"`
	RuntimeID    string          `json:"runtime_id"`
	Status       string          `json:"status"`
	Metrics      *RuntimeMetrics `json:"metrics,omitempty"`
	Usage        *RuntimeUsage   `json:"usage,omitempty"`
	MetricsError string          `json:"metrics_error,omitempty" jsonschema:"why metrics is missing"`
	UsageError   string          `json:"usage_error,omitempty" jsonschema:"why usage is missing (for example only the owner may read it)"`
}

func registerMetrics(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "get_runtime_metrics", description: descGetRuntimeMetrics, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in getRuntimeMetricsArgs) (*mcp.CallToolResult, GetRuntimeMetricsOutput, error) {
			out, err := runtimeMetrics(ctx, req, d, in)
			if err != nil {
				return nil, GetRuntimeMetricsOutput{}, err
			}
			return textResult(metricsSummary(out), out), out, nil
		})
}

// runtimeMetrics gates on fetchRuntime first: GET /runtimes/{id}/metrics has
// no authorization of its own and answers for any id (contract §4.1, §15.5),
// so nothing is requested for a Runtime the caller cannot see in the
// workspace. One failing half degrades to its *_error; both failing fails.
func runtimeMetrics(ctx context.Context, req *mcp.CallToolRequest, d Deps, in getRuntimeMetricsArgs) (GetRuntimeMetricsOutput, error) {
	rt, err := fetchRuntime(ctx, req, d, in.WorkspaceRef, in.RuntimeID)
	if err != nil {
		return GetRuntimeMetricsOutput{}, err
	}
	out := GetRuntimeMetricsOutput{WorkspaceRef: in.WorkspaceRef, RuntimeID: rt.ID, Status: rt.Status}

	mBody, mErr, err := fetchSection(ctx, req, d, rt.ID, "metrics")
	if err != nil {
		return GetRuntimeMetricsOutput{}, err
	}
	uBody, uErr, err := fetchSection(ctx, req, d, rt.ID, "usage")
	if err != nil {
		return GetRuntimeMetricsOutput{}, err
	}
	if mErr != "" && uErr != "" {
		return GetRuntimeMetricsOutput{}, toolFailure{text: mErr + "\n" + uErr}
	}
	if mErr == "" {
		m := projectMetrics(mBody)
		out.Metrics = &m
	}
	if uErr == "" {
		u := projectUsage(uBody)
		out.Usage = &u
	}
	out.MetricsError, out.UsageError = mErr, uErr
	return out, nil
}

// fetchSection reads GET /runtimes/{id}/{name}. Its failures come back as a
// message ("<name> unavailable: …"); only a cancelled call returns an error.
func fetchSection(ctx context.Context, req *mcp.CallToolRequest, d Deps, runtimeID, name string) (map[string]any, string, error) {
	route := "/runtimes/{id}/" + name
	p, err := runtimePath(runtimeID, name)
	if err != nil {
		return nil, "", err
	}
	resp, err := d.Proxy.CallRaw(ctx, req, proxyGet(p, route))
	if err != nil {
		if ctx.Err() != nil {
			return nil, "", err
		}
		return nil, name + " unavailable: " + cleanLine(err.Error(), maxStatusMessageRunes), nil
	}
	if resp.Status >= 400 {
		msg := fmt.Sprintf("%s unavailable: upstream status %d", name, resp.Status)
		if detail := upstreamDetail(resp.Body); detail != "" {
			msg += ": " + detail
		}
		return nil, msg, nil
	}
	obj, err := decodeObject(resp.Body, route)
	if err != nil {
		return nil, name + " unavailable: unexpected response from the compute service", nil
	}
	return obj, "", nil
}

func projectMetrics(body map[string]any) RuntimeMetrics {
	m := Allow(body, metricsFields)
	at := stamp(m, "sampled_at")
	if at == "" {
		at = stamp(m, "timestamp")
	}
	return RuntimeMetrics{CPUMillicores: number(m, "cpu_millicores"), MemoryMiB: number(m, "memory_mib"),
		CPUs: number(m, "cpus"), MemoryMB: integer(m, "memory_mb"), SampledAt: at}
}

func projectUsage(body map[string]any) RuntimeUsage {
	m := Allow(body, usageFields)
	return RuntimeUsage{RuntimeMinutes: number(m, "runtime_minutes")}
}

// metricsSummary holds numbers and status only (no user text).
func metricsSummary(out GetRuntimeMetricsOutput) string {
	parts := []string{"status " + out.Status}
	if m := out.Metrics; m != nil {
		if m.CPUMillicores != nil {
			parts = append(parts, "CPU "+strconv.FormatFloat(*m.CPUMillicores, 'f', -1, 64)+" millicores")
		}
		if m.MemoryMiB != nil {
			parts = append(parts, "memory "+strconv.FormatFloat(*m.MemoryMiB, 'f', -1, 64)+" MiB")
		}
	} else {
		parts = append(parts, "metrics unavailable")
	}
	if u := out.Usage; u != nil {
		if u.RuntimeMinutes != nil {
			parts = append(parts, "runtime "+strconv.FormatFloat(*u.RuntimeMinutes, 'f', -1, 64)+" min")
		}
	} else {
		parts = append(parts, "usage unavailable")
	}
	return fmt.Sprintf("Runtime %s in workspace %s: %s.", out.RuntimeID, out.WorkspaceRef, strings.Join(parts, ", "))
}
