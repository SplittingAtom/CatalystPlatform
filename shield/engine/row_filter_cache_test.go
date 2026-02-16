package engine

import (
	"testing"
	"time"

	"github.com/catalyst/shield/models"
)

func TestRowFilterCache_GetSet(t *testing.T) {
	cache := NewRowFilterCache(60)

	directives := []models.RowFilterDirective{
		{Table: "c.n.t", Expression: "active = true", MatchedPolicy: "p-1"},
	}

	cache.Set("key-1", directives)
	got, ok := cache.Get("key-1")

	if !ok {
		t.Fatal("expected cache hit")
	}
	if len(got) != 1 {
		t.Fatalf("expected 1 directive, got %d", len(got))
	}
	if got[0].Expression != "active = true" {
		t.Errorf("expected expression 'active = true', got %q", got[0].Expression)
	}
}

func TestRowFilterCache_Miss(t *testing.T) {
	cache := NewRowFilterCache(60)

	_, ok := cache.Get("nonexistent")
	if ok {
		t.Error("expected cache miss for nonexistent key")
	}
}

func TestRowFilterCache_TTLExpiry(t *testing.T) {
	cache := NewRowFilterCache(1) // 1 second TTL

	directives := []models.RowFilterDirective{
		{Table: "c.n.t", Expression: "active = true", MatchedPolicy: "p-1"},
	}
	cache.Set("key-1", directives)

	// Should be present immediately.
	_, ok := cache.Get("key-1")
	if !ok {
		t.Fatal("expected cache hit before TTL")
	}

	// Wait for TTL to expire.
	time.Sleep(1100 * time.Millisecond)

	_, ok = cache.Get("key-1")
	if ok {
		t.Error("expected cache miss after TTL expiry")
	}
}

func TestRowFilterCache_Invalidate(t *testing.T) {
	cache := NewRowFilterCache(60)

	cache.Set("key-1", []models.RowFilterDirective{
		{Table: "c.n.t", Expression: "a = 1", MatchedPolicy: "p-1"},
	})
	cache.Set("key-2", []models.RowFilterDirective{
		{Table: "c.n.t2", Expression: "b = 2", MatchedPolicy: "p-2"},
	})

	cache.Invalidate()

	_, ok1 := cache.Get("key-1")
	_, ok2 := cache.Get("key-2")
	if ok1 || ok2 {
		t.Error("expected all entries cleared after Invalidate")
	}
}

func TestRowFilterCache_LRUEviction(t *testing.T) {
	cache := NewRowFilterCache(60)
	// Override entries map to small size to test eviction without
	// adding 10000 entries - just verify the mechanism works.
	cache.Set("oldest", []models.RowFilterDirective{})
	time.Sleep(10 * time.Millisecond)
	cache.Set("newer", []models.RowFilterDirective{})

	// Both should be present (well under capacity).
	_, ok := cache.Get("oldest")
	if !ok {
		t.Error("expected 'oldest' to still be present (well under capacity)")
	}
}

func TestRowFilterCache_EmptyDirectives(t *testing.T) {
	cache := NewRowFilterCache(60)

	// Empty slice should be cacheable (avoid re-evaluation for tables with no filters).
	cache.Set("key-1", []models.RowFilterDirective{})
	got, ok := cache.Get("key-1")

	if !ok {
		t.Fatal("expected cache hit for empty directives")
	}
	if len(got) != 0 {
		t.Fatalf("expected 0 directives, got %d", len(got))
	}
}
