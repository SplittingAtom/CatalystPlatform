package tools

import (
	"net/http"
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// typedTools carry a spec-owned outputSchema (spec M7).
var typedTools = map[string]bool{"describe_table": true}

// toolCase is one tool's happy path: arguments in, the exact upstream request out.
type toolCase struct {
	tool   string
	args   map[string]any
	method string
	path   string
	query  string // url.Values.Encode order (sorted keys)
	body   string // exact bytes; Python key order preserved
}

const eventLogSuffix = "QUALIFY ROW_NUMBER() OVER (PARTITION BY entry_id ORDER BY ingested_at) = 1 ORDER BY ts DESC LIMIT "

var toolCases = []toolCase{
	{tool: "ack_group", args: map[string]any{"stream": "events:catalog", "group": "g1", "entry_ids": []string{"1-0", "2-0"}},
		method: "POST", path: "/event-hub/streams/events:catalog/groups/g1/ack", body: `{"entry_ids":["1-0","2-0"]}`},
	{tool: "build_training_set", args: map[string]any{"name": "ds", "spine_sql": "SELECT id, ts FROM a.b.c", "timestamp_column": "ts",
		"views": []string{"v1", "v2"}, "output_namespace": "ml.train", "output_table": "t1"},
		method: "POST", path: "/features/training-datasets",
		body: `{"name":"ds","spine":{"type":"sql","sql":"SELECT id, ts FROM a.b.c","timestamp_column":"ts"},"feature_views":[{"view":"v1"},{"view":"v2"}],"output":{"type":"iceberg","namespace":"ml.train","table":"t1"}}`},
	{tool: "describe_table", args: map[string]any{"namespace": "baseball.mlb", "table_name": "batting"},
		method: "GET", path: "/tables/baseball.mlb/batting/schema"},
	{tool: "get_entity_features", args: map[string]any{"entity": "customer", "keys": map[string]any{"customer_id": 123}},
		method: "POST", path: "/features/entities/customer/context", body: `{"keys":{"customer_id":123}}`},
	{tool: "get_feature_view", args: map[string]any{"name": "churn_signals"},
		method: "GET", path: "/features/views/churn_signals", query: "include_freshness=true"},
	{tool: "get_training_dataset", args: map[string]any{"dataset_id": "5f0c"},
		method: "GET", path: "/features/training-datasets/5f0c"},
	{tool: "list_entities", method: "GET", path: "/features/entities"},
	{tool: "list_namespaces", method: "GET", path: "/namespaces"},
	{tool: "list_streams", method: "GET", path: "/event-hub/streams"},
	{tool: "list_tables", method: "GET", path: "/tables"},
	{tool: "poll_events", args: map[string]any{"stream": "events:all"},
		method: "GET", path: "/event-hub/streams/events:all/events", query: "cursor=0&limit=100"},
	{tool: "publish_message", args: map[string]any{"topic": "reports.daily", "data": map[string]any{"text": "hi"}},
		method: "POST", path: "/event-hub/publish",
		body: `{"stream":"agents:messages","event_type":"agent.message.posted","source":"mcp","subject_type":"topic","subject_identifier":"reports.daily","data":{"text":"hi"}}`},
	{tool: "query_event_log", method: "POST", path: "/query/sql",
		body: `{"sql":"SELECT * FROM catalyst.system.events ` + eventLogSuffix + `100","read_only":true}`},
	{tool: "query_sql", args: map[string]any{"sql": "CREATE TABLE a.b.c AS SELECT 1"},
		method: "POST", path: "/query/sql", body: `{"sql":"CREATE TABLE a.b.c AS SELECT 1"}`},
	{tool: "query_sql_readonly", args: map[string]any{"sql": "SELECT 1 WHERE 2 > 1"},
		method: "POST", path: "/query/sql", body: `{"sql":"SELECT 1 WHERE 2 > 1","read_only":true}`},
	{tool: "read_group", args: map[string]any{"stream": "agents:tasks", "group": "workers"},
		method: "POST", path: "/event-hub/streams/agents:tasks/groups/workers/read", query: "consumer=default&count=10"},
	{tool: "search_features", args: map[string]any{"text": "churn signals"},
		method: "GET", path: "/features/search", query: "q=churn+signals"},
	{tool: "subscribe_webhook", args: map[string]any{"streams": []string{"events:catalog"}, "webhook_url": "https://hooks.example/x"},
		method: "POST", path: "/event-hub/subscriptions",
		body: `{"delivery":"webhook","streams":["events:catalog"],"webhook_url":"https://hooks.example/x","filters":{}}`},
}

// TestEveryToolHappyPath checks CAT-220 ac-2 (happy half): every tool sends
// exactly the request the Python server sent and returns the REST body as
// structuredContent, with the caller's key normalized to X-API-Key.
func TestEveryToolHappyPath(t *testing.T) {
	if len(toolCases) != 18 {
		t.Fatalf("toolCases covers %d tools, want 18", len(toolCases))
	}
	api := newStubAPI(t)
	cs := session(t, api)
	for _, tc := range toolCases {
		t.Run(tc.tool, func(t *testing.T) {
			api.respond(http.StatusOK, `{"z":1,"a":[true]}`)
			res, err := call(t, cs, tc.tool, tc.args)
			if err != nil || res.IsError {
				t.Fatalf("call: %v %+v", err, res)
			}
			got := api.last(t)
			if got.Method != tc.method || got.Path != tc.path || got.Query != tc.query {
				t.Errorf("upstream = %s %s?%s, want %s %s?%s", got.Method, got.Path, got.Query, tc.method, tc.path, tc.query)
			}
			if got.Body != tc.body {
				t.Errorf("body =\n%s\nwant\n%s", got.Body, tc.body)
			}
			if got.APIKey != testKey {
				t.Errorf("X-API-Key = %q", got.APIKey)
			}
			if typedTools[tc.tool] {
				return // typed output is asserted in browse_test.go
			}
			if s := structuredJSON(t, res); s != canon(t, `{"z":1,"a":[true]}`) {
				t.Errorf("structuredContent = %s", s)
			}
		})
	}
}

// TestEveryToolSurfacesUpstreamErrors checks CAT-220 ac-2 (error half).
func TestEveryToolSurfacesUpstreamErrors(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	api.respond(http.StatusForbidden, `{"detail":"Permission denied"}`)
	for _, tc := range toolCases {
		t.Run(tc.tool, func(t *testing.T) {
			res, err := call(t, cs, tc.tool, tc.args)
			if err != nil {
				t.Fatalf("call: %v", err)
			}
			if typedTools[tc.tool] {
				// Typed tools: isError with the Python-shaped text and no
				// structuredContent (it would have to match the output schema).
				text := res.Content[0].(*mcp.TextContent).Text
				if !res.IsError || res.StructuredContent != nil || !strings.Contains(text, `"status_code": 403`) {
					t.Fatalf("typed error result = %+v %q", res, text)
				}
				return
			}
			if !res.IsError || structuredJSON(t, res) != canon(t, `{"status_code":403,"detail":"Permission denied"}`) {
				t.Fatalf("result = %+v %s", res, structuredJSON(t, res))
			}
		})
	}
}

// CAT-220 ac-3: subject_* globs and event_type pass through; empty ones are dropped.
func TestPollEventsForwardsGlobsAndLimit(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	_, err := call(t, cs, "poll_events", map[string]any{
		"stream": "events:all", "cursor": "1700-0", "limit": 1000, "event_type": "",
		"subject_catalog": "baseball", "subject_identifier": "reports.*", "subject_type": nil,
	})
	if err != nil {
		t.Fatal(err)
	}
	want := "cursor=1700-0&limit=1000&subject_catalog=baseball&subject_identifier=reports.%2A"
	if got := api.last(t).Query; got != want {
		t.Fatalf("query = %s, want %s", got, want)
	}
}

// The API itself enforces 1 <= limit <= 1000 for poll_events; the tool passes
// the value through unchanged exactly as the Python server did.
func TestPollEventsDoesNotRewriteLimit(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	if _, err := call(t, cs, "poll_events", map[string]any{"stream": "s", "limit": 20000}); err != nil {
		t.Fatal(err)
	}
	if got := api.last(t).Query; !strings.Contains(got, "limit=20000") {
		t.Fatalf("query = %s", got)
	}
}

// CAT-220 ac-3: query_event_log clamps limit to 1..10000 and keeps the predicate.
func TestQueryEventLogClampsAndInterpolates(t *testing.T) {
	cases := []struct {
		args map[string]any
		sql  string
	}{
		{map[string]any{"limit": 50000}, "SELECT * FROM catalyst.system.events " + eventLogSuffix + "10000"},
		{map[string]any{"limit": 0}, "SELECT * FROM catalyst.system.events " + eventLogSuffix + "1"},
		{map[string]any{"limit": -5}, "SELECT * FROM catalyst.system.events " + eventLogSuffix + "1"},
		{map[string]any{"where": "stream = 'events:catalog' AND ts > now() - INTERVAL 1 DAY", "limit": 10},
			"SELECT * FROM catalyst.system.events WHERE stream = 'events:catalog' AND ts > now() - INTERVAL 1 DAY " + eventLogSuffix + "10"},
		{map[string]any{"where": ""}, "SELECT * FROM catalyst.system.events " + eventLogSuffix + "100"},
	}
	for _, tc := range cases {
		if got := eventLogSQL(argsFrom(t, tc.args)); got != tc.sql {
			t.Errorf("eventLogSQL(%v) =\n%s\nwant\n%s", tc.args, got, tc.sql)
		}
	}
}

func TestReadOnlyToolsRefuseLocallyWithoutCallingUpstream(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	for tool, args := range map[string]map[string]any{
		"query_sql_readonly": {"sql": "DROP TABLE a.b.c"},
		"query_event_log":    {"where": "dropped_at IS NULL"}, // reaches the (fake) classifier
	} {
		res, err := call(t, cs, tool, args)
		if err != nil {
			t.Fatalf("%s: %v", tool, err)
		}
		want := `{"status_code":400,"detail":"only a single SELECT statement is allowed"}`
		if !res.IsError || structuredJSON(t, res) != canon(t, want) {
			t.Errorf("%s result = %s", tool, structuredJSON(t, res))
		}
	}
	if api.count() != 0 {
		t.Fatalf("upstream called %d times for refused SQL", api.count())
	}
}

func TestPathArgumentsThatChangeTheRouteAreInvalidParams(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	_, err := call(t, cs, "describe_table", map[string]any{"namespace": "a/../admin", "table_name": "t"})
	if err == nil || !strings.Contains(err.Error(), "identifier") {
		t.Fatalf("err = %v, want invalid params", err)
	}
	if api.count() != 0 {
		t.Fatalf("upstream called for an invalid identifier")
	}
}

func TestOptionalWebhookFieldsAndFilterOrder(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	_, err := call(t, cs, "subscribe_webhook", map[string]any{
		"streams": []string{"s"}, "webhook_url": "https://h/x", "event_types": []string{"a.b"},
		"webhook_secret": "shh", "filters": rawJSON(`{"subject_type":"table","subject_catalog":"baseball"}`),
	})
	if err != nil {
		t.Fatal(err)
	}
	want := `{"delivery":"webhook","streams":["s"],"webhook_url":"https://h/x","filters":{"subject_type":"table","subject_catalog":"baseball"},"event_types":["a.b"],"webhook_secret":"shh"}`
	if got := api.last(t).Body; got != want {
		t.Fatalf("body =\n%s\nwant\n%s", got, want)
	}
}

func TestFreeFormObjectsKeepKeyOrderAndBigIntegers(t *testing.T) {
	api := newStubAPI(t)
	cs := session(t, api)
	_, err := call(t, cs, "get_entity_features", map[string]any{
		"entity": "customer", "keys": rawJSON(`{"zone":"b","customer_id":12345678901234567890}`),
	})
	if err != nil {
		t.Fatal(err)
	}
	if got := api.last(t).Body; got != `{"keys":{"zone":"b","customer_id":12345678901234567890}}` {
		t.Fatalf("body = %s", got)
	}
}
