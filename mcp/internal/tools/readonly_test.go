package tools

import (
	"os"
	"strings"
	"testing"

	"go.yaml.in/yaml/v3"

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
