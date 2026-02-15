package engine

import (
	"testing"
	"time"

	"github.com/catalyst/shield/models"
)

// ===========================================================================
// NewMaskingCache
// ===========================================================================

func TestNewMaskingCache(t *testing.T) {
	c := NewMaskingCache(60)

	if c.ttl != 60*time.Second {
		t.Errorf("expected TTL 60s, got %v", c.ttl)
	}
	if c.entries == nil {
		t.Fatal("expected non-nil entries map")
	}
}

// ===========================================================================
// Get / Set
// ===========================================================================

func TestMaskingCache_SetAndGet(t *testing.T) {
	c := NewMaskingCache(60)
	directives := []models.MaskingDirective{
		{Table: "c.n.t", Column: "email", Function: "redact", MatchedPolicy: "p-1"},
	}

	c.Set("key1", directives)
	result, ok := c.Get("key1")

	if !ok {
		t.Fatal("expected cache hit")
	}
	if len(result) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(result))
	}
	if result[0].Column != "email" {
		t.Errorf("expected column 'email', got %q", result[0].Column)
	}
}

func TestMaskingCache_GetMiss(t *testing.T) {
	c := NewMaskingCache(60)

	result, ok := c.Get("nonexistent")

	if ok {
		t.Fatal("expected cache miss")
	}
	if result != nil {
		t.Fatalf("expected nil result, got %v", result)
	}
}

func TestMaskingCache_GetExpired(t *testing.T) {
	c := NewMaskingCache(1) // 1 second TTL
	directives := []models.MaskingDirective{
		{Table: "c.n.t", Column: "email", Function: "redact", MatchedPolicy: "p-1"},
	}
	c.Set("key1", directives)

	// Manually expire the entry
	c.mu.Lock()
	entry := c.entries["key1"]
	entry.expiresAt = time.Now().Add(-1 * time.Second)
	c.entries["key1"] = entry
	c.mu.Unlock()

	_, ok := c.Get("key1")
	if ok {
		t.Fatal("expected cache miss for expired entry")
	}
}

func TestMaskingCache_SetOverwritesExisting(t *testing.T) {
	c := NewMaskingCache(60)
	c.Set("key1", []models.MaskingDirective{
		{Column: "email", Function: "redact"},
	})
	c.Set("key1", []models.MaskingDirective{
		{Column: "ssn", Function: "hash"},
	})

	result, ok := c.Get("key1")
	if !ok {
		t.Fatal("expected cache hit")
	}
	if len(result) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(result))
	}
	if result[0].Column != "ssn" {
		t.Errorf("expected overwritten column 'ssn', got %q", result[0].Column)
	}
}

func TestMaskingCache_SetNilDirectives(t *testing.T) {
	c := NewMaskingCache(60)
	c.Set("key1", nil)

	result, ok := c.Get("key1")
	if !ok {
		t.Fatal("expected cache hit for nil directives")
	}
	if result != nil {
		t.Fatalf("expected nil directives, got %v", result)
	}
}

func TestMaskingCache_MultipleDifferentKeys(t *testing.T) {
	c := NewMaskingCache(60)
	c.Set("key1", []models.MaskingDirective{{Column: "email"}})
	c.Set("key2", []models.MaskingDirective{{Column: "ssn"}})

	r1, ok1 := c.Get("key1")
	r2, ok2 := c.Get("key2")

	if !ok1 || !ok2 {
		t.Fatal("expected both cache hits")
	}
	if r1[0].Column != "email" {
		t.Errorf("key1: expected 'email', got %q", r1[0].Column)
	}
	if r2[0].Column != "ssn" {
		t.Errorf("key2: expected 'ssn', got %q", r2[0].Column)
	}
}

// ===========================================================================
// Invalidate
// ===========================================================================

func TestMaskingCache_Invalidate(t *testing.T) {
	c := NewMaskingCache(60)
	c.Set("key1", []models.MaskingDirective{{Column: "email"}})
	c.Set("key2", []models.MaskingDirective{{Column: "ssn"}})

	c.Invalidate()

	if _, ok := c.Get("key1"); ok {
		t.Error("expected cache miss after invalidation for key1")
	}
	if _, ok := c.Get("key2"); ok {
		t.Error("expected cache miss after invalidation for key2")
	}
}

func TestMaskingCache_InvalidateAllowsNewSets(t *testing.T) {
	c := NewMaskingCache(60)
	c.Set("key1", []models.MaskingDirective{{Column: "email"}})
	c.Invalidate()
	c.Set("key2", []models.MaskingDirective{{Column: "ssn"}})

	if _, ok := c.Get("key1"); ok {
		t.Error("expected key1 still missing after invalidation")
	}
	result, ok := c.Get("key2")
	if !ok {
		t.Fatal("expected cache hit for key2 set after invalidation")
	}
	if result[0].Column != "ssn" {
		t.Errorf("expected 'ssn', got %q", result[0].Column)
	}
}

// ===========================================================================
// Eviction (maxMaskingCacheEntries)
// ===========================================================================

func TestMaskingCache_EvictsWhenFull(t *testing.T) {
	c := NewMaskingCache(60)

	// Fill to max capacity
	for i := 0; i < maxMaskingCacheEntries; i++ {
		key := "key" + string(rune(i))
		c.Set(key, []models.MaskingDirective{{Column: "col"}})
	}

	// One more should trigger eviction, not panic
	c.Set("overflow", []models.MaskingDirective{{Column: "new"}})

	result, ok := c.Get("overflow")
	if !ok {
		t.Fatal("expected cache hit for 'overflow' key")
	}
	if result[0].Column != "new" {
		t.Errorf("expected 'new', got %q", result[0].Column)
	}
}

func TestMaskingCache_PurgeExpiredDuringEviction(t *testing.T) {
	c := NewMaskingCache(60)

	// Fill with expired entries
	c.mu.Lock()
	for i := 0; i < maxMaskingCacheEntries; i++ {
		key := "expired" + string(rune(i))
		c.entries[key] = maskingCacheEntry{
			directives: nil,
			expiresAt:  time.Now().Add(-1 * time.Second),
		}
	}
	c.mu.Unlock()

	// Set should purge expired entries first
	c.Set("fresh", []models.MaskingDirective{{Column: "col"}})

	result, ok := c.Get("fresh")
	if !ok {
		t.Fatal("expected cache hit for 'fresh' key after purge")
	}
	if result[0].Column != "col" {
		t.Errorf("expected 'col', got %q", result[0].Column)
	}

	// All expired entries should be purged
	c.mu.RLock()
	count := len(c.entries)
	c.mu.RUnlock()
	if count != 1 {
		t.Errorf("expected 1 entry after purge, got %d", count)
	}
}
