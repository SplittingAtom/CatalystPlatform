package limits

import (
	"context"
	"errors"
	"sync"
	"time"
)

// ErrTooManyQueries is returned when a principal's query slots stay full for
// the whole wait (owner decision 2026-10-18: wait, then fail).
var ErrTooManyQueries = errors.New("too many concurrent queries for this principal")

// QuerySlots is a per-principal semaphore shared by the query tools
// (query_sql, query_sql_readonly, query_event_log, build_training_set;
// preview_table joins in CAT-229). Principals with no query in flight are
// not tracked.
type QuerySlots struct {
	mu    sync.Mutex
	n     int
	wait  time.Duration
	slots map[string]*principalSlots
}

type principalSlots struct {
	sem   chan struct{}
	users int // holders + waiters; the entry is dropped at zero
}

// NewQuerySlots allows n concurrent queries per principal, waiting up to wait.
func NewQuerySlots(n int, wait time.Duration) *QuerySlots {
	return &QuerySlots{n: max(n, 1), wait: wait, slots: make(map[string]*principalSlots)}
}

// Acquire takes a slot for sub, waiting up to the configured wait. The
// returned release is safe to call more than once.
func (s *QuerySlots) Acquire(ctx context.Context, sub string) (func(), error) {
	ps := s.enter(sub)
	timer := time.NewTimer(s.wait)
	defer timer.Stop()
	select {
	case ps.sem <- struct{}{}:
		var once sync.Once
		return func() {
			once.Do(func() {
				<-ps.sem
				s.leave(sub)
			})
		}, nil
	case <-timer.C:
		s.leave(sub)
		return nil, ErrTooManyQueries
	case <-ctx.Done():
		s.leave(sub)
		return nil, ctx.Err()
	}
}

func (s *QuerySlots) enter(sub string) *principalSlots {
	s.mu.Lock()
	defer s.mu.Unlock()
	ps, ok := s.slots[sub]
	if !ok {
		ps = &principalSlots{sem: make(chan struct{}, s.n)}
		s.slots[sub] = ps
	}
	ps.users++
	return ps
}

func (s *QuerySlots) leave(sub string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if ps, ok := s.slots[sub]; ok {
		ps.users--
		if ps.users == 0 {
			delete(s.slots, sub)
		}
	}
}

func (s *QuerySlots) active() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.slots)
}
