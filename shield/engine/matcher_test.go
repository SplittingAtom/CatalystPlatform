package engine

import "testing"

func TestMatchPattern_WildcardMatchesAnything(t *testing.T) {
	cases := []string{"foo", "BAR", "hello_world", "", "some.dotted.value", "123"}
	for _, v := range cases {
		if !MatchPattern("*", v) {
			t.Errorf("wildcard should match %q", v)
		}
	}
}

func TestMatchPattern_ExactMatchCaseInsensitive(t *testing.T) {
	tests := []struct {
		pattern, value string
		want           bool
	}{
		{"sales", "sales", true},
		{"sales", "Sales", true},
		{"Sales", "sales", true},
		{"SALES", "sales", true},
		{"sales", "SALES", true},
		{"sales", "marketing", false},
		{"sales", "sales_raw", false},
		{"sales_raw", "sales", false},
	}
	for _, tt := range tests {
		got := MatchPattern(tt.pattern, tt.value)
		if got != tt.want {
			t.Errorf("MatchPattern(%q, %q) = %v, want %v", tt.pattern, tt.value, got, tt.want)
		}
	}
}

func TestMatchPattern_PrefixWildcard(t *testing.T) {
	tests := []struct {
		pattern, value string
		want           bool
	}{
		{"sales_*", "sales_raw", true},
		{"sales_*", "sales_cleaned", true},
		{"sales_*", "sales_", true},
		{"sales_*", "SALES_RAW", true},
		{"SALES_*", "sales_raw", true},
		{"sales_*", "sales", false},
		{"sales_*", "marketing_raw", false},
		{"pre*", "prefix", true},
		{"pre*", "PRE", true},
		{"pre*", "pr", false},
	}
	for _, tt := range tests {
		got := MatchPattern(tt.pattern, tt.value)
		if got != tt.want {
			t.Errorf("MatchPattern(%q, %q) = %v, want %v", tt.pattern, tt.value, got, tt.want)
		}
	}
}

func TestMatchPattern_EmptyStrings(t *testing.T) {
	tests := []struct {
		pattern, value string
		want           bool
	}{
		{"", "", true},       // exact match of empty
		{"", "foo", false},   // empty pattern doesn't match non-empty
		{"foo", "", false},   // non-empty pattern doesn't match empty
		{"*", "", true},      // wildcard matches empty
		{"*", "anything", true},
	}
	for _, tt := range tests {
		got := MatchPattern(tt.pattern, tt.value)
		if got != tt.want {
			t.Errorf("MatchPattern(%q, %q) = %v, want %v", tt.pattern, tt.value, got, tt.want)
		}
	}
}

func TestMatchPattern_OnlyAsteriskInMiddleIsLiteral(t *testing.T) {
	// An asterisk NOT at the end is treated as part of the literal string
	if MatchPattern("sa*es", "sales") {
		t.Error("asterisk in middle should not be wildcard")
	}
	if !MatchPattern("sa*es", "sa*es") {
		t.Error("asterisk in middle should match literally")
	}
}

func TestMatchPattern_MultipleAsterisks(t *testing.T) {
	// "a**" has suffix "*", so prefix is "a*" — match values starting with "a*"
	if !MatchPattern("a**", "a*thing") {
		t.Error("trailing * should still trigger prefix mode")
	}
	// "a*" prefix mode: matches anything starting with "a"
	if !MatchPattern("a*", "abc") {
		t.Error("a* should match abc")
	}
}

func TestMatchPattern_SpecialCharacters(t *testing.T) {
	tests := []struct {
		pattern, value string
		want           bool
	}{
		{"my-catalog", "my-catalog", true},
		{"my-catalog", "MY-CATALOG", true},
		{"my.namespace", "my.namespace", true},
		{"ns_*", "ns_with-dashes", true},
		{"ns_*", "ns_with.dots", true},
	}
	for _, tt := range tests {
		got := MatchPattern(tt.pattern, tt.value)
		if got != tt.want {
			t.Errorf("MatchPattern(%q, %q) = %v, want %v", tt.pattern, tt.value, got, tt.want)
		}
	}
}

func TestMatchPattern_TrailingAsteriskOnly(t *testing.T) {
	// Pattern "*" with just the asterisk — already covered but verify edge
	if !MatchPattern("*", "") {
		t.Error("* should match empty string")
	}
}

func TestMatchPattern_PrefixWildcardEmptyPrefix(t *testing.T) {
	// Pattern "*" is handled by the first check (p == "*"), not the prefix branch.
	// But let's confirm a pattern like "" + "*" = "*" works as wildcard.
	if !MatchPattern("*", "anything") {
		t.Error("* should match anything")
	}
}
