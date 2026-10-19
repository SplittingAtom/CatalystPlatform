package tools

import (
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/sqlguard"
)

// CAT-242: no sql opens an empty editor with a hint and touches no upstream.
func TestOpenLakeQueryWithoutSQLIsAHint(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	res, err := call(t, cs, "open_lake_query", map[string]any{})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	if text := res.Content[0].(*mcp.TextContent).Text; !strings.Contains(text, "empty editor") {
		t.Fatalf("hint = %q", text)
	}
	if n := api.calls("/query/sql"); n != 0 {
		t.Fatalf("/query/sql called %d times, want 0", n)
	}
}

// CAT-242: sql runs through the read-only path and the body is lifted into the result.
func TestOpenLakeQueryRunsReadOnlyAndReturnsTheResult(t *testing.T) {
	api := newStubAPI(t)
	api.route("/query/sql", 200, queryBody)
	cs := sessionWith(t, api, sqlguard.RequireSingleSelect)
	res, err := call(t, cs, "open_lake_query", map[string]any{"sql": "SELECT player_id, g FROM mlb.lahman.batting LIMIT 2"})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	if body := api.last(t).Body; body != `{"sql":"SELECT player_id, g FROM mlb.lahman.batting LIMIT 2","read_only":true}` {
		t.Fatalf("upstream body = %s", body)
	}
	var out struct {
		SQL    string `json:"sql"`
		Result struct {
			RowCount int `json:"row_count"`
			Schema   []struct {
				Name string `json:"name"`
			} `json:"schema"`
		} `json:"result"`
	}
	structuredOf(t, res, &out)
	if out.SQL == "" || out.Result.RowCount != 2 || len(out.Result.Schema) != 2 {
		t.Fatalf("structured = %+v", out)
	}
	if text := res.Content[0].(*mcp.TextContent).Text; text != "2 rows, 2 columns: player_id, g" {
		t.Fatalf("summary = %q", text)
	}
}

// CAT-242: the classifier refuses anything but one SELECT, as an isError result.
func TestOpenLakeQueryRefusesNonSelect(t *testing.T) {
	api := newStubAPI(t)
	cs := sessionWith(t, api, sqlguard.RequireSingleSelect)
	res, err := call(t, cs, "open_lake_query", map[string]any{"sql": "DROP TABLE mlb.lahman.batting"})
	if err != nil {
		t.Fatal(err)
	}
	if !res.IsError {
		t.Fatalf("want isError, got %+v", res)
	}
	if n := api.calls("/query/sql"); n != 0 {
		t.Fatalf("/query/sql called %d times, want 0", n)
	}
	// The refusal keeps the sql and carries the detail, so the app can show both.
	var out struct {
		SQL   string `json:"sql"`
		Error string `json:"error"`
	}
	structuredOf(t, res, &out)
	if out.SQL != "DROP TABLE mlb.lahman.batting" || out.Error == "" || strings.HasPrefix(out.Error, "{") {
		t.Fatalf("structured = %+v", out)
	}
}

// CAT-242: an upstream failure is an isError result with the API's detail.
func TestOpenLakeQueryUpstreamErrorIsToolError(t *testing.T) {
	api := newStubAPI(t)
	api.route("/query/sql", 400, `{"detail":"Binder Error: column x not found"}`)
	cs := session(t, api)
	res, err := call(t, cs, "open_lake_query", map[string]any{"sql": "SELECT x FROM mlb.lahman.batting"})
	if err != nil {
		t.Fatal(err)
	}
	if !res.IsError || !strings.Contains(res.Content[0].(*mcp.TextContent).Text, "Binder Error") {
		t.Fatalf("result = %+v", res)
	}
	var out struct {
		SQL   string `json:"sql"`
		Error string `json:"error"`
	}
	structuredOf(t, res, &out)
	if out.SQL == "" || out.Error != "Binder Error: column x not found" {
		t.Fatalf("structured = %+v", out)
	}
}
