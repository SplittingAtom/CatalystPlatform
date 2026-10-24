package limits

import (
	"sync"
	"time"
)

// WindowLimiter is a sliding-window log per principal: at most limit calls
// in any window. Unlike the token bucket it has no burst on top of the
// limit, which suits a small budget such as 10 mutations a minute. Its
// configuration is fixed at construction; refused calls are not recorded.
type WindowLimiter struct {
	mu     sync.Mutex
	limit  int
	window time.Duration
	max    int
	now    func() time.Time
	hits   map[string][]time.Time // oldest first, at most limit entries
}

// defaultWindow replaces a non-positive window.
const defaultWindow = time.Minute

// NewWindowLimiter allows limit calls per window per principal, tracking at
// most maxPrincipals principals. limit and maxPrincipals are clamped to at
// least 1 and a non-positive window means one minute.
func NewWindowLimiter(limit int, window time.Duration, maxPrincipals int, now func() time.Time) *WindowLimiter {
	if window <= 0 {
		window = defaultWindow
	}
	return &WindowLimiter{limit: max(limit, 1), window: window, max: max(maxPrincipals, 1), now: now,
		hits: make(map[string][]time.Time)}
}

// Allow records one call for sub when the window has room. When refused it
// reports how long until the oldest call leaves the window.
func (l *WindowLimiter) Allow(sub string) (bool, time.Duration) {
	now := l.now()
	l.mu.Lock()
	defer l.mu.Unlock()
	recent, tracked := l.hits[sub]
	recent = l.live(recent, now)
	if len(recent) >= l.limit {
		l.hits[sub] = recent
		return false, recent[0].Add(l.window).Sub(now)
	}
	if !tracked && len(l.hits) >= l.max {
		l.evictLocked(now)
	}
	l.hits[sub] = append(recent, now)
	return true, 0
}

// live returns the calls still inside the window ending at now, as a new
// slice (the stored one is never edited in place).
func (l *WindowLimiter) live(hits []time.Time, now time.Time) []time.Time {
	cutoff := now.Add(-l.window)
	out := make([]time.Time, 0, l.limit)
	for _, h := range hits {
		if h.After(cutoff) {
			out = append(out, h)
		}
	}
	return out
}

// evictLocked drops principals with no call in the window, then the least
// recently seen, until one more fits.
func (l *WindowLimiter) evictLocked(now time.Time) {
	for sub, hits := range l.hits {
		if len(l.live(hits, now)) == 0 {
			delete(l.hits, sub)
		}
	}
	for len(l.hits) >= l.max {
		var oldest string
		var seen time.Time
		for sub, hits := range l.hits {
			last := hits[len(hits)-1]
			if oldest == "" || last.Before(seen) {
				oldest, seen = sub, last
			}
		}
		delete(l.hits, oldest)
	}
}

// Len reports the tracked principals (tests, metrics).
func (l *WindowLimiter) Len() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return len(l.hits)
}
