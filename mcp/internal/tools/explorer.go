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

// descOpenLakehousePicker is spec-owned (CAT-241 contract, approved 2026-10-19).
const descOpenLakehousePicker = "Open the Lakehouse Picker, a compact tree of the lake's catalogs, namespaces, tables and views; clicking an item inserts its identifier into the chat composer. Hosts that render MCP Apps show the picker; others receive the catalog list with totals."

// pickerMeta is UI-bearing and visible to models (owner decision 2026-11-23,
// superseding CAT-241's app-only contract): app-only tools are hidden from
// the model, so no agent could open the picker. Hosts without MCP Apps get
// the catalog list as text.
func pickerMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.PickerURI, "visibility": []string{"model", "app"}}}
}

// explorerOutput is what both tree-bearing apps render first: the catalogs
// and totals from the one cached /namespaces call.
func explorerOutput(ctx context.Context, req *mcp.CallToolRequest, d Deps, cache *namespacesCache) (ExplorerOutput, error) {
	names, err := namespaces(ctx, req, d, cache)
	if err != nil {
		return ExplorerOutput{}, err
	}
	catalogs := groupCatalogs(names)
	return ExplorerOutput{Catalogs: catalogs, Totals: ExplorerTotals{Catalogs: len(catalogs), Namespaces: len(names)}}, nil
}

func registerPicker(r *registrar, d Deps, cache *namespacesCache) {
	addTyped(r, toolSpec{name: "open_lakehouse_picker", description: descOpenLakehousePicker, annotations: readOnly()}, pickerMeta(),
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, ExplorerOutput, error) {
			out, err := explorerOutput(ctx, req, d, cache)
			if err != nil {
				return nil, ExplorerOutput{}, err
			}
			summary := strconv.Itoa(out.Totals.Catalogs) + " catalogs, " + strconv.Itoa(out.Totals.Namespaces) +
				" namespaces. Click an item in the Lakehouse Picker to insert its identifier into the chat."
			return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: summary}}}, out, nil
		})
}
