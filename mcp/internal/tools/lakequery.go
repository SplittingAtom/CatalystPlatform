package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/app"
)

// descOpenLakeQuery is spec-owned (CAT-242 contract, approved 2026-10-19).
const descOpenLakeQuery = "Open Lake Query, a SQL editor with a results panel over the lake's read-only query path. Pass sql to open it pre-filled and already run (one read-only SELECT; the same rules as query_sql_readonly). Pass engine \"datafusion\" to run on DataFusion (the rules of query_sql_datafusion) instead of the default \"duckdb\"; the editor keeps that engine for later runs. Hosts that render MCP Apps show the editor and grid; others receive the query result, or a hint when no sql was given."

// lakeQueryHint is the text answer when the tool opens an empty editor.
const lakeQueryHint = "Lake Query opened with an empty editor. Call open_lake_query with sql to run one read-only SELECT, or use query_sql_readonly directly."

// lakeQueryMaxSummaryColumns bounds the column list in the text summary.
const lakeQueryMaxSummaryColumns = 20

type lakeQueryArgs struct {
	// SQL is optional: one read-only SELECT to run when the app opens.
	SQL string `json:"sql,omitempty"`
	// Engine is "duckdb" (default) or "datafusion".
	Engine string `json:"engine,omitempty" jsonschema:"query engine: duckdb (default) or datafusion"`
}

// LakeQueryOutput is open_lake_query's structuredContent. Result is the
// /query/sql body untouched ({schema, data, row_count, ...}): the app and the
// model read it exactly as query_sql_readonly returns it.
type LakeQueryOutput struct {
	SQL string `json:"sql,omitempty"`
	// Engine is the engine the query ran on, and the one the editor keeps.
	Engine string         `json:"engine,omitempty"`
	Result map[string]any `json:"result,omitempty"`
	// Error is the lake's refusal or failure text when SQL was given and
	// did not run, so the app can show the SQL beside the error.
	Error string `json:"error,omitempty"`
}

// lakeQueryMeta is UI-bearing and visible to models (CAT-242): a model may
// open a pre-filled query for the user.
func lakeQueryMeta() mcp.Meta {
	return mcp.Meta{"ui": map[string]any{"resourceUri": app.QueryURI, "visibility": []string{"model", "app"}}}
}

func registerLakeQuery(r *registrar, d Deps) {
	// Only a call that carries sql holds a query slot: the empty open is free.
	run := limitedTyped(d, func(ctx context.Context, req *mcp.CallToolRequest, in lakeQueryArgs) (*mcp.CallToolResult, LakeQueryOutput, error) {
		return runLakeQuery(ctx, req, d, in.SQL, in.Engine)
	})
	addTyped(r, toolSpec{name: "open_lake_query", description: descOpenLakeQuery, annotations: readOnly()}, lakeQueryMeta(),
		func(ctx context.Context, req *mcp.CallToolRequest, in lakeQueryArgs) (*mcp.CallToolResult, LakeQueryOutput, error) {
			engine, ok := normalizeEngine(in.Engine)
			if !ok {
				return nil, LakeQueryOutput{}, toolFailure{text: `engine must be "duckdb" or "datafusion"`}
			}
			if strings.TrimSpace(in.SQL) == "" {
				return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: lakeQueryHint}}}, LakeQueryOutput{Engine: engine}, nil
			}
			return run(ctx, req, lakeQueryArgs{SQL: in.SQL, Engine: engine})
		})
}

// normalizeEngine maps "" to the default engine; ok is false for an unknown one.
func normalizeEngine(engine string) (string, bool) {
	switch strings.ToLower(strings.TrimSpace(engine)) {
	case "", engineDuckDB:
		return engineDuckDB, true
	case engineDataFusion:
		return engineDataFusion, true
	}
	return "", false
}

// runLakeQuery is query_sql_readonly's path (local classifier, then
// /query/sql with read_only), or query_sql_datafusion's for engine
// "datafusion", with the body lifted into the typed output.
func runLakeQuery(ctx context.Context, req *mcp.CallToolRequest, d Deps, sql, engine string) (*mcp.CallToolResult, LakeQueryOutput, error) {
	var res *mcp.CallToolResult
	var err error
	if engine == engineDataFusion {
		res, err = dataFusionSQL(ctx, req, d, sql, 0)
	} else {
		res, err = readOnlySQL(ctx, req, d, sql)
	}
	if err != nil {
		return nil, LakeQueryOutput{}, err
	}
	if res.IsError {
		// isError with the output still typed: the app pre-fills the editor
		// and shows the error; models get the same text block as before.
		// go-sdk v1.9 no longer copies the typed output into an error
		// result, so it is set here.
		text := resultText(res)
		out := LakeQueryOutput{SQL: sql, Engine: engine, Error: errorDetail(text)}
		structured, err := json.Marshal(out)
		if err != nil {
			return nil, LakeQueryOutput{}, err
		}
		return &mcp.CallToolResult{IsError: true, Content: []mcp.Content{&mcp.TextContent{Text: text}},
			StructuredContent: json.RawMessage(structured)}, out, nil
	}
	raw, ok := res.StructuredContent.(json.RawMessage)
	if !ok {
		raw, err = json.Marshal(res.StructuredContent)
		if err != nil {
			return nil, LakeQueryOutput{}, toolFailure{text: "query result could not be encoded"}
		}
	}
	var result map[string]any
	if err := json.Unmarshal(raw, &result); err != nil || result == nil {
		return nil, LakeQueryOutput{}, toolFailure{text: "query result was not a JSON object"}
	}
	out := LakeQueryOutput{SQL: sql, Engine: engine, Result: result}
	return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: lakeQuerySummary(result)}}}, out, nil
}

// errorDetail lifts the "detail" of the proxy's {error, status_code, detail}
// text block, or returns the text as is.
func errorDetail(text string) string {
	var body struct {
		Detail any `json:"detail"`
	}
	if err := json.Unmarshal([]byte(text), &body); err == nil && body.Detail != nil {
		if s, ok := body.Detail.(string); ok {
			return s
		}
		if raw, err := json.Marshal(body.Detail); err == nil {
			return string(raw)
		}
	}
	return text
}

// resultText is the first text block of a tool result ("" when none).
func resultText(res *mcp.CallToolResult) string {
	for _, c := range res.Content {
		if tc, ok := c.(*mcp.TextContent); ok {
			return tc.Text
		}
	}
	return ""
}

// lakeQuerySummary is the text block beside the result: row count and the
// first column names, so a host without MCP Apps still gets an answer.
func lakeQuerySummary(result map[string]any) string {
	rows := -1
	if n, ok := result["row_count"].(float64); ok {
		rows = int(n)
	}
	var names []string
	if schema, ok := result["schema"].([]any); ok {
		for _, c := range schema {
			if col, ok := c.(map[string]any); ok {
				if name, ok := col["name"].(string); ok {
					names = append(names, name)
				}
			}
		}
	}
	shown := names
	more := ""
	if len(shown) > lakeQueryMaxSummaryColumns {
		shown = shown[:lakeQueryMaxSummaryColumns]
		more = fmt.Sprintf(" (+%d more)", len(names)-lakeQueryMaxSummaryColumns)
	}
	rowText := "unknown rows"
	if rows >= 0 {
		rowText = fmt.Sprintf("%d rows", rows)
	}
	if total, ok := result["total_count"].(float64); ok && rows >= 0 && int(total) > rows {
		rowText = fmt.Sprintf("%d of %d rows", rows, int(total))
	}
	return fmt.Sprintf("%s, %d columns: %s%s", rowText, len(names), strings.Join(shown, ", "), more)
}
