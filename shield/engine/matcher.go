package engine

import "strings"

// MatchPattern checks whether value matches the given pattern.
// Supported patterns:
//   - "*" matches everything
//   - "prefix_*" matches any value starting with "prefix_" (case-insensitive)
//   - otherwise exact match (case-insensitive)
func MatchPattern(pattern, value string) bool {
	p := strings.ToLower(pattern)
	v := strings.ToLower(value)

	if p == "*" {
		return true
	}

	if strings.HasSuffix(p, "*") {
		prefix := strings.TrimSuffix(p, "*")
		return strings.HasPrefix(v, prefix)
	}

	return p == v
}
