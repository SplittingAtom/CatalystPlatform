package limits

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"
)

type clock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *clock) Now() time.Time { c.mu.Lock(); defer c.mu.Unlock(); return c.now }
func (c *clock) Add(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

// ac-2 (as read 2026-10-18): 10 req/s burst 50 — the 51st immediate request
// is refused with a retry delay; another principal is unaffected.
func TestRateLimiterBurstThenRefuse(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	rl := NewRateLimiter(10, 50, 1000, c.Now)
	for i := range 50 {
		if ok, _ := rl.Allow("alice"); !ok {
			t.Fatalf("request %d refused inside the burst", i+1)
		}
	}
	ok, retry := rl.Allow("alice")
	if ok || retry <= 0 || retry > time.Second {
		t.Fatalf("51st request ok=%v retry=%v, want refused with 0 < retry <= 1s", ok, retry)
	}
	if ok, _ := rl.Allow("bob"); !ok {
		t.Fatalf("another principal was limited")
	}
	c.Add(100 * time.Millisecond) // one token refills at 10/s
	if ok, _ := rl.Allow("alice"); !ok {
		t.Fatalf("not allowed after refill")
	}
}

func TestRateLimiterEvictsIdlePrincipals(t *testing.T) {
	c := &clock{now: time.Unix(1_700_000_000, 0)}
	rl := NewRateLimiter(10, 50, 3, c.Now)
	for _, p := range []string{"a", "b", "c"} {
		rl.Allow(p)
	}
	c.Add(idleAfter + time.Second)
	rl.Allow("d")
	if n := rl.Len(); n > 3 {
		t.Fatalf("limiter holds %d principals, bound 3", n)
	}
}

// ac-3 (owner decision): the 5th concurrent query waits for a slot, up to the
// wait limit, then fails with ErrTooManyQueries; other principals are free.
func TestQuerySlotsWaitThenFail(t *testing.T) {
	s := NewQuerySlots(4, 100*time.Millisecond)
	var releases []func()
	for range 4 {
		release, err := s.Acquire(context.Background(), "alice")
		if err != nil {
			t.Fatal(err)
		}
		releases = append(releases, release)
	}
	start := time.Now()
	if _, err := s.Acquire(context.Background(), "alice"); !errors.Is(err, ErrTooManyQueries) {
		t.Fatalf("5th acquire err = %v, want ErrTooManyQueries", err)
	}
	if waited := time.Since(start); waited < 90*time.Millisecond {
		t.Fatalf("5th acquire failed after %v, want it to wait ~100ms", waited)
	}
	if release, err := s.Acquire(context.Background(), "bob"); err != nil {
		t.Fatalf("other principal blocked: %v", err)
	} else {
		release()
	}
	// A freed slot lets the waiting 5th query in.
	done := make(chan error, 1)
	go func() {
		release, err := s.Acquire(context.Background(), "alice")
		if err == nil {
			release()
		}
		done <- err
	}()
	time.Sleep(20 * time.Millisecond)
	releases[0]()
	if err := <-done; err != nil {
		t.Fatalf("waiter not admitted after a release: %v", err)
	}
	for _, r := range releases[1:] {
		r()
	}
	if n := s.active(); n != 0 {
		t.Fatalf("%d principals still tracked after all releases", n)
	}
}

func TestQuerySlotsHonourCancellation(t *testing.T) {
	s := NewQuerySlots(1, time.Minute)
	release, _ := s.Acquire(context.Background(), "alice")
	defer release()
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := s.Acquire(ctx, "alice"); !errors.Is(err, context.Canceled) {
		t.Fatalf("err = %v, want context.Canceled", err)
	}
}

func TestReleaseIsIdempotent(t *testing.T) {
	s := NewQuerySlots(1, 10*time.Millisecond)
	release, _ := s.Acquire(context.Background(), "a")
	release()
	release()
	r2, err := s.Acquire(context.Background(), "a")
	if err != nil {
		t.Fatal(err)
	}
	r2()
	if _, err := s.Acquire(context.Background(), "a"); err != nil {
		t.Fatalf("double release corrupted the slot count: %v", err)
	}
}
