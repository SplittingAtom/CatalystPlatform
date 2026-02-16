package engine

import (
	"sync"
	"time"

	"github.com/catalyst/shield/models"
)

const maxRowFilterCacheEntries = 10000

type rowFilterCacheEntry struct {
	directives []models.RowFilterDirective
	expiresAt  time.Time
	lastAccess time.Time
}

// RowFilterCache is an LRU-like cache with TTL for row filter directives.
// Cache keys include user identity because variable substitution depends on
// the requesting user's attributes.
type RowFilterCache struct {
	mu      sync.RWMutex
	entries map[string]rowFilterCacheEntry
	ttl     time.Duration
}

// NewRowFilterCache creates a row filter cache with the given TTL in seconds.
func NewRowFilterCache(ttlSeconds int) *RowFilterCache {
	return &RowFilterCache{
		entries: make(map[string]rowFilterCacheEntry),
		ttl:     time.Duration(ttlSeconds) * time.Second,
	}
}

// Get retrieves cached row filter directives if they exist and have not expired.
func (c *RowFilterCache) Get(key string) ([]models.RowFilterDirective, bool) {
	c.mu.RLock()
	entry, ok := c.entries[key]
	c.mu.RUnlock()

	if !ok {
		return nil, false
	}

	if time.Now().After(entry.expiresAt) {
		c.mu.Lock()
		delete(c.entries, key)
		c.mu.Unlock()
		return nil, false
	}

	c.mu.Lock()
	entry.lastAccess = time.Now()
	c.entries[key] = entry
	c.mu.Unlock()

	return entry.directives, true
}

// Set stores row filter directives in the cache.
func (c *RowFilterCache) Set(key string, directives []models.RowFilterDirective) {
	c.mu.Lock()
	defer c.mu.Unlock()

	now := time.Now()

	if len(c.entries) >= maxRowFilterCacheEntries {
		c.purgeExpiredLocked()
	}
	if len(c.entries) >= maxRowFilterCacheEntries {
		var oldestKey string
		var oldestTime time.Time
		first := true
		for k, v := range c.entries {
			if first || v.lastAccess.Before(oldestTime) {
				oldestKey = k
				oldestTime = v.lastAccess
				first = false
			}
		}
		if oldestKey != "" {
			delete(c.entries, oldestKey)
		}
	}

	c.entries[key] = rowFilterCacheEntry{
		directives: directives,
		expiresAt:  now.Add(c.ttl),
		lastAccess: now,
	}
}

// Invalidate clears all cached entries.
func (c *RowFilterCache) Invalidate() {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.entries = make(map[string]rowFilterCacheEntry)
}

func (c *RowFilterCache) purgeExpiredLocked() {
	now := time.Now()
	for k, v := range c.entries {
		if now.After(v.expiresAt) {
			delete(c.entries, k)
		}
	}
}
