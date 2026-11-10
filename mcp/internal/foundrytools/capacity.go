package foundrytools

import (
	"context"
	"fmt"
	"strconv"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// The tool description, descGetCapacity, lives in descriptions.go and is
// frozen in testdata/foundry-tools-list.json.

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
	MetricsAvailable bool             `json:"metrics_available" jsonschema:"false when compute reported no usable node count (typically zero nodes because its Prometheus source is down); nodes, cpu, memory and volumes are then omitted"`
	Nodes            *CapacityNodes   `json:"nodes,omitempty"`
	CPU              *CapacityAmount  `json:"cpu,omitempty"`
	Memory           *CapacityAmount  `json:"memory,omitempty"`
	Volumes          *CapacityVolumes `json:"volumes,omitempty"`

	// NodesReported is whether the body carried a numeric node total; it
	// only selects the summary wording and is not part of the output.
	NodesReported bool `json:"-"`
}

func registerCapacity(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "get_capacity", description: descGetCapacity, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ getCapacityArgs) (*mcp.CallToolResult, GetCapacityOutput, error) {
			out, err := getCapacity(ctx, req, d)
			if err != nil {
				return nil, GetCapacityOutput{}, err
			}
			return textResult(capacitySummary(out), out), out, nil
		})
}

// getCapacity is GET /capacity (contract §7), projected. Shared by
// get_capacity and the Cluster Stats launch tool (CAT-248).
func getCapacity(ctx context.Context, req *mcp.CallToolRequest, d Deps) (GetCapacityOutput, error) {
	body, err := getJSON(ctx, req, d, "/capacity", "/capacity")
	if err != nil {
		return GetCapacityOutput{}, err
	}
	obj, err := decodeObject(body, "/capacity")
	if err != nil {
		return GetCapacityOutput{}, err
	}
	return projectCapacity(obj), nil
}

func projectCapacity(body map[string]any) GetCapacityOutput {
	m := Allow(body, capacityFields)
	out := GetCapacityOutput{}
	var nodes *CapacityNodes
	if n, ok := m["nodes"].(map[string]any); ok {
		n = Allow(n, capacityNodeFields)
		nodes = &CapacityNodes{Ready: integer(n, "ready"), Total: integer(n, "total")}
	}
	// Compute answers 200 with zeros when Prometheus fails; zero nodes is
	// the only tell (contract §7). A body without a node total is unusable
	// too. Either way no figure is passed on: they would be placeholders.
	out.MetricsAvailable = nodes != nil && nodes.Total != nil && *nodes.Total > 0
	if !out.MetricsAvailable {
		out.NodesReported = nodes != nil && nodes.Total != nil
		return out
	}
	out.Nodes = nodes
	out.CPU = capacityAmount(m["cpu"])
	out.Memory = capacityAmount(m["memory"])
	if v, ok := m["volumes"].(map[string]any); ok {
		v = Allow(v, capacityVolumeFields)
		out.Volumes = &CapacityVolumes{Count: integer(v, "count"), ProvisionedGiB: number(v, "provisioned_gib")}
	}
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
		if !out.NodesReported {
			return "Cluster capacity rollup unavailable: compute's response carried no usable node count, so no figures are reported."
		}
		return "Capacity data is unavailable: compute reported no nodes, which usually means its metrics source (Prometheus) is down. No figures are reported; this is not an empty cluster."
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
