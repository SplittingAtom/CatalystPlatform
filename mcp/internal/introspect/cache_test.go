package introspect

import (
	"strings"
	"testing"
	"time"
)

type fakeClock struct{ now time.Time }

func (c *fakeClock) Now() time.Time { return c.now }

func TestCacheHitsUntilTTL(t *testing.T) {
	clock := &fakeClock{now: time.Unix(1_700_000_000, 0)}
	c := NewCache(60*time.Second, 10, clock.Now)
	p := Principal{Sub: "u", PrincipalType: "user", TokenType: "personal_key"}
	c.Put(testKey, p, time.Time{})
	if got, ok := c.Get(testKey); !ok || got != p {
		t.Fatalf("immediate get = %v %v", got, ok)
	}
	clock.now = clock.now.Add(59 * time.Second)
	if _, ok := c.Get(testKey); !ok {
		t.Fatalf("evicted before TTL")
	}
	clock.now = clock.now.Add(2 * time.Second)
	if _, ok := c.Get(testKey); ok {
		t.Fatalf("served after TTL")
	}
}

func TestCacheNeverOutlivesJWTExpiry(t *testing.T) {
	clock := &fakeClock{now: time.Unix(1_700_000_000, 0)}
	c := NewCache(60*time.Second, 10, clock.Now)
	c.Put(testKey, Principal{Sub: "u"}, clock.now.Add(5*time.Second))
	clock.now = clock.now.Add(6 * time.Second)
	if _, ok := c.Get(testKey); ok {
		t.Fatalf("served past exp")
	}
	c.Put("other", Principal{Sub: "u"}, clock.now.Add(-time.Second)) // already expired
	if _, ok := c.Get("other"); ok {
		t.Fatalf("cached an expired JWT")
	}
}

func TestCacheIsBounded(t *testing.T) {
	clock := &fakeClock{now: time.Unix(1_700_000_000, 0)}
	c := NewCache(60*time.Second, 3, clock.Now)
	for _, k := range []string{"a", "b", "c", "d", "e"} {
		c.Put(k, Principal{Sub: k}, time.Time{})
	}
	if n := c.Len(); n > 3 {
		t.Fatalf("cache holds %d entries, bound 3", n)
	}
	if _, ok := c.Get("e"); !ok {
		t.Fatalf("newest entry missing")
	}
}

// ac-3: the raw credential is never stored, only its SHA-256.
func TestCacheStoresOnlyTheHash(t *testing.T) {
	c := NewCache(60*time.Second, 10, time.Now)
	c.Put(testKey, Principal{Sub: "u"}, time.Time{})
	for _, k := range c.keysForTest() {
		if strings.Contains(k, testKey) || strings.Contains(k, "secret_value") {
			t.Fatalf("cache key contains the credential: %q", k)
		}
		if len(k) != 64 {
			t.Fatalf("cache key %q is not a hex SHA-256", k)
		}
	}
}

func TestCacheWithNonPositiveBoundStillTerminates(t *testing.T) {
	c := NewCache(time.Minute, 0, time.Now)
	c.Put("a", Principal{Sub: "a"}, time.Time{})
	c.Put("b", Principal{Sub: "b"}, time.Time{})
	if c.Len() > 1 {
		t.Fatalf("len = %d", c.Len())
	}
}
