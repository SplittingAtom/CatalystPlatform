package engine

import (
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/catalyst/shield/models"
)

const maxCacheEntries = 10000

type cacheEntry struct {
	result    models.EvalResult
	expiresAt time.Time
}

// Cache is a simple LRU-like cache with TTL for evaluation results.
type Cache struct {
	mu      sync.RWMutex
	entries map[string]cacheEntry
	ttl     time.Duration
}

// NewCache creates a cache with the given TTL in seconds.
func NewCache(ttlSeconds int) *Cache {
	return &Cache{
		entries: make(map[string]cacheEntry),
		ttl:     time.Duration(ttlSeconds) * time.Second,
	}
}

// CacheKey builds a deterministic key from user, groups, and table identifier.
func CacheKey(userID string, groups []string, tableID string) string {
	sorted := make([]string, len(groups))
	copy(sorted, groups)
	sort.Strings(sorted)
	return userID + "|" + strings.Join(sorted, ",") + "|" + tableID
}

// Get retrieves a cached result if it exists and has not expired.
func (c *Cache) Get(key string) (models.EvalResult, bool) {
	c.mu.RLock()
	defer c.mu.RUnlock()

	entry, ok := c.entries[key]
	if !ok {
		return models.EvalResult{}, false
	}
	if time.Now().After(entry.expiresAt) {
		return models.EvalResult{}, false
	}
	return entry.result, true
}

// Set stores a result in the cache. If the cache exceeds maxCacheEntries,
// expired entries are purged first.
func (c *Cache) Set(key string, result models.EvalResult) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if len(c.entries) >= maxCacheEntries {
		c.purgeExpiredLocked()
	}
	// If still at capacity after purge, drop a random entry.
	if len(c.entries) >= maxCacheEntries {
		for k := range c.entries {
			delete(c.entries, k)
			break
		}
	}

	c.entries[key] = cacheEntry{
		result:    result,
		expiresAt: time.Now().Add(c.ttl),
	}
}

// Invalidate clears all cached entries.
func (c *Cache) Invalidate() {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.entries = make(map[string]cacheEntry)
}

func (c *Cache) purgeExpiredLocked() {
	now := time.Now()
	for k, v := range c.entries {
		if now.After(v.expiresAt) {
			delete(c.entries, k)
		}
	}
}
