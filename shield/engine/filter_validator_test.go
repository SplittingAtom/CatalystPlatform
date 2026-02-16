package engine

import (
	"strings"
	"testing"
)

func TestValidateFilterExpression_ValidExpressions(t *testing.T) {
	valid := []string{
		"status = 'active'",
		"dept IN ('eng', 'ops')",
		"owner_id = ${user.id}",
		"team IN ${user.groups}",
		"created_at > '2024-01-01'",
		"(status = 'active' AND region = 'us') OR priority > 5",
		"email = ${user.email}",
	}

	for _, expr := range valid {
		if msg := ValidateFilterExpression(expr); msg != "" {
			t.Errorf("expected valid expression %q, got error: %s", expr, msg)
		}
	}
}

func TestValidateFilterExpression_Empty(t *testing.T) {
	msg := ValidateFilterExpression("")
	if msg == "" {
		t.Error("expected error for empty expression")
	}
}

func TestValidateFilterExpression_WhitespaceOnly(t *testing.T) {
	msg := ValidateFilterExpression("   ")
	if msg == "" {
		t.Error("expected error for whitespace-only expression")
	}
}

func TestValidateFilterExpression_TooLong(t *testing.T) {
	long := strings.Repeat("a", 4001)
	msg := ValidateFilterExpression(long)
	if msg == "" {
		t.Error("expected error for expression exceeding max length")
	}
	if !strings.Contains(msg, "maximum length") {
		t.Errorf("expected max length error, got: %s", msg)
	}
}

func TestValidateFilterExpression_BlockedKeywords(t *testing.T) {
	blocked := []struct {
		expr    string
		keyword string
	}{
		{"DROP TABLE users", "DROP"},
		{"CREATE TABLE foo", "CREATE"},
		{"ALTER TABLE foo ADD col int", "ALTER"},
		{"DELETE FROM users", "DELETE"},
		{"INSERT INTO users VALUES (1)", "INSERT"},
		{"UPDATE users SET name = 'x'", "UPDATE"},
		{"EXEC sp_whatever", "EXEC"},
		{"GRANT ALL ON users", "GRANT"},
		{"REVOKE ALL ON users", "REVOKE"},
	}

	for _, tc := range blocked {
		msg := ValidateFilterExpression(tc.expr)
		if msg == "" {
			t.Errorf("expected error for blocked keyword %q in: %s", tc.keyword, tc.expr)
		}
		if !strings.Contains(msg, tc.keyword) {
			t.Errorf("expected error mentioning %q, got: %s", tc.keyword, msg)
		}
	}
}

func TestValidateFilterExpression_BlockedKeywordsNotInIdentifiers(t *testing.T) {
	// Keywords that appear as part of identifiers should NOT be blocked.
	safe := []string{
		"updated_at > '2024-01-01'",
		"is_deleted = false",
		"inserted_by = 'admin'",
		"creation_date IS NOT NULL",
		"executor_name = 'test'",
		"drop_count > 0",
	}

	for _, expr := range safe {
		if msg := ValidateFilterExpression(expr); msg != "" {
			t.Errorf("expected valid expression %q (keyword in identifier), got error: %s", expr, msg)
		}
	}
}

func TestValidateFilterExpression_Semicolons(t *testing.T) {
	msg := ValidateFilterExpression("status = 'active'; DROP TABLE users")
	if msg == "" {
		t.Error("expected error for semicolons")
	}
	if !strings.Contains(msg, "semicolons") {
		t.Errorf("expected semicolons error, got: %s", msg)
	}
}

func TestValidateFilterExpression_SQLComments(t *testing.T) {
	tests := []string{
		"status = 'active' -- comment",
		"status = 'active' /* comment */",
	}
	for _, expr := range tests {
		msg := ValidateFilterExpression(expr)
		if msg == "" {
			t.Errorf("expected error for SQL comments in: %s", expr)
		}
		if !strings.Contains(msg, "comments") {
			t.Errorf("expected comments error, got: %s", msg)
		}
	}
}

func TestValidateFilterExpression_MaxLengthBoundary(t *testing.T) {
	exact := strings.Repeat("a", maxFilterExpressionLength)
	if msg := ValidateFilterExpression(exact); msg != "" {
		t.Errorf("expected valid at max length, got: %s", msg)
	}

	over := strings.Repeat("a", maxFilterExpressionLength+1)
	if msg := ValidateFilterExpression(over); msg == "" {
		t.Error("expected error at max+1 length")
	}
}
