package tools

import (
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"go.yaml.in/yaml/v3"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/limits"
	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/sqlguard"
)

// goRejects returns every SQL the shared corpus says the Go classifier refuses.
func goRejects(t *testing.T) []string {
	t.Helper()
	raw, err := os.ReadFile("../../../tests/sql_guard_corpus.yaml")
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Cases []struct {
			SQL    string `yaml:"sql"`
			Python string `yaml:"python"`
			Go     string `yaml:"go"`
		} `yaml:"cases"`
	}
	if err := yaml.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, c := range doc.Cases {
		verdict := c.Go
		if verdict == "" {
			verdict = c.Python
		}
		if verdict == "reject" {
			out = append(out, c.SQL)
		}
	}
	if len(out) == 0 {
		t.Fatal("no reject cases")
	}
	return out
}

// CAT-221 ac-2: every corpus reject is refused before any upstream call.
func TestEveryCorpusRejectStopsBeforeUpstream(t *testing.T) {
	api := newStubAPI(t)
	cs := sessionWith(t, api, sqlguard.RequireSingleSelect)
	for _, sql := range goRejects(t) {
		res, err := call(t, cs, "query_sql_readonly", map[string]any{"sql": sql})
		if err != nil {
			t.Fatalf("%q: %v", sql, err)
		}
		if !res.IsError || !strings.Contains(structuredJSON(t, res), `"status_code":400`) {
			t.Errorf("%q not refused: %s", sql, structuredJSON(t, res))
		}
	}
	if n := api.count(); n != 0 {
		t.Fatalf("upstream recorded %d requests for refused SQL, want 0", n)
	}
}

// CAT-221 ac-3 and the 2026-10-18 owner decision on comments in where.
func TestQueryEventLogWhereCannotSmuggle(t *testing.T) {
	api := newStubAPI(t)
	cs := sessionWith(t, api, sqlguard.RequireSingleSelect)
	for where, detail := range map[string]string{
		"1=1; DROP TABLE x": "where must not contain SQL comments or ';'",
		"1=1 --":            "where must not contain SQL comments or ';'",
		"1=1 /* x */":       "where must not contain SQL comments or ';'",
		"x = 'open":         "where could not be classified",
	} {
		res, err := call(t, cs, "query_event_log", map[string]any{"where": where})
		if err != nil {
			t.Fatalf("%q: %v", where, err)
		}
		want := canon(t, `{"status_code":400,"detail":"`+detail+`"}`)
		if !res.IsError || structuredJSON(t, res) != want {
			t.Errorf("where %q -> %s, want %s", where, structuredJSON(t, res), want)
		}
	}
	if n := api.count(); n != 0 {
		t.Fatalf("upstream recorded %d requests, want 0", n)
	}

	res, err := call(t, cs, "query_event_log", map[string]any{"where": "stream = 'events:catalog' AND note = 'a--b'"})
	if err != nil || res.IsError {
		t.Fatalf("legitimate where refused: %v %s", err, structuredJSON(t, res))
	}
	if api.count() != 1 {
		t.Fatalf("legitimate where did not reach upstream")
	}
}

func TestReadOnlyAcceptsPassThroughWithReadOnlyFlag(t *testing.T) {
	api := newStubAPI(t)
	cs := sessionWith(t, api, sqlguard.RequireSingleSelect)
	res, err := call(t, cs, "query_sql_readonly", map[string]any{"sql": "-- why\nSELECT * FROM mlb.lahman.batting LIMIT 5"})
	if err != nil || res.IsError {
		t.Fatalf("accepted SQL refused: %v %s", err, structuredJSON(t, res))
	}
	if body := api.last(t).Body; !strings.HasSuffix(body, `"read_only":true}`) {
		t.Fatalf("body = %s", body)
	}
}

// CAT-225 ac-3 (owner decision): a principal's 5th concurrent query waits for
// a slot, then fails with -32013; non-query tools are never held back.
func TestQueryToolsSharePerPrincipalSlots(t *testing.T) {
	release := make(chan struct{})
	api := newStubAPI(t)
	api.block = release
	slots := limits.NewQuerySlots(2, 150*time.Millisecond)
	cs := sessionWithSlots(t, api, slots)

	var wg sync.WaitGroup
	for range 2 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			_, _ = call(t, cs, "query_sql", map[string]any{"sql": "SELECT 1"})
		}()
	}
	waitFor(t, func() bool { return api.inflight() == 2 })

	start := time.Now()
	_, err := call(t, cs, "query_sql_readonly", map[string]any{"sql": "SELECT 2"})
	if err == nil || !strings.Contains(err.Error(), "too_many_concurrent_queries") {
		t.Fatalf("3rd concurrent query err = %v, want too_many_concurrent_queries", err)
	}
	if waited := time.Since(start); waited < 140*time.Millisecond {
		t.Fatalf("refused after %v, want it to wait for a slot first", waited)
	}

	api.unblockPath("/namespaces")
	if res, err := call(t, cs, "list_namespaces", nil); err != nil || res.IsError {
		t.Fatalf("non-query tool held back: %v %+v", err, res)
	}
	close(release)
	wg.Wait()
}

// CAT-225 review (LOW): with slots enabled, a call without the gate's
// principal stamp fails closed instead of sharing an anonymous bucket.
func TestQueryToolWithoutPrincipalFailsClosed(t *testing.T) {
	api := newStubAPI(t)
	cs := sessionWithDepsAndPrincipal(t, api, fakeCheckSelect, limits.NewQuerySlots(4, time.Second), "")
	if _, err := call(t, cs, "query_sql", map[string]any{"sql": "SELECT 1"}); err == nil {
		t.Fatal("query ran without a principal")
	}
	if api.count() != 0 {
		t.Fatalf("upstream called %d times", api.count())
	}
}
