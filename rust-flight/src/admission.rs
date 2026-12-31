//! Per-pod admission control and query deadline (CAT-259).
//!
//! Every query on this pod shares one DataFusion memory pool and a fixed number
//! of CPUs. Without a cap, a burst of heavy queries all starts at once, each gets
//! a sliver of the pool, and everything slows or fails together. [`QueryGate`]
//! admits at most `max_concurrent` queries; the next `queue_max` wait up to
//! `queue_timeout` for a slot and anything beyond that is rejected immediately
//! ("busy", HTTP 429 / gRPC RESOURCE_EXHAUSTED) so clients back off and the HPA
//! sees sustained CPU instead of a melting pod. Each admitted query also runs
//! under `query_timeout` (HTTP 504 / gRPC DEADLINE_EXCEEDED), so a stalled
//! storage read cannot hold a slot forever. The permit lives as long as the
//! query (or its result stream), so a disconnecting client frees it.

use std::future::Future;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use tokio::sync::{OwnedSemaphorePermit, Semaphore};

pub const MAX_CONCURRENT_ENV: &str = "FLIGHT_MAX_CONCURRENT_QUERIES";
pub const QUEUE_MAX_ENV: &str = "FLIGHT_QUEUE_MAX";
pub const QUEUE_TIMEOUT_ENV: &str = "FLIGHT_QUEUE_TIMEOUT_MS";
pub const QUERY_TIMEOUT_ENV: &str = "FLIGHT_QUERY_TIMEOUT_SECONDS";

/// Seconds clients are told to wait after a "busy" rejection.
pub const RETRY_AFTER_SECS: u64 = 1;

/// Gate limits; see [`GateConfig::from_env`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GateConfig {
    pub max_concurrent: usize,
    pub queue_max: usize,
    pub queue_timeout: Duration,
    pub query_timeout: Duration,
}

impl GateConfig {
    /// Defaults derive from the pod's CPU quota: 2 queries per CPU, a queue
    /// four times that deep, a 10 s queue wait and a 110 s deadline (below the
    /// 120 s timeout clients and the ingress use).
    pub fn from_lookup(get: impl Fn(&str) -> Option<String>, cpus: usize) -> Self {
        let max_concurrent = parse(&get, MAX_CONCURRENT_ENV, (2 * cpus).max(2), 1, 4096);
        Self {
            max_concurrent,
            queue_max: parse(&get, QUEUE_MAX_ENV, 4 * max_concurrent, 0, 65_536),
            queue_timeout: Duration::from_millis(
                parse(&get, QUEUE_TIMEOUT_ENV, 10_000, 0, 600_000) as u64,
            ),
            query_timeout: Duration::from_secs(
                parse(&get, QUERY_TIMEOUT_ENV, 110, 1, 86_400) as u64
            ),
        }
    }

    pub fn from_env() -> Self {
        let cpus = std::thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(2);
        Self::from_lookup(|k| std::env::var(k).ok(), cpus)
    }
}

fn parse(
    get: &impl Fn(&str) -> Option<String>,
    key: &str,
    default: usize,
    min: usize,
    max: usize,
) -> usize {
    match get(key) {
        None => default,
        Some(raw) => match raw.trim().parse::<usize>() {
            Ok(v) if (min..=max).contains(&v) => v,
            _ => {
                tracing::error!("Invalid {key}={raw:?}; using default {default}");
                default
            }
        },
    }
}

/// Why a query did not run to completion under the gate.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum GateError {
    /// Queue full or the wait for a slot timed out.
    Busy,
    /// Admitted, but exceeded the query deadline.
    Timeout(Duration),
}

impl std::fmt::Display for GateError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            GateError::Busy => write!(f, "DataFusion engine is busy; retry in {RETRY_AFTER_SECS}s"),
            GateError::Timeout(d) => {
                write!(f, "Query exceeded the {}s server time limit", d.as_secs())
            }
        }
    }
}

impl std::error::Error for GateError {}

/// Snapshot of gate counters for `/metrics`.
#[derive(Debug, Clone, PartialEq)]
pub struct GateStats {
    pub max_concurrent: usize,
    pub in_flight: usize,
    pub queued: usize,
    pub admitted_total: u64,
    pub rejected_total: u64,
    pub timeouts_total: u64,
    pub queue_wait_seconds_sum: f64,
}

/// Concurrency gate shared by the HTTP and Flight query paths.
#[derive(Debug)]
pub struct QueryGate {
    config: GateConfig,
    slots: Arc<Semaphore>,
    queued: AtomicUsize,
    admitted: AtomicU64,
    rejected: AtomicU64,
    timeouts: AtomicU64,
    wait_micros: AtomicU64,
}

/// Holding this keeps one query slot; dropping it frees the slot.
#[derive(Debug)]
pub struct Admission {
    _permit: OwnedSemaphorePermit,
}

/// A reserved place in the wait queue; released (and its wait time recorded)
/// on drop.
struct QueuePosition<'a> {
    gate: &'a QueryGate,
    started: Instant,
}

impl Drop for QueuePosition<'_> {
    fn drop(&mut self) {
        self.gate.queued.fetch_sub(1, Ordering::AcqRel);
        self.gate
            .wait_micros
            .fetch_add(self.started.elapsed().as_micros() as u64, Ordering::Relaxed);
    }
}

impl QueryGate {
    pub fn new(config: GateConfig) -> Self {
        Self {
            slots: Arc::new(Semaphore::new(config.max_concurrent)),
            config,
            queued: AtomicUsize::new(0),
            admitted: AtomicU64::new(0),
            rejected: AtomicU64::new(0),
            timeouts: AtomicU64::new(0),
            wait_micros: AtomicU64::new(0),
        }
    }

    pub fn config(&self) -> &GateConfig {
        &self.config
    }

    /// Take a slot now, or wait in the bounded queue; `Busy` if neither works.
    pub async fn admit(&self) -> Result<Admission, GateError> {
        if let Ok(permit) = self.slots.clone().try_acquire_owned() {
            self.admitted.fetch_add(1, Ordering::Relaxed);
            return Ok(Admission { _permit: permit });
        }
        // Reserve a queue position; refuse if the queue is already full.
        let reserved = self
            .queued
            .fetch_update(Ordering::AcqRel, Ordering::Acquire, |q| {
                (q < self.config.queue_max).then_some(q + 1)
            });
        if reserved.is_err() {
            self.rejected.fetch_add(1, Ordering::Relaxed);
            return Err(GateError::Busy);
        }
        // The guard releases the queue position even if this future is dropped
        // mid-wait (client disconnected), so the queue never fills with ghosts.
        let _position = QueuePosition {
            gate: self,
            started: Instant::now(),
        };
        let waited = tokio::time::timeout(
            self.config.queue_timeout,
            self.slots.clone().acquire_owned(),
        )
        .await;
        match waited {
            Ok(Ok(permit)) => {
                self.admitted.fetch_add(1, Ordering::Relaxed);
                Ok(Admission { _permit: permit })
            }
            // Timed out waiting (Err) or the semaphore was closed (Ok(Err)).
            _ => {
                self.rejected.fetch_add(1, Ordering::Relaxed);
                Err(GateError::Busy)
            }
        }
    }

    /// Run `fut` under the query deadline; dropping it on timeout cancels it.
    pub async fn with_deadline<T>(&self, fut: impl Future<Output = T>) -> Result<T, GateError> {
        match tokio::time::timeout(self.config.query_timeout, fut).await {
            Ok(v) => Ok(v),
            Err(_) => {
                self.timeouts.fetch_add(1, Ordering::Relaxed);
                Err(GateError::Timeout(self.config.query_timeout))
            }
        }
    }

    /// Admit, then run `fut` under the deadline, releasing the slot afterwards.
    pub async fn run<T>(&self, fut: impl Future<Output = T>) -> Result<T, GateError> {
        let _admission = self.admit().await?;
        self.with_deadline(fut).await
    }

    pub fn stats(&self) -> GateStats {
        GateStats {
            max_concurrent: self.config.max_concurrent,
            in_flight: self.config.max_concurrent - self.slots.available_permits(),
            queued: self.queued.load(Ordering::Acquire),
            admitted_total: self.admitted.load(Ordering::Relaxed),
            rejected_total: self.rejected.load(Ordering::Relaxed),
            timeouts_total: self.timeouts.load(Ordering::Relaxed),
            queue_wait_seconds_sum: self.wait_micros.load(Ordering::Relaxed) as f64 / 1e6,
        }
    }

    /// Prometheus text exposition of the gate counters.
    pub fn render_prometheus(&self) -> String {
        let s = self.stats();
        format!(
            "# HELP flight_queries_max_concurrent Configured per-pod query slots.\n\
             # TYPE flight_queries_max_concurrent gauge\nflight_queries_max_concurrent {}\n\
             # HELP flight_queries_in_flight Queries currently holding a slot.\n\
             # TYPE flight_queries_in_flight gauge\nflight_queries_in_flight {}\n\
             # HELP flight_queries_queued Queries waiting for a slot.\n\
             # TYPE flight_queries_queued gauge\nflight_queries_queued {}\n\
             # HELP flight_queries_admitted_total Queries admitted.\n\
             # TYPE flight_queries_admitted_total counter\nflight_queries_admitted_total {}\n\
             # HELP flight_queries_rejected_total Queries rejected as busy (429/RESOURCE_EXHAUSTED).\n\
             # TYPE flight_queries_rejected_total counter\nflight_queries_rejected_total {}\n\
             # HELP flight_queries_timeouts_total Queries cancelled at the server deadline.\n\
             # TYPE flight_queries_timeouts_total counter\nflight_queries_timeouts_total {}\n\
             # HELP flight_queue_wait_seconds_sum Total seconds queries spent queued.\n\
             # TYPE flight_queue_wait_seconds_sum counter\nflight_queue_wait_seconds_sum {}\n",
            s.max_concurrent, s.in_flight, s.queued, s.admitted_total, s.rejected_total,
            s.timeouts_total, s.queue_wait_seconds_sum
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn gate(max: usize, queue: usize, queue_ms: u64, timeout_s: u64) -> Arc<QueryGate> {
        Arc::new(QueryGate::new(GateConfig {
            max_concurrent: max,
            queue_max: queue,
            queue_timeout: Duration::from_millis(queue_ms),
            query_timeout: Duration::from_secs(timeout_s),
        }))
    }

    #[test]
    fn config_defaults_and_validation() {
        let env: HashMap<&str, &str> = HashMap::new();
        let c = GateConfig::from_lookup(|k| env.get(k).map(|s| s.to_string()), 2);
        assert_eq!(
            c,
            GateConfig {
                max_concurrent: 4,
                queue_max: 16,
                queue_timeout: Duration::from_secs(10),
                query_timeout: Duration::from_secs(110)
            }
        );
        let env: HashMap<&str, &str> = [
            (MAX_CONCURRENT_ENV, "3"),
            (QUEUE_MAX_ENV, "0"),
            (QUEUE_TIMEOUT_ENV, "junk"),
            (QUERY_TIMEOUT_ENV, "0"),
        ]
        .into();
        let c = GateConfig::from_lookup(|k| env.get(k).map(|s| s.to_string()), 2);
        assert_eq!((c.max_concurrent, c.queue_max), (3, 0));
        assert_eq!(
            c.queue_timeout,
            Duration::from_secs(10),
            "invalid falls back"
        );
        assert_eq!(
            c.query_timeout,
            Duration::from_secs(110),
            "0 is out of range"
        );
    }

    #[tokio::test]
    async fn third_query_waits_then_runs() {
        let g = gate(2, 4, 5_000, 60);
        let a = g.admit().await.unwrap();
        let _b = g.admit().await.unwrap();
        let g2 = g.clone();
        let waiter = tokio::spawn(async move { g2.admit().await.map(|_| ()) });
        tokio::time::sleep(Duration::from_millis(50)).await;
        assert_eq!(g.stats().queued, 1);
        drop(a);
        assert_eq!(waiter.await.unwrap(), Ok(()));
        assert_eq!(g.stats().admitted_total, 3);
    }

    #[tokio::test]
    async fn rejects_when_queue_full_or_wait_expires() {
        let g = gate(1, 0, 1_000, 60);
        let _held = g.admit().await.unwrap();
        assert_eq!(
            g.admit().await.unwrap_err(),
            GateError::Busy,
            "queue_max=0 rejects at once"
        );
        let g = gate(1, 1, 50, 60);
        let _held = g.admit().await.unwrap();
        assert_eq!(
            g.admit().await.unwrap_err(),
            GateError::Busy,
            "queue wait expires"
        );
        assert_eq!(g.stats().rejected_total, 1);
        assert_eq!(g.stats().queued, 0);
    }

    #[tokio::test]
    async fn cancelled_waiter_and_dropped_query_free_their_slots() {
        let g = gate(1, 4, 5_000, 60);
        let held = g.admit().await.unwrap();
        let g2 = g.clone();
        let waiter = tokio::spawn(async move { g2.admit().await.map(|_| ()) });
        tokio::time::sleep(Duration::from_millis(20)).await;
        waiter.abort(); // client disconnected while queued
        let _ = waiter.await;
        drop(held); // client disconnected mid-stream
        tokio::time::sleep(Duration::from_millis(20)).await;
        let s = g.stats();
        assert_eq!(
            (s.in_flight, s.queued),
            (0, 0),
            "no leaked slot or queue position"
        );
        assert!(g.run(async {}).await.is_ok());
    }

    #[tokio::test]
    async fn deadline_cancels_and_frees_slot() {
        let g = gate(1, 0, 0, 1);
        let r = g.run(tokio::time::sleep(Duration::from_secs(5))).await;
        assert_eq!(r, Err(GateError::Timeout(Duration::from_secs(1))));
        assert_eq!(g.stats().in_flight, 0);
        assert_eq!(g.stats().timeouts_total, 1);
        assert!(g.run(async { 7 }).await == Ok(7), "slot is free again");
    }

    #[tokio::test]
    async fn never_exceeds_limit_under_stress() {
        let g = gate(3, 64, 10_000, 60);
        let peak = Arc::new(AtomicUsize::new(0));
        let live = Arc::new(AtomicUsize::new(0));
        let mut tasks = Vec::new();
        for _ in 0..50 {
            let (g, peak, live) = (g.clone(), peak.clone(), live.clone());
            tasks.push(tokio::spawn(async move {
                g.run(async {
                    let now = live.fetch_add(1, Ordering::SeqCst) + 1;
                    peak.fetch_max(now, Ordering::SeqCst);
                    tokio::time::sleep(Duration::from_millis(5)).await;
                    live.fetch_sub(1, Ordering::SeqCst);
                })
                .await
            }));
        }
        for t in tasks {
            assert_eq!(t.await.unwrap(), Ok(()));
        }
        assert!(peak.load(Ordering::SeqCst) <= 3);
        let s = g.stats();
        assert_eq!((s.in_flight, s.queued, s.admitted_total), (0, 0, 50));
    }

    #[test]
    fn prometheus_text_has_all_series() {
        let text = gate(2, 4, 100, 10).render_prometheus();
        for name in [
            "flight_queries_in_flight 0",
            "flight_queries_queued 0",
            "flight_queries_rejected_total 0",
            "flight_queries_timeouts_total 0",
            "flight_queries_max_concurrent 2",
            "flight_queue_wait_seconds_sum 0",
        ] {
            assert!(text.contains(name), "missing {name}");
        }
    }
}
