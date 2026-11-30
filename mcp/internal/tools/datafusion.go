package tools

import (
	"context"
	"encoding/json"
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

// descQuerySqlDataFusion is spec-owned (DataFusion engine on the MCP server).
const descQuerySqlDataFusion = "Run a read-only SELECT against the lake on the DataFusion engine (rust-flight).\n\n" +
	"Use it for joins, aggregations and large tables: DataFusion streams from object storage and " +
	"handles multi-table joins with filters that the default engine (query_sql_readonly, DuckDB) may refuse or fail on. " +
	"Accepts exactly one SELECT statement (WITH ... SELECT and UNION are fine); DDL, DML, COPY, SET and several " +
	"statements are refused. The dialect is DataFusion SQL (PostgreSQL-like), not DuckDB: no DESCRIBE/SUMMARIZE, " +
	"no QUALIFY. Reference tables as catalog.namespace.table. Data policies (masking, row filters) apply as for " +
	"query_sql_readonly.\n\n" +
	"At most max_rows rows are returned (default 1000, up to 10000); \"truncated\": true means more rows matched, " +
	"so add a LIMIT or aggregate. Results are columnar: " +
	"{\"schema\": [...], \"data\": {col: [values]}, \"row_count\": n, \"truncated\": bool}."

const (
	dataFusionDefaultMaxRows = 1000
	dataFusionMaxRows        = 10_000
	// dataFusionRoute is the metrics/log label of the rust-flight call.
	dataFusionRoute = "flight:/query"
	// engineUnavailableStatus is the status of a local refusal when the
	// server has no DataFusion upstream configured.
	engineUnavailableStatus = http.StatusServiceUnavailable
)

// Query engines a lake query can run on.
const (
	engineDuckDB     = "duckdb"
	engineDataFusion = "datafusion"
)

type dataFusionArgs struct {
	SQL     string `json:"sql"`
	MaxRows int    `json:"max_rows,omitempty"`
}

// flightSQLBody is rust-flight's POST /query body.
type flightSQLBody struct {
	SQL     string `json:"sql"`
	MaxRows int    `json:"max_rows"`
}

func registerDataFusion(s *registrar, d Deps) {
	add(s, toolSpec{name: "query_sql_datafusion", description: descQuerySqlDataFusion, annotations: readOnly(),
		defaults: map[string]any{"max_rows": dataFusionDefaultMaxRows}},
		limited(d, func(ctx context.Context, req *mcp.CallToolRequest, in dataFusionArgs) (*mcp.CallToolResult, error) {
			return dataFusionSQL(ctx, req, d, in.SQL, in.MaxRows)
		}))
}

// clampMaxRows maps an absent (0) or out-of-range max_rows to the bounds.
func clampMaxRows(n int) int {
	if n <= 0 {
		return dataFusionDefaultMaxRows
	}
	return min(n, dataFusionMaxRows)
}

// dataFusionSQL is query_sql_readonly's contract on the DataFusion engine:
// the same local classifier first (rust-flight also refuses anything but a
// query in its planner), then POST {flight}/query with the caller's
// credential, so Shield evaluates the caller exactly as on /query/sql.
func dataFusionSQL(ctx context.Context, req *mcp.CallToolRequest, d Deps, sql string, maxRows int) (*mcp.CallToolResult, error) {
	if d.Flight == nil {
		return proxy.LocalErrorResult(engineUnavailableStatus, "the DataFusion engine is not configured on this server"), nil
	}
	if err := d.CheckSelect(sql); err != nil {
		return proxy.LocalErrorResult(classifierRefusalStatus, err.Error()), nil
	}
	resp, err := d.Flight.CallRaw(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/query",
		Route: dataFusionRoute, JSON: flightSQLBody{SQL: sql, MaxRows: clampMaxRows(maxRows)}})
	if err != nil {
		return nil, err
	}
	return proxy.ToolResult(flightErrorAsDetail(resp)), nil
}

// flightErrorAsDetail rewrites rust-flight's {"error": "..."} failure body
// as {"detail": "..."}, so both engines fail with the same tool-result shape.
func flightErrorAsDetail(resp proxy.Response) proxy.Response {
	if resp.Status < http.StatusBadRequest {
		return resp
	}
	var body struct {
		Error *string `json:"error"`
	}
	if err := json.Unmarshal(resp.Body, &body); err != nil || body.Error == nil {
		return resp
	}
	detail, _ := json.Marshal(map[string]string{"detail": *body.Error}) // a map of strings always encodes
	return proxy.Response{Status: resp.Status, Body: detail}
}
