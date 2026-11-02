// Package health serves the process liveness and readiness endpoints.
package health

import (
	"context"
	"io"
	"net/http"
	"time"
)

// DefaultHealthPath is the REST API route the readiness probe checks unless
// WithPath names another (the Foundry compute service serves /healthz).
const DefaultHealthPath = "/health"

// maxDrainBytes bounds how much of the API's /health body is read.
const maxDrainBytes = 64 << 10

// Healthz reports that the process is up. It never touches the network.
func Healthz(w http.ResponseWriter, _ *http.Request) {
	writeStatus(w, http.StatusOK, "ok")
}

// Checker answers readiness by asking the upstream for its own health.
type Checker struct {
	client  *http.Client
	base    string
	path    string
	timeout time.Duration
}

// NewChecker builds a Checker against apiBaseURL (no trailing slash) that
// probes DefaultHealthPath.
func NewChecker(client *http.Client, apiBaseURL string, timeout time.Duration) Checker {
	return Checker{client: client, base: apiBaseURL, path: DefaultHealthPath, timeout: timeout}
}

// WithPath returns a copy of c that probes path instead; an empty path keeps
// the current one.
func (c Checker) WithPath(path string) Checker {
	if path != "" {
		c.path = path
	}
	return c
}

// Readyz is 200 only when the upstream answers GET <path> with 2xx within the timeout.
func (c Checker) Readyz(w http.ResponseWriter, r *http.Request) {
	if err := c.check(r.Context()); err != nil {
		writeStatus(w, http.StatusServiceUnavailable, "upstream unavailable")
		return
	}
	writeStatus(w, http.StatusOK, "ready")
}

func (c Checker) check(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, c.timeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.base+c.path, nil)
	if err != nil {
		return err
	}
	resp, err := c.client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, maxDrainBytes))
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		return &statusError{code: resp.StatusCode}
	}
	return nil
}

type statusError struct{ code int }

func (e *statusError) Error() string { return "upstream health status " + http.StatusText(e.code) }

func writeStatus(w http.ResponseWriter, code int, status string) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	_, _ = io.WriteString(w, `{"status":"`+status+`"}`)
}
