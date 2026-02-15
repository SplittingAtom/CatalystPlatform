package store

import (
	"context"
	"fmt"
	"log"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/catalyst/shield/models"
)

// AuditWriter buffers audit entries and flushes them to PostgreSQL in batches.
type AuditWriter struct {
	pool      *pgxpool.Pool
	batchSize int
	buffer    []models.AuditEntry
	mu        sync.Mutex
	done      chan struct{}
	wg        sync.WaitGroup
}

// NewAuditWriter creates a new buffered audit writer.
func NewAuditWriter(pool *pgxpool.Pool, batchSize int, flushSeconds int) *AuditWriter {
	w := &AuditWriter{
		pool:      pool,
		batchSize: batchSize,
		buffer:    make([]models.AuditEntry, 0, batchSize),
		done:      make(chan struct{}),
	}

	w.wg.Add(1)
	go w.flushLoop(time.Duration(flushSeconds) * time.Second)

	return w
}

// Write adds an audit entry to the buffer. If the buffer reaches batchSize,
// it is flushed immediately.
func (w *AuditWriter) Write(entry models.AuditEntry) {
	w.mu.Lock()
	w.buffer = append(w.buffer, entry)
	shouldFlush := len(w.buffer) >= w.batchSize
	w.mu.Unlock()

	if shouldFlush {
		w.Flush()
	}
}

// Flush writes all buffered entries to the database.
func (w *AuditWriter) Flush() {
	w.mu.Lock()
	if len(w.buffer) == 0 {
		w.mu.Unlock()
		return
	}
	entries := w.buffer
	w.buffer = make([]models.AuditEntry, 0, w.batchSize)
	w.mu.Unlock()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	if err := w.batchInsert(ctx, entries); err != nil {
		log.Printf("ERROR: audit flush failed (%d entries): %v", len(entries), err)
		// Re-buffer on failure (best-effort).
		w.mu.Lock()
		w.buffer = append(entries, w.buffer...)
		// Cap buffer to prevent unbounded growth.
		if len(w.buffer) > w.batchSize*10 {
			w.buffer = w.buffer[len(w.buffer)-w.batchSize*10:]
		}
		w.mu.Unlock()
	}
}

// Close stops the flush loop and flushes remaining entries.
func (w *AuditWriter) Close() {
	close(w.done)
	w.wg.Wait()
	w.Flush()
}

// QueryAudit retrieves audit entries with optional filters.
// Returns the entries, total count (before pagination), and any error.
func (w *AuditWriter) QueryAudit(ctx context.Context, userID, tableIdentifier string, limit, offset int) ([]models.AuditEntry, int, error) {
	whereClause := " WHERE 1=1"
	args := []interface{}{}
	argIdx := 1

	if userID != "" {
		whereClause += fmt.Sprintf(" AND user_id = $%d", argIdx)
		args = append(args, userID)
		argIdx++
	}
	if tableIdentifier != "" {
		whereClause += fmt.Sprintf(" AND table_identifier = $%d", argIdx)
		args = append(args, tableIdentifier)
		argIdx++
	}

	// Get total count.
	countQuery := "SELECT COUNT(*) FROM policy_audit_log" + whereClause
	var total int
	if err := w.pool.QueryRow(ctx, countQuery, args...).Scan(&total); err != nil {
		return nil, 0, fmt.Errorf("counting audit entries: %w", err)
	}

	// Get paginated entries.
	query := `
		SELECT id, policy_id, policy_name, user_id, user_email,
		       table_identifier, effect, reason,
		       COALESCE(host(ip_address)::text, '') AS ip_address,
		       evaluated_at
		FROM policy_audit_log
	` + whereClause
	query += " ORDER BY evaluated_at DESC"
	query += fmt.Sprintf(" LIMIT $%d OFFSET $%d", argIdx, argIdx+1)
	paginatedArgs := append(args, limit, offset)

	rows, err := w.pool.Query(ctx, query, paginatedArgs...)
	if err != nil {
		return nil, 0, fmt.Errorf("querying audit log: %w", err)
	}
	defer rows.Close()

	var entries []models.AuditEntry
	for rows.Next() {
		var e models.AuditEntry
		err := rows.Scan(
			&e.ID, &e.PolicyID, &e.PolicyName, &e.UserID, &e.UserEmail,
			&e.TableIdentifier, &e.Effect, &e.Reason, &e.IPAddress, &e.EvaluatedAt,
		)
		if err != nil {
			return nil, 0, fmt.Errorf("scanning audit entry: %w", err)
		}
		entries = append(entries, e)
	}

	if entries == nil {
		entries = []models.AuditEntry{}
	}
	return entries, total, rows.Err()
}

func (w *AuditWriter) flushLoop(interval time.Duration) {
	defer w.wg.Done()
	ticker := time.NewTicker(interval)
	defer ticker.Stop()

	for {
		select {
		case <-ticker.C:
			w.Flush()
		case <-w.done:
			return
		}
	}
}

func (w *AuditWriter) batchInsert(ctx context.Context, entries []models.AuditEntry) error {
	if len(entries) == 0 {
		return nil
	}

	tx, err := w.pool.Begin(ctx)
	if err != nil {
		return fmt.Errorf("beginning audit transaction: %w", err)
	}
	defer tx.Rollback(ctx)

	for _, e := range entries {
		_, err := tx.Exec(ctx, `
			INSERT INTO policy_audit_log
				(policy_id, policy_name, user_id, user_email,
				 table_identifier, effect, reason, ip_address, evaluated_at)
			VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
		`,
			e.PolicyID, e.PolicyName, e.UserID, e.UserEmail,
			e.TableIdentifier, e.Effect, e.Reason, e.IPAddress, e.EvaluatedAt,
		)
		if err != nil {
			return fmt.Errorf("inserting audit entry: %w", err)
		}
	}

	return tx.Commit(ctx)
}
