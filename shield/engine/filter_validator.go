package engine

import (
	"fmt"
	"strings"
)

const maxFilterExpressionLength = 4000

// blockedKeywords are SQL keywords that should never appear in a filter expression.
var blockedKeywords = []string{
	"DROP", "CREATE", "ALTER", "DELETE", "INSERT", "UPDATE",
	"EXEC", "EXECUTE", "GRANT", "REVOKE",
}

// ValidateFilterExpression checks that a filter expression is safe for use
// as a WHERE clause. Returns an error message if invalid, or empty string if valid.
func ValidateFilterExpression(expr string) string {
	trimmed := strings.TrimSpace(expr)

	if trimmed == "" {
		return "filter_expression is required for row_filter policies"
	}

	if len(trimmed) > maxFilterExpressionLength {
		return fmt.Sprintf("filter_expression exceeds maximum length of %d characters", maxFilterExpressionLength)
	}

	// Block semicolons (statement separators).
	if strings.Contains(trimmed, ";") {
		return "filter_expression must not contain semicolons"
	}

	// Block SQL comments.
	if strings.Contains(trimmed, "--") || strings.Contains(trimmed, "/*") {
		return "filter_expression must not contain SQL comments"
	}

	// Block dangerous keywords (case-insensitive word boundary check).
	upper := strings.ToUpper(trimmed)
	for _, kw := range blockedKeywords {
		// Check for the keyword as a standalone word by looking for it
		// surrounded by non-alphanumeric characters (or at string boundaries).
		if containsWord(upper, kw) {
			return fmt.Sprintf("filter_expression must not contain %s statements", kw)
		}
	}

	return ""
}

// containsWord checks if the uppercase string contains the keyword as a
// standalone word (not as part of another identifier).
func containsWord(upper, keyword string) bool {
	idx := 0
	for {
		pos := strings.Index(upper[idx:], keyword)
		if pos < 0 {
			return false
		}
		absPos := idx + pos

		// Check character before keyword.
		if absPos > 0 {
			prev := upper[absPos-1]
			if isWordChar(prev) {
				idx = absPos + len(keyword)
				continue
			}
		}

		// Check character after keyword.
		endPos := absPos + len(keyword)
		if endPos < len(upper) {
			next := upper[endPos]
			if isWordChar(next) {
				idx = endPos
				continue
			}
		}

		return true
	}
}

func isWordChar(c byte) bool {
	return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_'
}
