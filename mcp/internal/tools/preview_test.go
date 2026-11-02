package tools

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/google/jsonschema-go/jsonschema"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/sqlguard"
)

// ac-1: the composed statement for every identifier shape.
func TestPreviewSQLGolden(t *testing.T) {
	ok := map[[3]string]string{
		{"mlb", "lahman", "batting"}:     "SELECT * FROM mlb.lahman.batting LIMIT 50",
		{"kaggle", "datasets", "iris_2"}: "SELECT * FROM kaggle.datasets.iris_2 LIMIT 50",
		{"sales", "raw", "select"}:       "SELECT * FROM sales.raw.select LIMIT 50", // reserved word: composed as-is, the API decides
	}
	for parts, want := range ok {
		got, err := previewSQL(parts[0], parts[1], parts[2], 50)
		if err != nil || got != want {
			t.Errorf("previewSQL(%v) = %q, %v; want %q", parts, got, err, want)
		}
	}
	refused := [][3]string{
		{"mlb", "lahman", `bat"ting`},               // embedded double quote
		{"mlb", "lahman", "bätting"},                // unicode
		{"mlb", "Lahman", "batting"},                // mixed case
		{"mlb", "lahman", "batting; DROP"},          // separator
		{"mlb", "lahman.x", "batting"},              // dot
		{"mlb", "lahman", "batting--"},              // comment
		{"", "lahman", "batting"},                   // empty
		{"mlb", "lahman", strings.Repeat("a", 256)}, // too long
	}
	for _, parts := range refused {
		if got, err := previewSQL(parts[0], parts[1], parts[2], 50); err == nil {
			t.Errorf("previewSQL(%q) = %q, want refusal", parts, got)
		}
	}
}

func TestPreviewLimitRule(t *testing.T) {
	cases := []struct {
		in      *int
		want    int
		refused bool
	}{
		{nil, 50, false}, {ptrInt(0), 50, false}, {ptrInt(1), 1, false}, {ptrInt(200), 200, false},
		{ptrInt(201), 200, false}, {ptrInt(100000), 200, false}, {ptrInt(-1), 0, true},
	}
	for _, tc := range cases {
		got, err := previewLimit(tc.in, 200)
		if tc.refused != (err != nil) || (!tc.refused && got != tc.want) {
			t.Errorf("previewLimit(%v) = %d, %v", deref(tc.in), got, err)
		}
	}
}

func ptrInt(v int) *int { return &v }

func deref(p *int) any {
	if p == nil {
		return nil
	}
	return *p
}

func TestComposedPreviewPassesTheClassifier(t *testing.T) {
	sql, _ := previewSQL("mlb", "lahman", "batting", 50)
	if err := sqlguard.RequireSingleSelect(sql); err != nil {
		t.Fatalf("classifier refused %q: %v", sql, err)
	}
}

const queryBody = `{"schema":[{"name":"player_id","type":"string"},{"name":"g","type":"int64"}],"data":{"player_id":["a","b"],"g":[1,2]},"row_count":2,"execution_time_ms":12.5}`

// ac-2 + ac-3: runs through the read-only path with the exact SQL, and the
// result validates against the outputSchema.
func TestPreviewRunsReadOnlyAndValidates(t *testing.T) {
	api := newStubAPI(t)
	api.route("/query/sql", 200, queryBody)
	cs := sessionWith(t, api, sqlguard.RequireSingleSelect)
	res, err := call(t, cs, "preview_table", map[string]any{"catalog": "mlb", "namespace": "lahman", "name": "batting", "limit": 2})
	if err != nil || res.IsError {
		t.Fatalf("%v %+v", err, res)
	}
	if body := api.last(t).Body; body != `{"sql":"SELECT * FROM mlb.lahman.batting LIMIT 2","read_only":true}` {
		t.Fatalf("upstream body = %s", body)
	}
	var schema *jsonschema.Schema
	for _, tool := range listTools(t) {
		if tool.Name == "preview_table" {
			raw, _ := json.Marshal(tool.OutputSchema)
			_ = json.Unmarshal(raw, &schema)
		}
	}
	resolved, err := schema.Resolve(nil)
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(res.StructuredContent)
	var v map[string]any
	_ = json.Unmarshal(raw, &v)
	if err := resolved.Validate(v); err != nil {
		t.Fatalf("structuredContent %s fails outputSchema: %v", raw, err)
	}
	if rc := v["row_count"].(float64); rc > 2 {
		t.Fatalf("row_count %v exceeds the limit", rc)
	}
	if _, ok := v["execution_time_ms"]; ok {
		t.Fatalf("undeclared field leaked into typed output: %s", raw)
	}
}

func TestPreviewRefusesBadArgumentsWithoutUpstream(t *testing.T) {
	api := newStubAPI(t)
	cs := sessionWith(t, api, sqlguard.RequireSingleSelect)
	for _, args := range []map[string]any{
		{"catalog": "mlb", "namespace": "lahman", "name": `x"y`},
		{"catalog": "mlb", "namespace": "lahman", "name": "batting", "limit": -3},
		{"catalog": "MLB", "namespace": "lahman", "name": "batting"},
	} {
		if _, err := call(t, cs, "preview_table", args); err == nil || !strings.Contains(err.Error(), "-32602") && !strings.Contains(err.Error(), "identifier") && !strings.Contains(err.Error(), "limit") {
			t.Errorf("args %v err = %v, want invalid params", args, err)
		}
	}
	if api.count() != 0 {
		t.Fatalf("upstream called %d times", api.count())
	}
}

func TestPreviewIsAQueryToolAndAppVisible(t *testing.T) {
	for _, tool := range listTools(t) {
		if tool.Name != "preview_table" {
			continue
		}
		if tool.Annotations == nil || !tool.Annotations.ReadOnlyHint {
			t.Fatalf("annotations = %+v", tool.Annotations)
		}
		ui, _ := tool.Meta["ui"].(map[string]any)
		if vis, _ := ui["visibility"].([]any); len(vis) != 2 {
			t.Fatalf("_meta = %v", tool.Meta)
		}
		return
	}
	t.Fatal("preview_table not registered")
}

// preview_table counts toward the per-principal query slots (spec M16).
func TestPreviewTakesAQuerySlot(t *testing.T) {
	release := make(chan struct{})
	api := newStubAPI(t)
	api.block = release
	cs := sessionWithSlots(t, api, limits.NewQuerySlots(1, 100*time.Millisecond))
	done := make(chan struct{})
	go func() { defer close(done); _, _ = call(t, cs, "query_sql", map[string]any{"sql": "SELECT 1"}) }()
	waitFor(t, func() bool { return api.inflight() == 1 })
	_, err := call(t, cs, "preview_table", map[string]any{"catalog": "mlb", "namespace": "lahman", "name": "batting"})
	if err == nil || !strings.Contains(err.Error(), "too_many_concurrent_queries") {
		t.Fatalf("preview with no free slot err = %v", err)
	}
	close(release)
	<-done
}

// CAT-229 review (LOW): a column longer than the limit is refused even when
// row_count understates it.
func TestPreviewRefusesColumnsLongerThanTheLimit(t *testing.T) {
	if _, err := previewOutput([]byte(`{"schema":[{"name":"a","type":"int"}],"data":{"a":[1,2,3]},"row_count":1}`), 2); err == nil {
		t.Fatal("3-row column accepted for limit 2")
	}
	if _, err := previewOutput([]byte(`{"schema":[{"name":"a","type":"int"}],"data":{"a":[1,2]},"row_count":2}`), 2); err != nil {
		t.Fatalf("valid result refused: %v", err)
	}
}
