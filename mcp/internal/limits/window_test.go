package limits

import (
	"fmt"
	"testing"
	"time"
)

// The 11th mutation inside one minute is refused with the time until the
// oldest one leaves the window; another principal is unaffected.
func TestWindowLimiterRefusesTheEleventhInAMinute(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	wl := NewWindowLimiter(10, time.Minute, 100, c.Now)
	for i := range 10 {
		if ok, _ := wl.Allow("alice"); !ok {
			t.Fatalf("call %d refused inside the limit", i+1)
		}
		c.Add(time.Second)
	}
	ok, retry := wl.Allow("alice")
	if ok || retry != 50*time.Second {
		t.Fatalf("11th call ok=%v retry=%v, want refused with retry 50s", ok, retry)
	}
	if ok, _ := wl.Allow("bob"); !ok {
		t.Fatal("another principal was limited")
	}
	c.Add(49 * time.Second)
	if ok, _ := wl.Allow("alice"); ok {
		t.Fatal("allowed before the oldest call left the window")
	}
	c.Add(time.Second)
	if ok, _ := wl.Allow("alice"); !ok {
		t.Fatal("refused after the oldest call left the window")
	}
}

// A refused call does not count against the window (it is not a mutation).
func TestWindowLimiterRefusalsDoNotCount(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	wl := NewWindowLimiter(2, time.Minute, 100, c.Now)
	wl.Allow("a")
	wl.Allow("a")
	for range 20 {
		wl.Allow("a")
	}
	c.Add(time.Minute)
	for i := range 2 {
		if ok, _ := wl.Allow("a"); !ok {
			t.Fatalf("call %d refused after the window passed: refusals were counted", i+1)
		}
	}
}

// It is strictly a sliding window: no burst on top of the limit at a
// boundary, unlike a token bucket.
func TestWindowLimiterHasNoBoundaryBurst(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	wl := NewWindowLimiter(10, time.Minute, 100, c.Now)
	allowed := 0
	for range 120 { // one attempt every second for two minutes
		if ok, _ := wl.Allow("a"); ok {
			allowed++
		}
		c.Add(time.Second)
	}
	if allowed != 20 {
		t.Fatalf("allowed %d in two minutes, want exactly 20", allowed)
	}
}

func TestWindowLimiterBoundsPrincipals(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	wl := NewWindowLimiter(1, time.Minute, 3, c.Now)
	for i := range 10 {
		wl.Allow(fmt.Sprintf("p%d", i))
		c.Add(time.Millisecond)
	}
	if n := wl.Len(); n > 3 {
		t.Fatalf("limiter holds %d principals, bound 3", n)
	}
	// The most recent principal is still limited (it was not evicted).
	if ok, _ := wl.Allow("p9"); ok {
		t.Fatal("most recent principal was evicted")
	}
}

func TestWindowLimiterClampsItsConfiguration(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	wl := NewWindowLimiter(0, 0, 0, c.Now)
	if ok, _ := wl.Allow("a"); !ok {
		t.Fatal("limit 0 must clamp to 1 call per window")
	}
	if ok, _ := wl.Allow("a"); ok {
		t.Fatal("second call allowed with limit clamped to 1")
	}
}
