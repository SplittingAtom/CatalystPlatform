package tools

import (
	"context"
	"encoding/json"
	"net/http"
	"strconv"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const (
	// DefaultPreviewMaxRows is preview_table's hard cap (spec M16).
	DefaultPreviewMaxRows = 200
	previewDefaultRows    = 50 // what the Explorer asks for
)

// descPreviewTable is the spec-owned description (pending owner approval,
// batched with open_lakehouse_explorer).
const descPreviewTable = "Show sample rows from one table or view: the first rows (default 50, at most 200) as columnar data with the column types. Read-only; for filtering or aggregation use query_sql_readonly."

type previewArgs struct {
	Catalog   string `json:"catalog"`
	Namespace string `json:"namespace"`
	Name      string `json:"name" jsonschema:"table or view name"`
	Limit     *int   `json:"limit,omitempty" jsonschema:"rows to return: 0 or absent means 50; capped at 200"`
}

// ResultColumn is one column of a query result.
type ResultColumn struct {
	Name string `json:"name"`
	Type string `json:"type"`
}

// PreviewOutput is preview_table's columnar structuredContent, the same shape
// query_sql_readonly returns (spec M10).
type PreviewOutput struct {
	Schema   []ResultColumn   `json:"schema"`
	Data     map[string][]any `json:"data"`
	RowCount int              `json:"row_count"`
}

// previewLimit applies the limit rule (owner decision 2026-10-18): absent or
// 0 -> 50, negative -> refused, above the cap -> the cap.
func previewLimit(limit *int, maxRows int) (int, error) {
	switch {
	case limit == nil || *limit == 0:
		return min(previewDefaultRows, maxRows), nil
	case *limit < 0:
		return 0, invalidParams("limit must not be negative")
	default:
		return min(*limit, maxRows), nil
	}
}

// previewSQL composes the only statement preview_table runs. Every part must
// match the identifier rule first, so the statement is a single relation by
// construction and needs no quoting (the API resolves only unquoted
// catalog.namespace.table references; owner decision 2026-10-18).
func previewSQL(catalog, namespace, name string, limit int) (string, error) {
	if err := checkIdentifiers([2]string{"catalog", catalog}, [2]string{"namespace", namespace}, [2]string{"name", name}); err != nil {
		return "", err
	}
	return "SELECT * FROM " + catalog + "." + namespace + "." + name + " LIMIT " + strconv.Itoa(limit), nil
}

func registerPreview(r *registrar, d Deps) {
	maxRows := d.PreviewMaxRows
	if maxRows <= 0 {
		maxRows = DefaultPreviewMaxRows
	}
	addTyped(r, toolSpec{name: "preview_table", description: descPreviewTable, annotations: readOnly()}, appVisible(),
		limitedTyped(d, func(ctx context.Context, req *mcp.CallToolRequest, in previewArgs) (*mcp.CallToolResult, PreviewOutput, error) {
			limit, err := previewLimit(in.Limit, maxRows)
			if err != nil {
				return nil, PreviewOutput{}, err
			}
			sql, err := previewSQL(in.Catalog, in.Namespace, in.Name, limit)
			if err != nil {
				return nil, PreviewOutput{}, err
			}
			if err := d.CheckSelect(sql); err != nil { // defence in depth: same gate as query_sql_readonly
				return nil, PreviewOutput{}, toolFailure{text: err.Error()}
			}
			resp, err := d.Proxy.CallRaw(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/query/sql",
				Route: "/query/sql#preview", JSON: readOnlySQLBody{SQL: sql, ReadOnly: true}})
			if err != nil {
				return nil, PreviewOutput{}, err
			}
			if resp.Status >= 400 {
				return nil, PreviewOutput{}, failureFrom(resp)
			}
			out, err := previewOutput(resp.Body, limit)
			if err != nil {
				return nil, PreviewOutput{}, err
			}
			return proxy.ToolResult(resp), out, nil
		}))
}

func previewOutput(body []byte, limit int) (PreviewOutput, error) {
	var rest PreviewOutput
	if err := json.Unmarshal(body, &rest); err != nil {
		return PreviewOutput{}, toolFailure{text: "unexpected query response"}
	}
	if rest.Schema == nil {
		rest.Schema = []ResultColumn{}
	}
	if rest.Data == nil {
		rest.Data = map[string][]any{}
	}
	if rest.RowCount > limit {
		return PreviewOutput{}, toolFailure{text: "upstream returned more rows than requested"}
	}
	for _, column := range rest.Data {
		if len(column) > limit {
			return PreviewOutput{}, toolFailure{text: "upstream returned more rows than requested"}
		}
	}
	return rest, nil
}
