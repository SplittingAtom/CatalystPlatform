package sqlguard

import (
	"encoding/json"
	"os"
	"testing"
)

// TestDifferentialDump writes this classifier's verdicts for the inputs in
// $SQLGUARD_DIFF_IN to $SQLGUARD_DIFF_OUT so scripts/mcp/sqlguard_differential.py
// can compare them with core/sql_guard.py (DuckDB). Skipped otherwise.
func TestDifferentialDump(t *testing.T) {
	in, out := os.Getenv("SQLGUARD_DIFF_IN"), os.Getenv("SQLGUARD_DIFF_OUT")
	if in == "" || out == "" {
		t.Skip("set SQLGUARD_DIFF_IN and SQLGUARD_DIFF_OUT (see scripts/mcp/sqlguard_differential.py)")
	}
	raw, err := os.ReadFile(in)
	if err != nil {
		t.Fatal(err)
	}
	var inputs []string
	if err := json.Unmarshal(raw, &inputs); err != nil {
		t.Fatal(err)
	}
	verdicts := make(map[string]bool, len(inputs))
	for _, sql := range inputs {
		verdicts[sql] = RequireSingleSelect(sql) == nil
	}
	encoded, err := json.Marshal(verdicts)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(out, encoded, 0o600); err != nil {
		t.Fatal(err)
	}
}
