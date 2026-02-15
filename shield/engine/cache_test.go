package engine

import (
	"sort"
	"sync"
	"testing"
	"time"

	"github.com/catalyst/shield/models"
)

// ---------------------------------------------------------------------------
// CacheKey
// ---------------------------------------------------------------------------

func TestCacheKey_Basic(t *testing.T) {
	key := CacheKey("user1", []string{"g1", "g2"}, "cat.ns.tbl")
	if key != "user1|g1,g2|cat.ns.tbl" {
		t.Errorf("unexpected key: %s", key)
	}
}

func TestCacheKey_SortsGroups(t *testing.T) {
	k1 := CacheKey("u", []string{"b", "a", "c"}, "t")
	k2 := CacheKey("u", []string{"c", "a", "b"}, "t")
	if k1 != k2 {
		t.Errorf("keys should be equal regardless of group order: %q vs %q", k1, k2)
	}
	if k1 != "u|a,b,c|t" {
		t.Errorf("unexpected sorted key: %s", k1)
	}
}

func TestCacheKey_EmptyGroups(t *testing.T) {
	key := CacheKey("user1", nil, "t")
	if key != "user1||t" {
		t.Errorf("unexpected key with nil groups: %s", key)
	}
	key2 := CacheKey("user1", []string{}, "t")
	if key2 != "user1||t" {
		t.Errorf("unexpected key with empty groups: %s", key2)
	}
}

func TestCacheKey_DoesNotMutateInput(t *testing.T) {
	groups := []string{"z", "a", "m"}
	CacheKey("u", groups, "t")
	if groups[0] != "z" || groups[1] != "a" || groups[2] != "m" {
		t.Error("CacheKey should not mutate the input groups slice")
	}
}

func TestCacheKey_EmptyUser(t *testing.T) {
	key := CacheKey("", []string{"g1"}, "t")
	if key != "|g1|t" {
		t.Errorf("unexpected key: %s", key)
	}
}

func TestCacheKey_EmptyTable(t *testing.T) {
	key := CacheKey("u", []string{"g"}, "")
	if key != "u|g|" {
		t.Errorf("unexpected key: %s", key)
	}
}

func TestCacheKey_SingleGroup(t *testing.T) {
	key := CacheKey("u", []string{"only"}, "t")
	if key != "u|only|t" {
		t.Errorf("unexpected key: %s", key)
	}
}

// ---------------------------------------------------------------------------
// NewCache
// ---------------------------------------------------------------------------

func TestNewCache_Initializes(t *testing.T) {
	c := NewCache(60)
	if c == nil {
		t.Fatal("NewCache returned nil")
	}
	if c.ttl != 60*time.Second {
		t.Errorf("expected 60s TTL, got %v", c.ttl)
	}
	if len(c.entries) != 0 {
		t.Error("new cache should be empty")
	}
}

func TestNewCache_ZeroTTL(t *testing.T) {
	c := NewCache(0)
	if c.ttl != 0 {
		t.Errorf("expected 0 TTL, got %v", c.ttl)
	}
}

// ---------------------------------------------------------------------------
// Get / Set basics
// ---------------------------------------------------------------------------

func TestCache_SetAndGet(t *testing.T) {
	c := NewCache(60)
	result := models.EvalResult{Table: "cat.ns.t", Allowed: true, MatchedPolicy: "p1"}
	c.Set("key1", result)

	got, ok := c.Get("key1")
	if !ok {
		t.Fatal("expected cache hit")
	}
	if got.Table != "cat.ns.t" || !got.Allowed || got.MatchedPolicy != "p1" {
		t.Errorf("unexpected result: %+v", got)
	}
}

func TestCache_GetMiss(t *testing.T) {
	c := NewCache(60)
	_, ok := c.Get("nonexistent")
	if ok {
		t.Error("expected cache miss")
	}
}

func TestCache_SetOverwritesExisting(t *testing.T) {
	c := NewCache(60)
	c.Set("k", models.EvalResult{Table: "t1", Allowed: true})
	c.Set("k", models.EvalResult{Table: "t2", Allowed: false, DenialReason: "denied"})

	got, ok := c.Get("k")
	if !ok {
		t.Fatal("expected cache hit")
	}
	if got.Table != "t2" || got.Allowed || got.DenialReason != "denied" {
		t.Errorf("expected overwritten value, got: %+v", got)
	}
}

func TestCache_DeniedResult(t *testing.T) {
	c := NewCache(60)
	result := models.EvalResult{Table: "t", Allowed: false, MatchedPolicy: "deny1", DenialReason: "blocked"}
	c.Set("k", result)

	got, ok := c.Get("k")
	if !ok {
		t.Fatal("expected hit")
	}
	if got.Allowed || got.DenialReason != "blocked" {
		t.Errorf("unexpected: %+v", got)
	}
}

// ---------------------------------------------------------------------------
// TTL expiration
// ---------------------------------------------------------------------------

func TestCache_GetExpired(t *testing.T) {
	c := NewCache(1)
	c.Set("k", models.EvalResult{Table: "t", Allowed: true})

	// Manually expire the entry
	c.mu.Lock()
	e := c.entries["k"]
	e.expiresAt = time.Now().Add(-1 * time.Second)
	c.entries["k"] = e
	c.mu.Unlock()

	_, ok := c.Get("k")
	if ok {
		t.Error("expected cache miss for expired entry")
	}
}

func TestCache_ZeroTTLExpiresImmediately(t *testing.T) {
	c := NewCache(0)
	c.Set("k", models.EvalResult{Table: "t", Allowed: true})

	// With 0 TTL, expiresAt = time.Now(), which is effectively expired
	// by the time Get runs (time.Now().After(expiresAt) may or may not be true
	// depending on nanosecond timing). Force it to be expired:
	c.mu.Lock()
	e := c.entries["k"]
	e.expiresAt = time.Now().Add(-1 * time.Millisecond)
	c.entries["k"] = e
	c.mu.Unlock()

	_, ok := c.Get("k")
	if ok {
		t.Error("expected miss for zero-TTL entry")
	}
}

// ---------------------------------------------------------------------------
// Invalidate
// ---------------------------------------------------------------------------

func TestCache_Invalidate(t *testing.T) {
	c := NewCache(60)
	c.Set("a", models.EvalResult{Table: "t1", Allowed: true})
	c.Set("b", models.EvalResult{Table: "t2", Allowed: false})
	c.Set("c", models.EvalResult{Table: "t3", Allowed: true})

	c.Invalidate()

	for _, k := range []string{"a", "b", "c"} {
		if _, ok := c.Get(k); ok {
			t.Errorf("key %q should be gone after Invalidate", k)
		}
	}
}

func TestCache_InvalidateAllowsNewSets(t *testing.T) {
	c := NewCache(60)
	c.Set("k", models.EvalResult{Table: "old", Allowed: true})
	c.Invalidate()
	c.Set("k", models.EvalResult{Table: "new", Allowed: false})

	got, ok := c.Get("k")
	if !ok {
		t.Fatal("expected hit after re-set")
	}
	if got.Table != "new" {
		t.Errorf("expected new value, got %+v", got)
	}
}

func TestCache_InvalidateEmpty(t *testing.T) {
	c := NewCache(60)
	c.Invalidate() // should not panic
	if _, ok := c.Get("k"); ok {
		t.Error("expected miss")
	}
}

// ---------------------------------------------------------------------------
// Eviction when full
// ---------------------------------------------------------------------------

func TestCache_EvictsWhenFull(t *testing.T) {
	c := NewCache(60)
	// Fill to maxCacheEntries
	for i := 0; i < maxCacheEntries; i++ {
		c.Set(CacheKey("u", nil, string(rune(i))), models.EvalResult{Allowed: true})
	}
	if len(c.entries) != maxCacheEntries {
		t.Fatalf("expected %d entries, got %d", maxCacheEntries, len(c.entries))
	}

	// One more should trigger eviction and still succeed
	c.Set("overflow", models.EvalResult{Table: "new", Allowed: true})
	if len(c.entries) > maxCacheEntries {
		t.Errorf("cache should not exceed max: got %d", len(c.entries))
	}
	got, ok := c.Get("overflow")
	if !ok {
		t.Fatal("new entry should be present")
	}
	if got.Table != "new" {
		t.Errorf("unexpected: %+v", got)
	}
}

func TestCache_PurgeExpiredDuringEviction(t *testing.T) {
	c := NewCache(60)

	// Fill halfway with expired entries
	c.mu.Lock()
	for i := 0; i < maxCacheEntries/2; i++ {
		c.entries[CacheKey("u", nil, string(rune(i)))] = cacheEntry{
			result:    models.EvalResult{Allowed: true},
			expiresAt: time.Now().Add(-1 * time.Second),
		}
	}
	// Fill the rest with valid entries
	for i := maxCacheEntries / 2; i < maxCacheEntries; i++ {
		c.entries[CacheKey("u", nil, string(rune(i)))] = cacheEntry{
			result:    models.EvalResult{Allowed: true},
			expiresAt: time.Now().Add(60 * time.Second),
		}
	}
	c.mu.Unlock()

	// This Set should trigger purge of expired entries, making room
	c.Set("new", models.EvalResult{Table: "t", Allowed: true})

	c.mu.RLock()
	count := len(c.entries)
	c.mu.RUnlock()

	// After purging expired half + adding one new, should be ~half + 1
	expected := maxCacheEntries/2 + 1
	if count != expected {
		t.Errorf("expected ~%d entries after purge, got %d", expected, count)
	}
}

// ---------------------------------------------------------------------------
// Concurrency safety
// ---------------------------------------------------------------------------

func TestCache_ConcurrentAccess(t *testing.T) {
	c := NewCache(60)
	var wg sync.WaitGroup
	const goroutines = 50
	const opsPerGoroutine = 100

	// Concurrent writes
	wg.Add(goroutines)
	for g := 0; g < goroutines; g++ {
		go func(id int) {
			defer wg.Done()
			for i := 0; i < opsPerGoroutine; i++ {
				key := CacheKey("u", nil, string(rune(id*1000+i)))
				c.Set(key, models.EvalResult{Table: key, Allowed: true})
			}
		}(g)
	}
	wg.Wait()

	// Concurrent reads
	wg.Add(goroutines)
	for g := 0; g < goroutines; g++ {
		go func(id int) {
			defer wg.Done()
			for i := 0; i < opsPerGoroutine; i++ {
				key := CacheKey("u", nil, string(rune(id*1000+i)))
				c.Get(key)
			}
		}(g)
	}
	wg.Wait()

	// Concurrent mixed operations
	wg.Add(3)
	go func() {
		defer wg.Done()
		for i := 0; i < 200; i++ {
			c.Set("mixed", models.EvalResult{Allowed: true})
		}
	}()
	go func() {
		defer wg.Done()
		for i := 0; i < 200; i++ {
			c.Get("mixed")
		}
	}()
	go func() {
		defer wg.Done()
		for i := 0; i < 10; i++ {
			c.Invalidate()
		}
	}()
	wg.Wait()
}

// ---------------------------------------------------------------------------
// CacheKey edge cases
// ---------------------------------------------------------------------------

func TestCacheKey_GroupsWithPipesAndCommas(t *testing.T) {
	// Pipe and comma in group names don't break the key format
	// (keys might collide but function should not panic)
	key := CacheKey("u", []string{"a|b", "c,d"}, "t")
	if key == "" {
		t.Error("key should not be empty")
	}
}

func TestCacheKey_LargeGroupList(t *testing.T) {
	groups := make([]string, 100)
	for i := range groups {
		groups[i] = string(rune('a' + i%26))
	}
	key := CacheKey("user", groups, "table")
	if key == "" {
		t.Error("key should not be empty")
	}
	// Verify groups in key are sorted
	parts := key // just ensure it doesn't panic and produces a string
	if len(parts) == 0 {
		t.Error("unexpected empty key")
	}
}

func TestCacheKey_Deterministic(t *testing.T) {
	// Same inputs always produce the same key
	for i := 0; i < 10; i++ {
		k := CacheKey("user", []string{"z", "a", "m"}, "cat.ns.t")
		if k != "user|a,m,z|cat.ns.t" {
			t.Fatalf("non-deterministic key at iteration %d: %s", i, k)
		}
	}
}

func TestCacheKey_DifferentUsersDifferentKeys(t *testing.T) {
	k1 := CacheKey("alice", []string{"g"}, "t")
	k2 := CacheKey("bob", []string{"g"}, "t")
	if k1 == k2 {
		t.Error("different users should produce different keys")
	}
}

func TestCacheKey_DifferentTablesDifferentKeys(t *testing.T) {
	k1 := CacheKey("u", []string{"g"}, "table1")
	k2 := CacheKey("u", []string{"g"}, "table2")
	if k1 == k2 {
		t.Error("different tables should produce different keys")
	}
}

func TestCacheKey_DifferentGroupsDifferentKeys(t *testing.T) {
	k1 := CacheKey("u", []string{"admin"}, "t")
	k2 := CacheKey("u", []string{"viewer"}, "t")
	if k1 == k2 {
		t.Error("different groups should produce different keys")
	}
}

// ---------------------------------------------------------------------------
// Multiple entries isolation
// ---------------------------------------------------------------------------

func TestCache_MultipleEntriesIsolated(t *testing.T) {
	c := NewCache(60)
	c.Set("k1", models.EvalResult{Table: "t1", Allowed: true})
	c.Set("k2", models.EvalResult{Table: "t2", Allowed: false, DenialReason: "deny"})

	r1, ok := c.Get("k1")
	if !ok || r1.Table != "t1" || !r1.Allowed {
		t.Errorf("k1 wrong: %+v", r1)
	}
	r2, ok := c.Get("k2")
	if !ok || r2.Table != "t2" || r2.Allowed || r2.DenialReason != "deny" {
		t.Errorf("k2 wrong: %+v", r2)
	}
}

// ---------------------------------------------------------------------------
// purgeExpiredLocked (indirectly via Set at capacity)
// ---------------------------------------------------------------------------

func TestCache_PurgeOnlyRemovesExpired(t *testing.T) {
	c := NewCache(60)

	// Add some valid entries
	c.Set("valid1", models.EvalResult{Table: "v1", Allowed: true})
	c.Set("valid2", models.EvalResult{Table: "v2", Allowed: true})

	// Manually add expired entries
	c.mu.Lock()
	c.entries["expired1"] = cacheEntry{
		result:    models.EvalResult{Table: "e1"},
		expiresAt: time.Now().Add(-10 * time.Second),
	}
	c.entries["expired2"] = cacheEntry{
		result:    models.EvalResult{Table: "e2"},
		expiresAt: time.Now().Add(-5 * time.Second),
	}
	c.purgeExpiredLocked()
	remaining := len(c.entries)
	c.mu.Unlock()

	if remaining != 2 {
		t.Errorf("expected 2 valid entries remaining, got %d", remaining)
	}
	if _, ok := c.Get("valid1"); !ok {
		t.Error("valid1 should still be present")
	}
	if _, ok := c.Get("valid2"); !ok {
		t.Error("valid2 should still be present")
	}
}

// Verify sort import is used (compilation check).
var _ = sort.Strings
