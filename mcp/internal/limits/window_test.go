package limits

import (
	"fmt"
	"sync"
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

// The principal map is an LRU: the least recently seen principal is the one
// evicted, so a principal that keeps calling keeps its window.
func TestWindowLimiterEvictsTheLeastRecentlySeen(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	wl := NewWindowLimiter(1, time.Minute, 3, c.Now)
	for _, p := range []string{"p0", "p1", "p2"} {
		wl.Allow(p)
		c.Add(time.Millisecond)
	}
	wl.Allow("p0") // refused, but seen: p1 is now the least recent
	wl.Allow("p3")
	if wl.Len() != 3 {
		t.Fatalf("Len = %d, want 3", wl.Len())
	}
	if ok, _ := wl.Allow("p0"); ok {
		t.Fatal("p0 was evicted although it was seen recently")
	}
	if ok, _ := wl.Allow("p1"); !ok {
		t.Fatal("p1, the least recently seen, was not evicted")
	}
}

// Timestamps are taken under the lock, so concurrent calls record them in
// order and the window's oldest entry really is the first.
func TestWindowLimiterRecordsInOrderUnderConcurrency(t *testing.T) {
	var mu sync.Mutex
	tick := time.Unix(1_700_000_000, 0)
	now := func() time.Time {
		mu.Lock()
		defer mu.Unlock()
		tick = tick.Add(time.Microsecond)
		return tick
	}
	wl := NewWindowLimiter(10_000, time.Hour, 10, now)
	var wg sync.WaitGroup
	for range 8 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for range 200 {
				wl.Allow("a")
			}
		}()
	}
	wg.Wait()
	hits := wl.hitsOf("a")
	if len(hits) != 1600 {
		t.Fatalf("%d hits recorded, want 1600", len(hits))
	}
	for i := 1; i < len(hits); i++ {
		if hits[i].Before(hits[i-1]) {
			t.Fatalf("hit %d (%v) is older than hit %d (%v)", i, hits[i], i-1, hits[i-1])
		}
	}
}
