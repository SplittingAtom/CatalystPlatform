package observe

import (
	"context"
	"sync"
	"time"
)

// callRecord collects what the proxy learns about one request's upstream call.
type callRecord struct {
	mu       sync.Mutex
	status   int
	duration time.Duration
}

type recordKey struct{}

func withRecord(ctx context.Context) (context.Context, *callRecord) {
	rec := &callRecord{}
	return context.WithValue(ctx, recordKey{}, rec), rec
}

// RecordUpstream notes the upstream status and latency for the current
// request (no-op outside an observed request).
func RecordUpstream(ctx context.Context, status int, d time.Duration) {
	rec, ok := ctx.Value(recordKey{}).(*callRecord)
	if !ok {
		return
	}
	rec.mu.Lock()
	defer rec.mu.Unlock()
	rec.status, rec.duration = status, d
}

func (r *callRecord) snapshot() (int, time.Duration) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.status, r.duration
}
