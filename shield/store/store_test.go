package store

import (
	"context"
	"sync"
	"testing"
	"time"

	"github.com/catalyst/shield/models"
)

// ---------------------------------------------------------------------------
// NewPolicyStore
// ---------------------------------------------------------------------------

func TestNewPolicyStore(t *testing.T) {
	ps := NewPolicyStore(nil)
	if ps == nil {
		t.Fatal("NewPolicyStore returned nil")
	}
	if ps.pool != nil {
		t.Error("pool should be nil when constructed with nil")
	}
}

// ---------------------------------------------------------------------------
// NewPool – error paths (no real database)
// ---------------------------------------------------------------------------

func TestNewPool_InvalidURL(t *testing.T) {
	_, err := NewPool(context.Background(), "not-a-valid-url://bad")
	if err == nil {
		t.Fatal("expected error for invalid URL")
	}
}

func TestNewPool_EmptyURL(t *testing.T) {
	// Empty URL should fail at parse or connect stage.
	_, err := NewPool(context.Background(), "")
	if err == nil {
		t.Fatal("expected error for empty URL")
	}
}

func TestNewPool_UnreachableHost(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_, err := NewPool(ctx, "postgres://user:pass@192.0.2.1:5432/db")
	if err == nil {
		t.Fatal("expected error for unreachable host")
	}
}

// ---------------------------------------------------------------------------
// AuditWriter – construction & lifecycle
// ---------------------------------------------------------------------------

// newTestWriter creates an AuditWriter without starting the flush goroutine
// so tests can inspect buffer state without race conditions from periodic flushes.
func newTestWriter(batchSize int) *AuditWriter {
	return &AuditWriter{
		batchSize: batchSize,
		buffer:    make([]models.AuditEntry, 0, batchSize),
		done:      make(chan struct{}),
	}
}

func TestNewAuditWriter_CreatesAndCloses(t *testing.T) {
	// nil pool is safe as long as buffer stays empty (Flush returns early).
	w := NewAuditWriter(nil, 10, 1)
	if w == nil {
		t.Fatal("NewAuditWriter returned nil")
	}
	if w.batchSize != 10 {
		t.Errorf("expected batchSize 10, got %d", w.batchSize)
	}
	// Close should stop the goroutine without hanging.
	done := make(chan struct{})
	go func() {
		w.Close()
		close(done)
	}()
	select {
	case <-done:
		// ok
	case <-time.After(5 * time.Second):
		t.Fatal("Close() hung")
	}
}

func TestNewAuditWriter_CloseOnEmpty(t *testing.T) {
	w := NewAuditWriter(nil, 5, 60)
	w.Close() // should not panic or hang
}

// ---------------------------------------------------------------------------
// AuditWriter.Write – buffer accumulation
// ---------------------------------------------------------------------------

func TestAuditWriter_WriteAccumulatesEntries(t *testing.T) {
	w := newTestWriter(100) // large batch so no flush is triggered
	for i := 0; i < 5; i++ {
		w.Write(models.AuditEntry{UserID: "u1", TableIdentifier: "t"})
	}

	w.mu.Lock()
	count := len(w.buffer)
	w.mu.Unlock()

	if count != 5 {
		t.Errorf("expected 5 buffered entries, got %d", count)
	}
}

func TestAuditWriter_WritePreservesOrder(t *testing.T) {
	w := newTestWriter(100)
	w.Write(models.AuditEntry{UserID: "first"})
	w.Write(models.AuditEntry{UserID: "second"})
	w.Write(models.AuditEntry{UserID: "third"})

	w.mu.Lock()
	defer w.mu.Unlock()

	if len(w.buffer) != 3 {
		t.Fatalf("expected 3 entries, got %d", len(w.buffer))
	}
	if w.buffer[0].UserID != "first" || w.buffer[1].UserID != "second" || w.buffer[2].UserID != "third" {
		t.Errorf("entries out of order: %v, %v, %v", w.buffer[0].UserID, w.buffer[1].UserID, w.buffer[2].UserID)
	}
}

func TestAuditWriter_WritePreservesAllFields(t *testing.T) {
	policyID := "pol-1"
	w := newTestWriter(100)
	entry := models.AuditEntry{
		PolicyID:        &policyID,
		PolicyName:      "deny all",
		UserID:          "user-42",
		UserEmail:       "user@example.com",
		TableIdentifier: "cat.ns.tbl",
		Effect:          "deny",
		Reason:          "blocked by policy",
		IPAddress:       "10.0.0.1",
		EvaluatedAt:     time.Date(2025, 6, 15, 12, 0, 0, 0, time.UTC),
	}
	w.Write(entry)

	w.mu.Lock()
	got := w.buffer[0]
	w.mu.Unlock()

	if *got.PolicyID != policyID {
		t.Errorf("PolicyID: %v", got.PolicyID)
	}
	if got.PolicyName != "deny all" {
		t.Errorf("PolicyName: %s", got.PolicyName)
	}
	if got.UserID != "user-42" {
		t.Errorf("UserID: %s", got.UserID)
	}
	if got.UserEmail != "user@example.com" {
		t.Errorf("UserEmail: %s", got.UserEmail)
	}
	if got.TableIdentifier != "cat.ns.tbl" {
		t.Errorf("TableIdentifier: %s", got.TableIdentifier)
	}
	if got.Effect != "deny" {
		t.Errorf("Effect: %s", got.Effect)
	}
	if got.Reason != "blocked by policy" {
		t.Errorf("Reason: %s", got.Reason)
	}
	if got.IPAddress != "10.0.0.1" {
		t.Errorf("IPAddress: %s", got.IPAddress)
	}
	if !got.EvaluatedAt.Equal(entry.EvaluatedAt) {
		t.Errorf("EvaluatedAt: %v", got.EvaluatedAt)
	}
}

func TestAuditWriter_WriteBelowBatchSizeNoFlush(t *testing.T) {
	w := newTestWriter(5)
	for i := 0; i < 4; i++ { // batchSize-1
		w.Write(models.AuditEntry{UserID: "u"})
	}

	w.mu.Lock()
	count := len(w.buffer)
	w.mu.Unlock()

	if count != 4 {
		t.Errorf("expected 4 entries (no flush), got %d", count)
	}
}

func TestAuditWriter_WriteTriggerFlushAtBatchSize(t *testing.T) {
	w := newTestWriter(3)
	w.Write(models.AuditEntry{UserID: "u1"})
	w.Write(models.AuditEntry{UserID: "u2"})

	w.mu.Lock()
	count := len(w.buffer)
	w.mu.Unlock()
	if count != 2 {
		t.Fatalf("expected 2 entries before flush, got %d", count)
	}

	// Third write reaches batchSize → triggers Flush → batchInsert panics (nil pool).
	// Wrap in recover to catch the panic.
	panicked := false
	func() {
		defer func() {
			if r := recover(); r != nil {
				panicked = true
			}
		}()
		w.Write(models.AuditEntry{UserID: "u3"})
	}()

	if !panicked {
		t.Error("expected panic from nil pool in batchInsert")
	}

	// Flush drained the buffer before panicking, so buffer should be empty
	// (the new entry was added, then the entire buffer was moved to `entries`
	// in Flush, and the panic prevented re-buffering).
	w.mu.Lock()
	afterCount := len(w.buffer)
	w.mu.Unlock()
	if afterCount != 0 {
		t.Errorf("expected empty buffer after flush+panic, got %d", afterCount)
	}
}

// ---------------------------------------------------------------------------
// AuditWriter.Flush
// ---------------------------------------------------------------------------

func TestAuditWriter_FlushEmptyBufferNoop(t *testing.T) {
	w := newTestWriter(10)
	// Flush on empty buffer should return immediately without touching pool.
	w.Flush() // must not panic
}

func TestAuditWriter_FlushDrainsBuffer(t *testing.T) {
	w := newTestWriter(10)
	w.Write(models.AuditEntry{UserID: "u1"})
	w.Write(models.AuditEntry{UserID: "u2"})

	// Flush will attempt batchInsert → panic (nil pool).
	func() {
		defer func() { recover() }()
		w.Flush()
	}()

	// Buffer was drained before batchInsert was called.
	w.mu.Lock()
	count := len(w.buffer)
	w.mu.Unlock()
	if count != 0 {
		t.Errorf("expected buffer drained after Flush, got %d entries", count)
	}
}

func TestAuditWriter_FlushMultipleTimesEmptyIsSafe(t *testing.T) {
	w := newTestWriter(10)
	for i := 0; i < 5; i++ {
		w.Flush() // all no-ops, must not panic
	}
}

// ---------------------------------------------------------------------------
// AuditWriter – buffer cap on failure
// ---------------------------------------------------------------------------

func TestAuditWriter_BufferCapOnReBuffer(t *testing.T) {
	// Simulate the re-buffer + cap logic that Flush uses on batchInsert error.
	// We can't easily trigger the error path (vs panic) without a pool, so we
	// test the capping logic directly by manipulating internal state.
	w := newTestWriter(5)

	w.mu.Lock()
	// Simulate a large buffer that would result from repeated failures.
	for i := 0; i < 60; i++ {
		w.buffer = append(w.buffer, models.AuditEntry{UserID: "u"})
	}
	// Apply the same cap logic that Flush uses.
	if len(w.buffer) > w.batchSize*10 {
		w.buffer = w.buffer[len(w.buffer)-w.batchSize*10:]
	}
	count := len(w.buffer)
	w.mu.Unlock()

	expected := 5 * 10 // batchSize * 10
	if count != expected {
		t.Errorf("expected buffer capped at %d, got %d", expected, count)
	}
}

func TestAuditWriter_BufferCapKeepsNewest(t *testing.T) {
	w := newTestWriter(2) // batchSize=2, cap=20

	w.mu.Lock()
	for i := 0; i < 30; i++ {
		w.buffer = append(w.buffer, models.AuditEntry{UserID: string(rune('A' + i%26))})
	}
	// Apply cap
	if len(w.buffer) > w.batchSize*10 {
		w.buffer = w.buffer[len(w.buffer)-w.batchSize*10:]
	}
	count := len(w.buffer)
	// Newest entries should be kept (tail of the slice).
	lastUserID := w.buffer[count-1].UserID
	w.mu.Unlock()

	if count != 20 {
		t.Errorf("expected 20 entries after cap, got %d", count)
	}
	// Entry at index 29 in original = rune('A' + 29%26) = rune('A'+3) = 'D'
	if lastUserID != "D" {
		t.Errorf("expected newest entry 'D', got %q", lastUserID)
	}
}

// ---------------------------------------------------------------------------
// AuditWriter – concurrent writes
// ---------------------------------------------------------------------------

func TestAuditWriter_ConcurrentWrites(t *testing.T) {
	w := newTestWriter(10000) // very large batch to avoid flush panics

	var wg sync.WaitGroup
	const goroutines = 20
	const writesPerGoroutine = 50

	wg.Add(goroutines)
	for g := 0; g < goroutines; g++ {
		go func() {
			defer wg.Done()
			for i := 0; i < writesPerGoroutine; i++ {
				w.Write(models.AuditEntry{UserID: "u"})
			}
		}()
	}
	wg.Wait()

	w.mu.Lock()
	count := len(w.buffer)
	w.mu.Unlock()

	expected := goroutines * writesPerGoroutine
	if count != expected {
		t.Errorf("expected %d entries from concurrent writes, got %d", expected, count)
	}
}

// ---------------------------------------------------------------------------
// AuditWriter – Invalidate (Flush empty after clear)
// ---------------------------------------------------------------------------

func TestAuditWriter_ManualBufferClear(t *testing.T) {
	w := newTestWriter(100)
	w.Write(models.AuditEntry{UserID: "u1"})
	w.Write(models.AuditEntry{UserID: "u2"})

	// Simulate what Invalidate/reset would do.
	w.mu.Lock()
	w.buffer = make([]models.AuditEntry, 0, w.batchSize)
	w.mu.Unlock()

	w.mu.Lock()
	count := len(w.buffer)
	w.mu.Unlock()

	if count != 0 {
		t.Errorf("expected empty buffer after clear, got %d", count)
	}

	// Subsequent Flush should be no-op.
	w.Flush()
}

// ---------------------------------------------------------------------------
// AuditWriter – flushLoop lifecycle
// ---------------------------------------------------------------------------

func TestAuditWriter_FlushLoopStopsOnClose(t *testing.T) {
	// Use NewAuditWriter with a fast tick to verify Close stops it.
	w := NewAuditWriter(nil, 100, 1)

	done := make(chan struct{})
	go func() {
		w.Close()
		close(done)
	}()

	select {
	case <-done:
		// Success: Close returned.
	case <-time.After(5 * time.Second):
		t.Fatal("Close did not return within 5 seconds")
	}
}

func TestAuditWriter_CloseIdempotentOnEmptyBuffer(t *testing.T) {
	// Close calls Flush after stopping loop. With empty buffer and nil pool, safe.
	w := NewAuditWriter(nil, 5, 60)
	w.Close()
	// Calling Flush again after Close should still be safe.
	w.Flush()
}

// ---------------------------------------------------------------------------
// batchInsert – empty entries is no-op
// ---------------------------------------------------------------------------

func TestAuditWriter_BatchInsertEmptyNoOp(t *testing.T) {
	w := newTestWriter(10)
	// batchInsert with empty slice returns nil without touching pool.
	err := w.batchInsert(context.Background(), []models.AuditEntry{})
	if err != nil {
		t.Errorf("expected nil error for empty entries, got %v", err)
	}
}

func TestAuditWriter_BatchInsertNilPoolPanics(t *testing.T) {
	w := newTestWriter(10)
	panicked := false
	func() {
		defer func() {
			if r := recover(); r != nil {
				panicked = true
			}
		}()
		_ = w.batchInsert(context.Background(), []models.AuditEntry{
			{UserID: "u", TableIdentifier: "t"},
		})
	}()
	if !panicked {
		t.Error("expected panic from nil pool")
	}
}

// ---------------------------------------------------------------------------
// txTimeout constant
// ---------------------------------------------------------------------------

func TestTxTimeout_Value(t *testing.T) {
	if txTimeout != 10*time.Second {
		t.Errorf("expected txTimeout 10s, got %v", txTimeout)
	}
}
