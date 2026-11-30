package tools

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

func proxyResp(status int, body string) proxy.Response {
	return proxy.Response{Status: status, Body: []byte(body)}
}

const flightBody = `{"schema":[{"name":"i_category","type":"string"},{"name":"sales","type":"decimal"}],"data":{"i_category":["Music","Shoes"],"sales":[1.5,2.5]},"row_count":2,"execution_time_ms":1349,"truncated":false}`

// The SELECT goes to rust-flight's /query with the caller's credential and the
// default row cap, never to the API's /query/sql; the body comes back verbatim.
func TestQuerySQLDataFusionProxiesToFlight(t *testing.T) {
	api, flight := newStubAPI(t), newStubAPI(t)
	flight.route("/query", 200, flightBody)
	cs := sessionWithFlight(t, api, flight)
	res, err := call(t, cs, "query_sql_datafusion", map[string]any{"sql": "SELECT i_category, sum(ss_ext_sales_price) AS sales FROM tpcds.sf1.store_sales GROUP BY 1"})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	got := flight.last(t)
	if got.Method != "POST" || got.Path != "/query" || got.APIKey != testKey {
		t.Fatalf("upstream = %+v", got)
	}
	if got.Body != `{"sql":"SELECT i_category, sum(ss_ext_sales_price) AS sales FROM tpcds.sf1.store_sales GROUP BY 1","max_rows":1000}` {
		t.Fatalf("upstream body = %s", got.Body)
	}
	if api.count() != 0 {
		t.Fatalf("the API was called %d times, want 0", api.count())
	}
	var out struct {
		RowCount  int  `json:"row_count"`
		Truncated bool `json:"truncated"`
	}
	structuredOf(t, res, &out)
	if out.RowCount != 2 {
		t.Fatalf("structured = %+v", out)
	}
}

func TestQuerySQLDataFusionClampsMaxRows(t *testing.T) {
	for _, tc := range []struct {
		in   int
		want string
	}{{5, `"max_rows":5`}, {50_000, `"max_rows":10000`}, {-3, `"max_rows":1000`}} {
		api, flight := newStubAPI(t), newStubAPI(t)
		flight.route("/query", 200, flightBody)
		cs := sessionWithFlight(t, api, flight)
		if _, err := call(t, cs, "query_sql_datafusion", map[string]any{"sql": "SELECT 1", "max_rows": tc.in}); err != nil {
			t.Fatal(err)
		}
		if body := flight.last(t).Body; !strings.Contains(body, tc.want) {
			t.Fatalf("max_rows %d: body = %s, want %s", tc.in, body, tc.want)
		}
	}
}

// The local classifier refuses before any upstream call, as on query_sql_readonly.
func TestQuerySQLDataFusionRefusesNonSelectLocally(t *testing.T) {
	api, flight := newStubAPI(t), newStubAPI(t)
	cs := sessionWithFlight(t, api, flight)
	for _, sql := range []string{"DROP TABLE tpcds.sf1.store", "CREATE EXTERNAL TABLE t STORED AS CSV LOCATION '/etc/passwd'", "SELECT 1; SELECT 2"} {
		res, err := call(t, cs, "query_sql_datafusion", map[string]any{"sql": sql})
		if err != nil {
			t.Fatal(err)
		}
		if !res.IsError {
			t.Fatalf("%q: want isError, got %+v", sql, res)
		}
	}
	if flight.count() != 0 {
		t.Fatalf("flight called %d times, want 0", flight.count())
	}
}

// rust-flight's {"error": ...} becomes the same {status_code, detail} shape
// the API-backed query tools return.
func TestQuerySQLDataFusionErrorUsesDetailShape(t *testing.T) {
	api, flight := newStubAPI(t), newStubAPI(t)
	flight.route("/query", 500, `{"error":"Table not found"}`)
	cs := sessionWithFlight(t, api, flight)
	res, err := call(t, cs, "query_sql_datafusion", map[string]any{"sql": "SELECT * FROM a.b.c"})
	if err != nil {
		t.Fatal(err)
	}
	if !res.IsError {
		t.Fatalf("want isError, got %+v", res)
	}
	var out struct {
		StatusCode int    `json:"status_code"`
		Detail     string `json:"detail"`
	}
	structuredOf(t, res, &out)
	if out.StatusCode != 500 || out.Detail != "Table not found" {
		t.Fatalf("structured = %+v", out)
	}
}

func TestQuerySQLDataFusionWithoutFlightRefuses(t *testing.T) {
	api := newStubAPI(t)
	cs := sessionWithFlight(t, api, nil)
	res, err := call(t, cs, "query_sql_datafusion", map[string]any{"sql": "SELECT 1"})
	if err != nil {
		t.Fatal(err)
	}
	if !res.IsError || !strings.Contains(res.Content[0].(*mcp.TextContent).Text, "not configured") {
		t.Fatalf("want a not-configured refusal, got %+v", res)
	}
	if api.count() != 0 {
		t.Fatalf("the API was called %d times, want 0", api.count())
	}
}

// open_lake_query engine "datafusion" runs on rust-flight and reports the engine.
func TestOpenLakeQueryOnDataFusion(t *testing.T) {
	api, flight := newStubAPI(t), newStubAPI(t)
	flight.route("/query", 200, flightBody)
	cs := sessionWithFlight(t, api, flight)
	res, err := call(t, cs, "open_lake_query", map[string]any{"sql": "SELECT 1", "engine": "DataFusion"})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	if flight.count() != 1 || api.calls("/query/sql") != 0 {
		t.Fatalf("flight calls %d, api /query/sql calls %d", flight.count(), api.calls("/query/sql"))
	}
	var out struct {
		Engine string         `json:"engine"`
		Result map[string]any `json:"result"`
	}
	structuredOf(t, res, &out)
	if out.Engine != "datafusion" || out.Result["row_count"] != float64(2) {
		t.Fatalf("structured = %+v", out)
	}
}

func TestOpenLakeQueryDefaultsToDuckDBAndReportsIt(t *testing.T) {
	api, flight := newStubAPI(t), newStubAPI(t)
	api.route("/query/sql", 200, queryBody)
	cs := sessionWithFlight(t, api, flight)
	res, err := call(t, cs, "open_lake_query", map[string]any{"sql": "SELECT 1"})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	var out struct {
		Engine string `json:"engine"`
	}
	structuredOf(t, res, &out)
	if out.Engine != "duckdb" || flight.count() != 0 {
		t.Fatalf("engine %q, flight calls %d", out.Engine, flight.count())
	}
}

func TestOpenLakeQueryRefusesUnknownEngine(t *testing.T) {
	api, flight := newStubAPI(t), newStubAPI(t)
	cs := sessionWithFlight(t, api, flight)
	res, err := call(t, cs, "open_lake_query", map[string]any{"sql": "SELECT 1", "engine": "spark"})
	if err != nil {
		t.Fatal(err)
	}
	if !res.IsError || api.count()+flight.count() != 0 {
		t.Fatalf("want a refusal without upstream calls, got %+v", res)
	}
}

func TestFlightErrorAsDetailLeavesOtherBodiesAlone(t *testing.T) {
	for _, body := range []string{`{"detail":"x"}`, `not json`, `{"error":true}`} {
		resp := flightErrorAsDetail(proxyResp(400, body))
		if string(resp.Body) != body {
			t.Fatalf("%s rewritten to %s", body, resp.Body)
		}
	}
	if got := flightErrorAsDetail(proxyResp(200, `{"error":"ok"}`)); string(got.Body) != `{"error":"ok"}` {
		t.Fatalf("2xx body rewritten: %s", got.Body)
	}
	var detail map[string]string
	if err := json.Unmarshal(flightErrorAsDetail(proxyResp(400, `{"error":"bad"}`)).Body, &detail); err != nil || detail["detail"] != "bad" {
		t.Fatalf("detail = %v %v", detail, err)
	}
}

// CAT-259: a saturated rust-flight pod answers 429 with a retry hint; the tool
// surfaces it as a structured, retryable error rather than a generic failure.
func TestQuerySQLDataFusionBusyIsStructuredAndRetryable(t *testing.T) {
	api, flight := newStubAPI(t), newStubAPI(t)
	flight.route("/query", 429, `{"error":"DataFusion engine is busy; retry in 1s"}`)
	cs := sessionWithFlight(t, api, flight)
	res, err := call(t, cs, "query_sql_datafusion", map[string]any{"sql": "SELECT 1"})
	if err != nil {
		t.Fatal(err)
	}
	if !res.IsError {
		t.Fatalf("want isError, got %+v", res)
	}
	var out struct {
		StatusCode int    `json:"status_code"`
		Detail     string `json:"detail"`
	}
	structuredOf(t, res, &out)
	if out.StatusCode != 429 || out.Detail != "DataFusion engine is busy; retry in 1s" {
		t.Fatalf("structured = %+v", out)
	}
}
