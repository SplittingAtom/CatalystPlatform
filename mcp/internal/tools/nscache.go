package tools

import (
	"sync"
	"time"
)

// NamespacesCacheTTL is how long one caller's GET /namespaces result is
// reused (spec M10: opening the Explorer and expanding a catalog cost one call).
const NamespacesCacheTTL = 30 * time.Second

// namespacesCacheMax bounds the number of callers tracked.
const namespacesCacheMax = 1000

// namespacesCache holds GET /namespaces per credential hash (never the
// credential): two principals never share an entry, since what they may see differs.
type namespacesCache struct {
	mu      sync.Mutex
	now     func() time.Time
	entries map[string]nsEntry
}

type nsEntry struct {
	names   []string
	expires time.Time
}

func newNamespacesCache(now func() time.Time) *namespacesCache {
	return &namespacesCache{now: now, entries: map[string]nsEntry{}}
}

func (c *namespacesCache) get(key string) ([]string, bool) {
	if key == "" {
		return nil, false
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.entries[key]
	if !ok || !c.now().Before(e.expires) {
		delete(c.entries, key)
		return nil, false
	}
	return e.names, true
}

func (c *namespacesCache) put(key string, names []string) {
	if key == "" {
		return
	}
	now := c.now()
	c.mu.Lock()
	defer c.mu.Unlock()
	if len(c.entries) >= namespacesCacheMax {
		c.evictLocked(now)
	}
	c.entries[key] = nsEntry{names: names, expires: now.Add(NamespacesCacheTTL)}
}

// evictLocked drops expired entries, then the soonest-expiring, until one fits.
func (c *namespacesCache) evictLocked(now time.Time) {
	for k, e := range c.entries {
		if !now.Before(e.expires) {
			delete(c.entries, k)
		}
	}
	for len(c.entries) >= namespacesCacheMax {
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
