package limits

import (
	"container/list"
	"sync"
	"time"
)

// WindowLimiter is a sliding-window log per principal: at most limit calls
// in any window. Unlike the token bucket it has no burst on top of the
// limit, which suits a small budget such as 10 mutations a minute. Its
// configuration is fixed at construction; refused calls are not recorded.
//
// Principals live in an LRU of at most maxPrincipals entries, so adding one
// to a full map evicts in O(1) instead of scanning it.
type WindowLimiter struct {
	mu     sync.Mutex
	limit  int
	window time.Duration
	max    int
	now    func() time.Time
	order  *list.List               // of *windowEntry, most recently seen first
	index  map[string]*list.Element // sub -> its element in order
}

// windowEntry is one principal's calls in the window, oldest first. An entry
// is replaced, never edited in place.
type windowEntry struct {
	sub  string
	hits []time.Time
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
		order: list.New(), index: make(map[string]*list.Element)}
}

// Allow records one call for sub when the window has room. When refused it
// reports how long until the oldest call leaves the window. The clock is
// read under the lock, so concurrent calls are recorded in order.
func (l *WindowLimiter) Allow(sub string) (bool, time.Duration) {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	el, tracked := l.index[sub]
	var recent []time.Time
	if tracked {
		recent = l.live(el.Value.(*windowEntry).hits, now)
	}
	allowed := len(recent) < l.limit
	if allowed {
		recent = append(recent, now)
	}
	l.storeLocked(sub, el, recent)
	if !allowed {
		return false, recent[0].Add(l.window).Sub(now)
	}
	return true, 0
}

// storeLocked saves sub's window as the most recently seen entry, evicting
// the least recently seen principal when a new one does not fit.
func (l *WindowLimiter) storeLocked(sub string, el *list.Element, hits []time.Time) {
	entry := &windowEntry{sub: sub, hits: hits}
	if el != nil {
		el.Value = entry
		l.order.MoveToFront(el)
		return
	}
	for l.order.Len() >= l.max {
		oldest := l.order.Back()
		delete(l.index, oldest.Value.(*windowEntry).sub)
		l.order.Remove(oldest)
	}
	l.index[sub] = l.order.PushFront(entry)
}

// live returns the calls still inside the window ending at now, as a new
// slice (the stored one is never edited in place).
func (l *WindowLimiter) live(hits []time.Time, now time.Time) []time.Time {
	cutoff := now.Add(-l.window)
	out := make([]time.Time, 0, min(len(hits)+1, l.limit))
	for _, h := range hits {
		if h.After(cutoff) {
			out = append(out, h)
		}
	}
	return out
}

// Len reports the tracked principals (tests, metrics).
func (l *WindowLimiter) Len() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.order.Len()
}

// hitsOf is a copy of sub's recorded calls (tests).
func (l *WindowLimiter) hitsOf(sub string) []time.Time {
	l.mu.Lock()
	defer l.mu.Unlock()
	el, ok := l.index[sub]
	if !ok {
		return nil
	}
	return append([]time.Time(nil), el.Value.(*windowEntry).hits...)
}
