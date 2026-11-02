package sqlguard

import (
	"errors"
	"os"
	"testing"

	"go.yaml.in/yaml/v3"
)

// corpusCase mirrors one entry of tests/sql_guard_corpus.yaml, which
// tests/unit/test_sql_guard.py reads too.
type corpusCase struct {
	SQL    string `yaml:"sql"`
	Python string `yaml:"python"`
	Go     string `yaml:"go"`
	Why    string `yaml:"why"`
}

func (c corpusCase) goVerdict() string {
	if c.Go != "" {
		return c.Go
	}
	return c.Python
}

func loadCorpus(t *testing.T) []corpusCase {
	t.Helper()
	raw, err := os.ReadFile("../../../tests/sql_guard_corpus.yaml")
	if err != nil {
		t.Fatalf("read shared corpus: %v", err)
	}
	var doc struct {
		Cases []corpusCase `yaml:"cases"`
	}
	if err := yaml.Unmarshal(raw, &doc); err != nil {
		t.Fatalf("decode corpus: %v", err)
	}
	if len(doc.Cases) == 0 {
		t.Fatalf("empty corpus")
	}
	return doc.Cases
}

// The Go classifier may be stricter than DuckDB's, never looser.
func TestCorpusNeverLooserThanPython(t *testing.T) {
	for _, c := range loadCorpus(t) {
		if c.Python == "reject" && c.goVerdict() != "reject" {
			t.Errorf("corpus lets Go accept what Python rejects: %q", c.SQL)
		}
		if c.Go != "" && c.Why == "" {
			t.Errorf("go override without why: %q", c.SQL)
		}
	}
}

func TestCorpus(t *testing.T) {
	for _, c := range loadCorpus(t) {
		t.Run(c.SQL, func(t *testing.T) {
			err := RequireSingleSelect(c.SQL)
			switch c.goVerdict() {
			case "accept":
				if err != nil {
					t.Fatalf("rejected: %v", err)
				}
			case "reject":
				if err == nil {
					t.Fatalf("accepted")
				}
				if !errors.Is(err, ErrNotReadOnly) {
					t.Fatalf("error %v does not wrap ErrNotReadOnly", err)
				}
			default:
				t.Fatalf("bad verdict %q", c.goVerdict())
			}
		})
	}
}
