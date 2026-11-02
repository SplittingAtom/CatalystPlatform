package health

import (
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func get(t *testing.T, h http.HandlerFunc) int {
	t.Helper()
	rec := httptest.NewRecorder()
	h(rec, httptest.NewRequest(http.MethodGet, "/", nil))
	return rec.Code
}

func TestHealthzAlwaysOK(t *testing.T) {
	if code := get(t, Healthz); code != http.StatusOK {
		t.Fatalf("healthz = %d", code)
	}
}

func TestReadyzFollowsUpstreamHealth(t *testing.T) {
	var status atomic.Int32
	status.Store(http.StatusOK)
	var hits atomic.Int32
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		if r.URL.Path != "/health" || r.Method != http.MethodGet {
			t.Errorf("unexpected upstream call %s %s", r.Method, r.URL.Path)
		}
		w.WriteHeader(int(status.Load()))
	}))
	defer api.Close()

	c := NewChecker(api.Client(), api.URL, 2*time.Second)

	if code := get(t, c.Readyz); code != http.StatusOK {
		t.Fatalf("readyz with healthy API = %d, want 200", code)
	}
	status.Store(http.StatusServiceUnavailable)
	if code := get(t, c.Readyz); code != http.StatusServiceUnavailable {
		t.Fatalf("readyz with failing API = %d, want 503", code)
	}
	if hits.Load() != 2 {
		t.Fatalf("upstream hits = %d, want one per probe", hits.Load())
	}
}

func TestReadyzFailsWhenAPIIsSlow(t *testing.T) {
	release := make(chan struct{})
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-release:
		case <-r.Context().Done():
		}
	}))
	defer api.Close()
	defer close(release)

	c := NewChecker(api.Client(), api.URL, 50*time.Millisecond)
	start := time.Now()
	if code := get(t, c.Readyz); code != http.StatusServiceUnavailable {
		t.Fatalf("readyz with slow API = %d, want 503", code)
	}
	if elapsed := time.Since(start); elapsed > time.Second {
		t.Fatalf("readyz took %v, timeout not applied", elapsed)
	}
}

func TestReadyzFailsWhenAPIIsDown(t *testing.T) {
	api := httptest.NewServer(http.NotFoundHandler())
	url := api.URL
	api.Close()
	c := NewChecker(http.DefaultClient, url, time.Second)
	if code := get(t, c.Readyz); code != http.StatusServiceUnavailable {
		t.Fatalf("readyz with API down = %d, want 503", code)
	}
}

// The Foundry compute service answers /healthz, not /health.
func TestReadyzHonoursHealthPath(t *testing.T) {
	var mu sync.Mutex
	var paths []string
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		paths = append(paths, r.URL.Path)
		mu.Unlock()
		if r.URL.Path != "/healthz" {
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer api.Close()

	base := NewChecker(api.Client(), api.URL, time.Second)
	withPath := base.WithPath("/healthz")
	if code := get(t, withPath.Readyz); code != http.StatusOK {
		t.Fatalf("readyz with /healthz = %d, want 200", code)
	}
	// WithPath returns a copy; the original still probes /health.
	if code := get(t, base.Readyz); code != http.StatusServiceUnavailable {
		t.Fatalf("readyz of the original checker = %d, want 503 from /health", code)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(paths) != 2 || paths[0] != "/healthz" || paths[1] != "/health" {
		t.Fatalf("upstream paths = %v, want [/healthz /health]", paths)
	}
}
