package tools

import (
	"context"
	"net/http"
	"strconv"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/sqlguard"
)

const (
	eventLogDefaultLimit = 100
	eventLogMinLimit     = 1
	eventLogMaxLimit     = 10_000
	// classifierRefusalStatus is the status_code Python reported for a local refusal.
	classifierRefusalStatus = http.StatusBadRequest
)

type sqlArgs struct {
	SQL string `json:"sql"`
}

type queryEventLogArgs struct {
	Where *string `json:"where,omitempty"`
	Limit int     `json:"limit,omitempty"`
}

type sqlBody struct {
	SQL string `json:"sql"`
}

type readOnlySQLBody struct {
	SQL      string `json:"sql"`
	ReadOnly bool   `json:"read_only"`
}

func registerQuery(s *mcp.Server, d Deps) {
	add(s, toolSpec{name: "query_sql", description: descQuerySql, annotations: lakeSQL()},
		limited(d, func(ctx context.Context, req *mcp.CallToolRequest, in sqlArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/query/sql",
				Route: "/query/sql", JSON: sqlBody{SQL: in.SQL}})
		}))

	add(s, toolSpec{name: "query_sql_readonly", description: descQuerySqlReadonly, annotations: readOnly()},
		limited(d, func(ctx context.Context, req *mcp.CallToolRequest, in sqlArgs) (*mcp.CallToolResult, error) {
			return readOnlySQL(ctx, req, d, in.SQL)
		}))

	add(s, toolSpec{name: "query_event_log", description: descQueryEventLog, annotations: readOnly(),
		defaults: map[string]any{"limit": eventLogDefaultLimit}},
		limited(d, func(ctx context.Context, req *mcp.CallToolRequest, in queryEventLogArgs) (*mcp.CallToolResult, error) {
			if in.Where != nil {
				if err := sqlguard.CheckPredicate(*in.Where); err != nil {
					return proxy.LocalErrorResult(classifierRefusalStatus, err.Error()), nil
				}
			}
			return readOnlySQL(ctx, req, d, eventLogSQL(in))
		}))
}

// readOnlySQL checks locally as well as in the API: an API that predates the
// read_only flag would ignore it, so it is never the only gate (CAT-214).
func readOnlySQL(ctx context.Context, req *mcp.CallToolRequest, d Deps, sql string) (*mcp.CallToolResult, error) {
	if err := d.CheckSelect(sql); err != nil {
		return proxy.LocalErrorResult(classifierRefusalStatus, err.Error()), nil
	}
	return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/query/sql",
		Route: "/query/sql#read_only", JSON: readOnlySQLBody{SQL: sql, ReadOnly: true}})
}

// eventLogSQL reproduces the Python statement byte for byte; the clamp is
// max(1, min(limit, 10000)). The predicate is interpolated as given once
// CheckPredicate has refused comments and ';' in it, and the whole statement
// then goes through the classifier.
func eventLogSQL(in queryEventLogArgs) string {
	limit := min(max(in.Limit, eventLogMinLimit), eventLogMaxLimit)
	where := ""
	if in.Where != nil && *in.Where != "" {
		where = "WHERE " + *in.Where + " "
	}
	return "SELECT * FROM catalyst.system.events " +
		where +
		"QUALIFY ROW_NUMBER() OVER (PARTITION BY entry_id ORDER BY ingested_at) = 1 " +
		"ORDER BY ts DESC LIMIT " + strconv.Itoa(limit)
}
