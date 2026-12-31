//! Shared (Valkey-backed) counters for the per-principal query rate limit (CAT-286).
//!
//! The in-process limiter in `query_limits` is per replica, so N flight pods
//! allow roughly N times the configured limit. This module moves the counters
//! to Valkey so every replica draws from one budget.
//!
//! Algorithm: a *sliding-window counter* per window (minute, hour): two
//! fixed buckets per window, with the estimate `prev * (1 - frac) + curr`.
//! It is O(1) in memory (4 small keys per principal, however high an override
//! is set -- the benchmark principal runs at 60000/min, so a sorted-set log
//! of every hit as used by the Python limiter would put ~1M members in a
//! 256 MB Valkey) and never admits more than the limit within any window plus
//! a bounded interpolation error. A query is admitted iff `estimate + 1 <=
//! limit`, i.e. the same `count < limit` rule as the in-process limiter.
//!
//! One Lua script checks both windows and increments both atomically, using
//! the server clock (`TIME`) so pods with skewed clocks agree.
//!
//! Key scheme: `<prefix>{<principal>}:{m|h}:<bucket id>`; default prefix
//! `flightqrl:`. It is deliberately NOT the API's `ratelimit:` scheme: the API
//! and flight keep separate budgets today (the admission header only stops a
//! routed query being counted twice), and sharing keys would change that.

#[cfg(test)]
use std::collections::HashMap;
#[cfg(test)]
use std::sync::Mutex;
use std::time::Duration;

use async_trait::async_trait;
use tokio::sync::OnceCell;

use crate::query_limits::{Limits, RateLimited};

pub const VALKEY_URL_ENV: &str = "VALKEY_URL";
pub const KEY_PREFIX_ENV: &str = "FLIGHT_RATE_LIMIT_KEY_PREFIX";
pub const TIMEOUT_MS_ENV: &str = "FLIGHT_RATE_LIMIT_TIMEOUT_MS";
pub const DEFAULT_KEY_PREFIX: &str = "flightqrl:";
pub const DEFAULT_TIMEOUT_MS: u64 = 50;
#[cfg(test)]
pub const MINUTE_MS: u64 = 60_000;
#[cfg(test)]
pub const HOUR_MS: u64 = 3_600_000;

/// Outcome of a shared-counter check.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Decision {
    Allowed,
    Limited(RateLimited),
}

/// The shared store failed or timed out; the caller falls back to local counting.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("shared rate-limit store unavailable: {0}")]
pub struct StoreError(pub String);

/// Atomic check-and-count against counters shared by all replicas.
#[async_trait]
pub trait SharedCounters: Send + Sync + std::fmt::Debug {
    async fn hit(&self, principal: &str, limits: Limits) -> Result<Decision, StoreError>;
}

#[cfg(test)]
/// Pure sliding-window-counter rule, mirrored by the Lua script.
/// Returns `None` when a hit is admitted, else the retry-after in seconds.
pub fn window_decision(
    prev: u64,
    curr: u64,
    limit: u64,
    win_ms: u64,
    elapsed_ms: u64,
) -> Option<u64> {
    let frac = elapsed_ms as f64 / win_ms as f64;
    let estimate = prev as f64 * (1.0 - frac) + curr as f64;
    if estimate + 1.0 <= limit as f64 + 1e-9 {
        return None;
    }
    let remaining_ms = (win_ms - elapsed_ms.min(win_ms)) as f64;
    let room = limit as f64 - 1.0 - curr as f64;
    let wait_ms = if room >= 0.0 && prev > 0 {
        // Still inside this bucket: wait until the previous bucket's weight decays enough.
        ((1.0 - room / prev as f64) - frac).max(0.0) * win_ms as f64
    } else {
        // This bucket is full: wait for it to roll, then for it to decay as `prev`.
        let decay = if curr as f64 > limit as f64 - 1.0 {
            (1.0 - (limit as f64 - 1.0) / curr as f64).max(0.0) * win_ms as f64
        } else {
            0.0
        };
        remaining_ms + decay
    };
    Some((wait_ms.min(win_ms as f64 * 2.0) / 1000.0).floor() as u64 + 1)
}

/// In-memory implementation: the reference for the Lua script, shared between
/// limiter instances in tests to simulate several replicas on one Valkey.
#[cfg(test)]
#[derive(Debug, Default)]
pub struct InMemoryShared {
    now_ms: Mutex<u64>,
    buckets: Mutex<HashMap<(String, char, u64), u64>>,
}

#[cfg(test)]
impl InMemoryShared {
    pub fn set_now_ms(&self, ms: u64) {
        *self.now_ms.lock().expect("clock mutex") = ms;
    }
}

#[cfg(test)]
#[async_trait]
impl SharedCounters for InMemoryShared {
    async fn hit(&self, principal: &str, limits: Limits) -> Result<Decision, StoreError> {
        let now = *self.now_ms.lock().expect("clock mutex");
        let mut buckets = self.buckets.lock().expect("bucket mutex");
        let windows = [
            ('m', MINUTE_MS, limits.per_minute),
            ('h', HOUR_MS, limits.per_hour),
        ];
        let mut slots = Vec::new();
        for (tag, win, limit) in windows {
            let id = now / win;
            let get = |b: &HashMap<(String, char, u64), u64>, i: u64| {
                b.get(&(principal.to_string(), tag, i))
                    .copied()
                    .unwrap_or(0)
            };
            let (prev, curr) = (get(&buckets, id.wrapping_sub(1)), get(&buckets, id));
            if let Some(retry) = window_decision(prev, curr, limit as u64, win, now - id * win) {
                return Ok(Decision::Limited(RateLimited {
                    retry_after_secs: retry,
                }));
            }
            slots.push((principal.to_string(), tag, id));
        }
        for slot in slots {
            *buckets.entry(slot).or_insert(0) += 1;
        }
        Ok(Decision::Allowed)
    }
}

const LUA: &str = r#"
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local base = KEYS[1]
local function plan(tag, win, limit)
  local id = math.floor(now / win)
  local elapsed = now - id * win
  local frac = elapsed / win
  local ck = base .. ':' .. tag .. ':' .. id
  local curr = tonumber(redis.call('GET', ck) or '0')
  local prev = tonumber(redis.call('GET', base .. ':' .. tag .. ':' .. (id - 1)) or '0')
  local estimate = prev * (1 - frac) + curr
  if estimate + 1 <= limit + 1e-9 then return nil, ck end
  local room = limit - 1 - curr
  local wait
  if room >= 0 and prev > 0 then
    wait = math.max(0, (1 - room / prev) - frac) * win
  else
    local decay = 0
    if curr > limit - 1 then decay = math.max(0, 1 - (limit - 1) / curr) * win end
    wait = (win - elapsed) + decay
  end
  wait = math.min(wait, win * 2)
  return math.floor(wait / 1000) + 1, ck
end
local r1, k1 = plan('m', 60000, tonumber(ARGV[1]))
if r1 then return {0, r1} end
local r2, k2 = plan('h', 3600000, tonumber(ARGV[2]))
if r2 then return {0, r2} end
redis.call('INCR', k1); redis.call('PEXPIRE', k1, 120000)
redis.call('INCR', k2); redis.call('PEXPIRE', k2, 7200000)
return {1, 0}
"#;

/// Valkey implementation. The connection is established lazily and re-established
/// by the `ConnectionManager`; every call is bounded by `timeout`.
pub struct ValkeyShared {
    client: redis::Client,
    conn: OnceCell<redis::aio::ConnectionManager>,
    script: redis::Script,
    prefix: String,
    timeout: Duration,
}

impl std::fmt::Debug for ValkeyShared {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("ValkeyShared")
            .field("prefix", &self.prefix)
            .finish_non_exhaustive()
    }
}

impl ValkeyShared {
    pub fn new(url: &str, prefix: String, timeout: Duration) -> Result<Self, StoreError> {
        let client = redis::Client::open(url)
            .map_err(|e| StoreError(format!("invalid {VALKEY_URL_ENV}: {e}")))?;
        Ok(Self {
            client,
            conn: OnceCell::new(),
            script: redis::Script::new(LUA),
            prefix,
            timeout,
        })
    }

    /// `None` when `VALKEY_URL` is unset/empty (in-process limiting only).
    pub fn from_lookup(get: impl Fn(&str) -> Option<String>) -> Option<Self> {
        let url = get(VALKEY_URL_ENV).filter(|u| !u.trim().is_empty())?;
        let prefix = get(KEY_PREFIX_ENV)
            .filter(|p| !p.trim().is_empty())
            .unwrap_or_else(|| DEFAULT_KEY_PREFIX.to_string());
        let ms = get(TIMEOUT_MS_ENV)
            .and_then(|v| v.trim().parse::<u64>().ok())
            .filter(|v| (5..=5000).contains(v))
            .unwrap_or(DEFAULT_TIMEOUT_MS);
        match Self::new(url.trim(), prefix, Duration::from_millis(ms)) {
            Ok(s) => Some(s),
            Err(e) => {
                tracing::error!("{e}; query rate limit stays per-replica");
                None
            }
        }
    }

    async fn connection(&self) -> Result<redis::aio::ConnectionManager, StoreError> {
        let cfg = redis::aio::ConnectionManagerConfig::new()
            .set_connection_timeout(self.timeout)
            .set_response_timeout(self.timeout)
            .set_number_of_retries(0);
        self.conn
            .get_or_try_init(|| {
                redis::aio::ConnectionManager::new_with_config(self.client.clone(), cfg)
            })
            .await
            .map(Clone::clone)
            .map_err(|e| StoreError(e.to_string()))
    }
}

#[async_trait]
impl SharedCounters for ValkeyShared {
    async fn hit(&self, principal: &str, limits: Limits) -> Result<Decision, StoreError> {
        let work = async {
            let mut conn = self.connection().await?;
            let key = format!("{}{{{principal}}}", self.prefix);
            let (allowed, retry): (i64, u64) = self
                .script
                .key(key)
                .arg(limits.per_minute as u64)
                .arg(limits.per_hour as u64)
                .invoke_async(&mut conn)
                .await
                .map_err(|e| StoreError(e.to_string()))?;
            Ok(if allowed == 1 {
                Decision::Allowed
            } else {
                Decision::Limited(RateLimited {
                    retry_after_secs: retry.max(1),
                })
            })
        };
        tokio::time::timeout(self.timeout, work)
            .await
            .map_err(|_| StoreError(format!("timed out after {:?}", self.timeout)))?
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decision_matches_count_lt_limit_rule() {
        // limit 3, empty previous bucket: 3 admitted, 4th refused.
        assert_eq!(window_decision(0, 2, 3, MINUTE_MS, 1000), None);
        assert!(window_decision(0, 3, 3, MINUTE_MS, 1000).is_some());
    }

    #[test]
    fn previous_bucket_decays_linearly() {
        // 20 in the previous bucket, at 50% of the window the estimate is 10.
        assert_eq!(window_decision(20, 0, 20, MINUTE_MS, 30_000), None);
        assert_eq!(window_decision(20, 9, 20, MINUTE_MS, 30_000), None);
        assert!(window_decision(20, 10, 20, MINUTE_MS, 30_000).is_some());
    }

    #[test]
    fn retry_after_is_bounded_and_positive() {
        let r = window_decision(0, 5, 5, MINUTE_MS, 10_000).unwrap();
        assert!((1..=121).contains(&r), "{r}");
    }

    #[test]
    fn from_lookup_reads_url_prefix_and_timeout() {
        assert!(ValkeyShared::from_lookup(|_| None).is_none());
        assert!(
            ValkeyShared::from_lookup(|k| (k == VALKEY_URL_ENV).then(|| "  ".into())).is_none()
        );
        let s = ValkeyShared::from_lookup(|k| match k {
            VALKEY_URL_ENV => Some("redis://valkey:6379/2".into()),
            TIMEOUT_MS_ENV => Some("999999".into()), // out of range -> default
            _ => None,
        })
        .unwrap();
        assert_eq!(s.prefix, DEFAULT_KEY_PREFIX);
        assert_eq!(s.timeout, Duration::from_millis(DEFAULT_TIMEOUT_MS));
        assert!(
            ValkeyShared::from_lookup(|k| (k == VALKEY_URL_ENV).then(|| "not a url".into()))
                .is_none()
        );
    }

    #[tokio::test]
    async fn in_memory_store_counts_across_callers_and_rolls() {
        let s = InMemoryShared::default();
        s.set_now_ms(10 * HOUR_MS);
        let l = Limits {
            per_minute: 2,
            per_hour: 100,
        };
        assert_eq!(s.hit("u", l).await.unwrap(), Decision::Allowed);
        assert_eq!(s.hit("u", l).await.unwrap(), Decision::Allowed);
        assert!(matches!(s.hit("u", l).await.unwrap(), Decision::Limited(_)));
        assert_eq!(s.hit("v", l).await.unwrap(), Decision::Allowed);
        s.set_now_ms(10 * HOUR_MS + 3 * MINUTE_MS);
        assert_eq!(s.hit("u", l).await.unwrap(), Decision::Allowed);
    }

    /// Needs a live Valkey: `VALKEY_TEST_URL=redis://127.0.0.1:6379/15 cargo test -- --ignored`.
    #[tokio::test]
    #[ignore]
    async fn valkey_script_matches_reference_and_is_shared() {
        let url = std::env::var("VALKEY_TEST_URL").expect("VALKEY_TEST_URL");
        let prefix = format!("flightqrl-test-{}:", std::process::id());
        let mk = || ValkeyShared::new(&url, prefix.clone(), Duration::from_millis(500)).unwrap();
        let (a, b) = (mk(), mk()); // two "replicas"
        let l = Limits {
            per_minute: 5,
            per_hour: 100,
        };
        let mut allowed = 0;
        for i in 0..8 {
            let r = if i % 2 == 0 {
                a.hit("p", l).await
            } else {
                b.hit("p", l).await
            };
            if r.unwrap() == Decision::Allowed {
                allowed += 1;
            }
        }
        assert!(allowed <= 5, "allowed {allowed}"); // never above the limit
        let mut limited = None;
        for _ in 0..10 {
            if let Decision::Limited(r) = a.hit("p", l).await.unwrap() {
                limited = Some(r);
                break;
            }
        }
        let r = limited.expect("must be limited within a few more hits");
        assert!((1..=121).contains(&r.retry_after_secs));
        assert_eq!(a.hit("other", l).await.unwrap(), Decision::Allowed);
        let big = Limits {
            per_minute: 1_000_000,
            per_hour: 1_000_000,
        };
        let start = std::time::Instant::now();
        for _ in 0..500 {
            a.hit("lat", big).await.unwrap();
        }
        eprintln!("valkey hit avg latency: {:?}", start.elapsed() / 500);
    }
}
