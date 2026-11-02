// Package limits holds the per-pod limits this server enforces itself
// (spec M16). They are per pod by design: a shared limiter would need Valkey,
// which D-12 keeps out of this layer, so two replicas allow twice the rate.
package limits

import (
	"sync"
	"time"

	"golang.org/x/time/rate"
)

// idleAfter is how long a principal's bucket survives without traffic.
const idleAfter = 10 * time.Minute

// RateLimiter is a token bucket per principal (sub).
type RateLimiter struct {
	mu      sync.Mutex
	rps     rate.Limit
	burst   int
	max     int
	now     func() time.Time
	buckets map[string]*bucket
}

type bucket struct {
	limiter  *rate.Limiter
	lastSeen time.Time
}

// NewRateLimiter allows rps requests per second with the given burst, per
// principal, tracking at most maxPrincipals buckets.
func NewRateLimiter(rps float64, burst, maxPrincipals int, now func() time.Time) *RateLimiter {
	return &RateLimiter{rps: rate.Limit(rps), burst: burst, max: max(maxPrincipals, 1), now: now, buckets: make(map[string]*bucket)}
}

// Allow spends one token for sub. When refused it reports how long until
// the next token (for Retry-After).
func (l *RateLimiter) Allow(sub string) (bool, time.Duration) {
	now := l.now()
	l.mu.Lock()
	defer l.mu.Unlock()
	b, ok := l.buckets[sub]
	if !ok {
		if len(l.buckets) >= l.max {
			l.evictLocked(now)
		}
		b = &bucket{limiter: rate.NewLimiter(l.rps, l.burst)}
		l.buckets[sub] = b
	}
	b.lastSeen = now
	r := b.limiter.ReserveN(now, 1)
	if delay := r.DelayFrom(now); delay > 0 {
		r.CancelAt(now)
		return false, delay
	}
	return true, 0
}

// evictLocked drops idle buckets, then the least recently seen, until one fits.
func (l *RateLimiter) evictLocked(now time.Time) {
	for sub, b := range l.buckets {
		if now.Sub(b.lastSeen) > idleAfter {
			delete(l.buckets, sub)
		}
	}
	for len(l.buckets) >= l.max {
		var oldest string
		var seen time.Time
		for sub, b := range l.buckets {
			if oldest == "" || b.lastSeen.Before(seen) {
				oldest, seen = sub, b.lastSeen
			}
		}
		delete(l.buckets, oldest)
	}
}

// Len reports the tracked principals (tests, metrics).
func (l *RateLimiter) Len() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return len(l.buckets)
}
