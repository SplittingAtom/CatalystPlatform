package sqlguard

import (
	"os"
	"testing"

	"go.yaml.in/yaml/v3"
)

// FuzzRequireSingleSelect: never panics, is deterministic, and an accepted
// statement scans to exactly one non-empty statement. Seeded from the shared
// corpus; `go test -fuzz=FuzzRequireSingleSelect ./internal/sqlguard` runs it open-ended.
func FuzzRequireSingleSelect(f *testing.F) {
	raw, err := os.ReadFile("../../../tests/sql_guard_corpus.yaml")
	if err != nil {
		f.Fatal(err)
	}
	var doc struct {
		Cases []struct {
			SQL string `yaml:"sql"`
		} `yaml:"cases"`
	}
	if err := yaml.Unmarshal(raw, &doc); err != nil {
		f.Fatal(err)
	}
	for _, c := range doc.Cases {
		f.Add(c.SQL)
	}
	f.Fuzz(func(t *testing.T, sql string) {
		first := RequireSingleSelect(sql)
		if (first == nil) != (RequireSingleSelect(sql) == nil) {
			t.Fatalf("non-deterministic verdict for %q", sql)
		}
		if first != nil {
			return
		}
		tokens, err := scan(sql)
		if err != nil || len(splitStatements(tokens)) != 1 {
			t.Fatalf("accepted %q but it does not scan to one statement", sql)
		}
	})
}
