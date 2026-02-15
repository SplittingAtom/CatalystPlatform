package engine

import (
	"sync"
	"time"

	"github.com/catalyst/shield/models"
)

const maxMaskingCacheEntries = 10000

type maskingCacheEntry struct {
	directives []models.MaskingDirective
	expiresAt  time.Time
}

// MaskingCache is an LRU-like cache with TTL for masking directives.
// Separate from the access Cache to avoid polluting the access cache namespace.
type MaskingCache struct {
	mu      sync.RWMutex
	entries map[string]maskingCacheEntry
	ttl     time.Duration
}

// NewMaskingCache creates a masking cache with the given TTL in seconds.
func NewMaskingCache(ttlSeconds int) *MaskingCache {
	return &MaskingCache{
		entries: make(map[string]maskingCacheEntry),
		ttl:     time.Duration(ttlSeconds) * time.Second,
	}
}

// Get retrieves cached masking directives if they exist and have not expired.
func (c *MaskingCache) Get(key string) ([]models.MaskingDirective, bool) {
	c.mu.RLock()
	defer c.mu.RUnlock()

	entry, ok := c.entries[key]
	if !ok {
		return nil, false
	}
	if time.Now().After(entry.expiresAt) {
		return nil, false
	}
	return entry.directives, true
}

// Set stores masking directives in the cache.
func (c *MaskingCache) Set(key string, directives []models.MaskingDirective) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if len(c.entries) >= maxMaskingCacheEntries {
		c.purgeExpiredLocked()
	}
	if len(c.entries) >= maxMaskingCacheEntries {
		for k := range c.entries {
			delete(c.entries, k)
			break
		}
	}

	c.entries[key] = maskingCacheEntry{
		directives: directives,
		expiresAt:  time.Now().Add(c.ttl),
	}
}

// Invalidate clears all cached entries.
func (c *MaskingCache) Invalidate() {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.entries = make(map[string]maskingCacheEntry)
}

func (c *MaskingCache) purgeExpiredLocked() {
	now := time.Now()
	for k, v := range c.entries {
		if now.After(v.expiresAt) {
			delete(c.entries, k)
		}
	}
}
