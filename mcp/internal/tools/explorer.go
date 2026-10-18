package tools

import (
	"context"
	"strconv"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// descOpenLakehouseExplorer is spec-owned (approved by the owner on 2026-10-18).
const descOpenLakehouseExplorer = "Open the Lakehouse Explorer, an interactive tree of the lake's catalogs, namespaces, tables and views with schemas and sample rows. Hosts that render MCP Apps show the explorer; others receive the catalog list with totals."

// ExplorerTotals counts what the first view of the tree shows (owner decision
// 2026-10-18: catalogs and namespaces, from the one /namespaces call).
type ExplorerTotals struct {
	Catalogs   int `json:"catalogs"`
	Namespaces int `json:"namespaces"`
}

// ExplorerOutput is open_lakehouse_explorer's structuredContent: what the app
// renders first, and a useful answer for hosts without MCP Apps (spec M12).
type ExplorerOutput struct {
	Catalogs []CatalogSummary `json:"catalogs"`
	Totals   ExplorerTotals   `json:"totals"`
}

// explorerMeta makes this the only UI-bearing tool. The deprecated flat
// _meta["ui/resourceUri"] key is deliberately not emitted.
func explorerMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.URI, "visibility": []string{"model", "app"}}}
}

func registerExplorer(r *registrar, d Deps, cache *namespacesCache) {
	addTyped(r, toolSpec{name: "open_lakehouse_explorer", description: descOpenLakehouseExplorer, annotations: readOnly()}, explorerMeta(),
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, ExplorerOutput, error) {
			names, err := namespaces(ctx, req, d, cache)
			if err != nil {
				return nil, ExplorerOutput{}, err
			}
			catalogs := groupCatalogs(names)
			out := ExplorerOutput{Catalogs: catalogs, Totals: ExplorerTotals{Catalogs: len(catalogs), Namespaces: len(names)}}
			summary := strconv.Itoa(out.Totals.Catalogs) + " catalogs, " + strconv.Itoa(out.Totals.Namespaces) +
				" namespaces. Expand a catalog with list_catalog_namespaces, then list_namespace_tables for its tables and views."
			return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: summary}}}, out, nil
		})
}
