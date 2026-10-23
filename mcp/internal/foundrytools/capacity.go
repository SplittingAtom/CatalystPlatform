package foundrytools

import (
	"context"
	"fmt"
	"strconv"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// descGetCapacity is the frozen description of get_capacity.

var (
	capacityNodeFields   = []string{"ready", "total"}
	capacityAmountFields = []string{"used", "total", "unit", "percent"}
	capacityVolumeFields = []string{"count", "provisioned_gib"}
	capacityFields       = []string{"nodes", "cpu", "memory", "volumes"}
)

type getCapacityArgs struct{}

// CapacityNodes counts the cluster's nodes.
type CapacityNodes struct {
	Ready *int64 `json:"ready,omitempty"`
	Total *int64 `json:"total,omitempty"`
}

// CapacityAmount is a used/total figure with its unit.
type CapacityAmount struct {
	Used    *float64 `json:"used,omitempty"`
	Total   *float64 `json:"total,omitempty"`
	Unit    string   `json:"unit,omitempty"`
	Percent *float64 `json:"percent,omitempty"`
}

// CapacityVolumes rolls up the Runtime volumes.
type CapacityVolumes struct {
	Count          *int64   `json:"count,omitempty"`
	ProvisionedGiB *float64 `json:"provisioned_gib,omitempty"`
}

// GetCapacityOutput is get_capacity's structuredContent.
type GetCapacityOutput struct {
	MetricsAvailable bool             `json:"metrics_available" jsonschema:"false when compute reported zero nodes: its Prometheus source is down and every figure is a placeholder zero"`
	Nodes            *CapacityNodes   `json:"nodes,omitempty"`
	CPU              *CapacityAmount  `json:"cpu,omitempty"`
	Memory           *CapacityAmount  `json:"memory,omitempty"`
	Volumes          *CapacityVolumes `json:"volumes,omitempty"`
}

func registerCapacity(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "get_capacity", description: descGetCapacity, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ getCapacityArgs) (*mcp.CallToolResult, GetCapacityOutput, error) {
			body, err := getJSON(ctx, req, d, "/capacity", "/capacity")
			if err != nil {
				return nil, GetCapacityOutput{}, err
			}
			obj, err := decodeObject(body, "/capacity")
			if err != nil {
				return nil, GetCapacityOutput{}, err
			}
			out := projectCapacity(obj)
			return textResult(capacitySummary(out), out), out, nil
		})
}

func projectCapacity(body map[string]any) GetCapacityOutput {
	m := Allow(body, capacityFields)
	out := GetCapacityOutput{}
	if n, ok := m["nodes"].(map[string]any); ok {
		n = Allow(n, capacityNodeFields)
		out.Nodes = &CapacityNodes{Ready: integer(n, "ready"), Total: integer(n, "total")}
	}
	out.CPU = capacityAmount(m["cpu"])
	out.Memory = capacityAmount(m["memory"])
	if v, ok := m["volumes"].(map[string]any); ok {
		v = Allow(v, capacityVolumeFields)
		out.Volumes = &CapacityVolumes{Count: integer(v, "count"), ProvisionedGiB: number(v, "provisioned_gib")}
	}
	// Compute answers 200 with zeros when Prometheus fails; zero nodes is
	// the only tell (contract §7). A body without a node total is unusable too.
	out.MetricsAvailable = out.Nodes != nil && out.Nodes.Total != nil && *out.Nodes.Total > 0
	return out
}

func capacityAmount(v any) *CapacityAmount {
	m, ok := v.(map[string]any)
	if !ok {
		return nil
	}
	m = Allow(m, capacityAmountFields)
	return &CapacityAmount{Used: number(m, "used"), Total: number(m, "total"), Unit: token(m, "unit"), Percent: number(m, "percent")}
}

func capacitySummary(out GetCapacityOutput) string {
	if !out.MetricsAvailable {
		return "Capacity data is unavailable: compute reported no nodes, which usually means its metrics source (Prometheus) is down. The figures returned are placeholders, not an empty cluster."
	}
	parts := []string{fmt.Sprintf("%s of %s nodes ready", numStr(out.Nodes.Ready), numStr(out.Nodes.Total))}
	if s := amountSummary("CPU", out.CPU); s != "" {
		parts = append(parts, s)
	}
	if s := amountSummary("memory", out.Memory); s != "" {
		parts = append(parts, s)
	}
	if v := out.Volumes; v != nil && v.Count != nil {
		s := fmt.Sprintf("%d volumes", *v.Count)
		if v.ProvisionedGiB != nil {
			s += fmt.Sprintf(" (%s GiB provisioned)", fmtFloat(*v.ProvisionedGiB))
		}
		parts = append(parts, s)
	}
	return "Cluster capacity: " + joinParts(parts) + "."
}

func amountSummary(label string, a *CapacityAmount) string {
	if a == nil || a.Used == nil || a.Total == nil {
		return ""
	}
	s := fmt.Sprintf("%s %s of %s", label, fmtFloat(*a.Used), fmtFloat(*a.Total))
	if a.Unit != "" {
		s += " " + a.Unit
	}
	if a.Percent != nil {
		s += " (" + fmtFloat(*a.Percent) + "%)"
	}
	return s
}

func numStr(n *int64) string {
	if n == nil {
		return "?"
	}
	return strconv.FormatInt(*n, 10)
}

func fmtFloat(f float64) string { return strconv.FormatFloat(f, 'f', -1, 64) }

func joinParts(parts []string) string {
	s := ""
	for i, p := range parts {
		if i > 0 {
			s += ", "
		}
		s += p
	}
	return s
}
