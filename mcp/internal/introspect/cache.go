package introspect

import (
	"crypto/sha256"
	"encoding/hex"
	"sync"
	"time"
)

// Cache holds ACTIVE introspection results only (contract §5; owner decision
// 2026-10-18 over spec M14's inactive caching). Keys are the SHA-256 of the
// credential, never the credential. Entries live at most ttl and never past a
// JWT's exp; the size is bounded.
type Cache struct {
	mu      sync.Mutex
	ttl     time.Duration
	max     int
	now     func() time.Time
	entries map[string]cacheEntry
}

type cacheEntry struct {
	principal Principal
	expires   time.Time
}

// NewCache builds a Cache; now is time.Now outside tests.
func NewCache(ttl time.Duration, maxEntries int, now func() time.Time) *Cache {
	maxEntries = max(maxEntries, 1)
	return &Cache{ttl: ttl, max: maxEntries, now: now, entries: make(map[string]cacheEntry)}
}

func keyOf(secret string) string {
	sum := sha256.Sum256([]byte(secret))
	return hex.EncodeToString(sum[:])
}

// Get returns the cached principal for secret if it has not expired.
func (c *Cache) Get(secret string) (Principal, bool) {
	key := keyOf(secret)
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.entries[key]
	if !ok {
		return Principal{}, false
	}
	if !c.now().Before(e.expires) {
		delete(c.entries, key)
		return Principal{}, false
	}
	return e.principal, true
}

// Delete drops the entry for secret, if any.
func (c *Cache) Delete(secret string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	delete(c.entries, keyOf(secret))
}

// Put caches an active principal. tokenExpiry (zero for API keys) caps the TTL.
func (c *Cache) Put(secret string, p Principal, tokenExpiry time.Time) {
	now := c.now()
	expires := now.Add(c.ttl)
	if !tokenExpiry.IsZero() && tokenExpiry.Before(expires) {
		expires = tokenExpiry
	}
	if !now.Before(expires) {
		return
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if len(c.entries) >= c.max {
		c.evictLocked(now)
	}
	c.entries[keyOf(secret)] = cacheEntry{principal: p, expires: expires}
}

// evictLocked drops expired entries, then the soonest-expiring ones, until
// there is room for one more.
func (c *Cache) evictLocked(now time.Time) {
	for k, e := range c.entries {
		if !now.Before(e.expires) {
			delete(c.entries, k)
		}
	}
	for len(c.entries) >= c.max {
		var victim string
		var soonest time.Time
		for k, e := range c.entries {
			if victim == "" || e.expires.Before(soonest) {
				victim, soonest = k, e.expires
			}
		}
		delete(c.entries, victim)
	}
}

// Len reports the number of entries (tests, metrics).
func (c *Cache) Len() int {
	c.mu.Lock()
	defer c.mu.Unlock()
	return len(c.entries)
}

func (c *Cache) keysForTest() []string {
	c.mu.Lock()
	defer c.mu.Unlock()
	out := make([]string, 0, len(c.entries))
	for k := range c.entries {
		out = append(out, k)
	}
	return out
}
