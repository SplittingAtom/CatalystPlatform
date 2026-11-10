package foundrytools

import (
	"context"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// clusterStatsMeta points open_cluster_stats at the Cluster Stats template
// (CAT-248). It is visible to models and Apps hosts alike: a model may open
// the dashboard for the user, and the app refreshes by calling the tool
// again. The deprecated flat _meta["ui/resourceUri"] key is not emitted.
func clusterStatsMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.ClusterStatsURI, "visibility": []string{"model", "app"}}}
}

// registerClusterStats adds open_cluster_stats (CAT-248): the Cluster Stats
// MCP App's launch tool. Its output is get_capacity's, from the same one
// upstream call, so non-Apps hosts get the capacity rollup as text.
func registerClusterStats(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "open_cluster_stats", description: descOpenClusterStats, annotations: readOnly(), meta: clusterStatsMeta()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ getCapacityArgs) (*mcp.CallToolResult, GetCapacityOutput, error) {
			out, err := getCapacity(ctx, req, d)
			if err != nil {
				return nil, GetCapacityOutput{}, err
			}
			return textResult(capacitySummary(out), out), out, nil
		})
}
