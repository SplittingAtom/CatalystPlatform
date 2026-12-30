//! Upload counters.

use std::sync::atomic::{AtomicU64, Ordering::Relaxed};

static COMMITTED: AtomicU64 = AtomicU64::new(0);
static FAILED: AtomicU64 = AtomicU64::new(0);
static UNKNOWN: AtomicU64 = AtomicU64::new(0);
static ROWS: AtomicU64 = AtomicU64::new(0);
static BYTES: AtomicU64 = AtomicU64::new(0);

pub fn committed(rows: usize, bytes: usize) {
    COMMITTED.fetch_add(1, Relaxed);
    ROWS.fetch_add(rows as u64, Relaxed);
    BYTES.fetch_add(bytes as u64, Relaxed);
}

pub fn failed() {
    FAILED.fetch_add(1, Relaxed);
}

/// The catalog never confirmed or refused the commit.
pub fn unknown() {
    UNKNOWN.fetch_add(1, Relaxed);
}

pub fn render_prometheus() -> String {
    format!(
        "# HELP flight_puts_total Flight uploads (DoPut) by outcome.\n\
         # TYPE flight_puts_total counter\n\
         flight_puts_total{{outcome=\"committed\"}} {}\n\
         flight_puts_total{{outcome=\"failed\"}} {}\n\
         flight_puts_total{{outcome=\"unknown\"}} {}\n\
         # HELP flight_put_rows_total Rows committed by Flight uploads.\n\
         # TYPE flight_put_rows_total counter\nflight_put_rows_total {}\n\
         # HELP flight_put_bytes_total Decoded bytes committed by Flight uploads.\n\
         # TYPE flight_put_bytes_total counter\nflight_put_bytes_total {}\n",
        COMMITTED.load(Relaxed),
        FAILED.load(Relaxed),
        UNKNOWN.load(Relaxed),
        ROWS.load(Relaxed),
        BYTES.load(Relaxed),
    )
}
