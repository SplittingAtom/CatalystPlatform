package sqlguard

import (
	"errors"
	"testing"
	"time"
)

func TestCheckPredicate(t *testing.T) {
	ok := []string{
		"stream = 'events:catalog' AND ts > now() - INTERVAL 1 DAY",
		"subject_identifier = 'a--b'",
		"x = '/* not a comment */'",
		`"weird;col" = 1`,
		"event_type IN ('a', 'b')",
	}
	for _, w := range ok {
		if err := CheckPredicate(w); err != nil {
			t.Errorf("CheckPredicate(%q) = %v, want nil", w, err)
		}
	}
	bad := []string{
		"1=1 --",
		"1=1 -- QUALIFY",
		"1=1 /* x */",
		"1=1; DROP TABLE x",
		"x = 'unterminated",
		"x = $1",
	}
	for _, w := range bad {
		if err := CheckPredicate(w); err == nil || !errors.Is(err, ErrNotReadOnly) {
			t.Errorf("CheckPredicate(%q) = %v, want ErrNotReadOnly", w, err)
		}
	}
}

// Regression (found by FuzzRequireSingleSelect): a non-ASCII digit such as
// U+07C7 made the number branch advance zero bytes and loop forever.
func TestScannerAlwaysAdvancesOnUnicodeDigits(t *testing.T) {
	done := make(chan struct{})
	go func() {
		defer close(done)
		_ = RequireSingleSelect("\u07c7\x87\x87\x87\x87\xbe")
		_ = RequireSingleSelect("SELECT \u0663 FROM t") // ARABIC-INDIC DIGIT THREE
	}()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("scanner did not terminate")
	}
}
