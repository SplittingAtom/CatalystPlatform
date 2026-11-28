//! Per-principal query rate limiting and API admission tokens (CAT-256).
//!
//! The Python API rate-limits `/query/sql` per user (20/min, 200/h). rust-flight's
//! HTTP `/query` and Flight `DoGet` are reachable directly (public ingress, MCP,
//! ADBC clients), so they enforce the SAME limits here, keyed on the platform
//! `users.id` the introspection returns. Config mirrors
//! `api/middleware/query_rate_limit.py`:
//!
//! * `QUERY_RATE_LIMIT_PER_MINUTE`  default 20
//! * `QUERY_RATE_LIMIT_PER_HOUR`    default 200
//! * `QUERY_RATE_LIMIT_OVERRIDES`   `<principal_id>=<per_min>/<per_hour>,...`
//!
//! Invalid values are logged and ignored (falling back to the stricter default).
//!
//! Requests the API already counted (auto/explicit routing from `/query/sql`)
//! carry `X-Catalyst-Query-Admitted: <unix_ts>.<hex hmac-sha256(secret,
//! principal + "." + ts)>`. When `QUERY_ADMISSION_SECRET` is set and the token
//! verifies (constant-time, within 60s), the request is not counted twice.
//! Without the secret the header is ignored and the limiter always applies.

use std::collections::{HashMap, VecDeque};
use std::fmt::Write as _;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use tracing::error;

pub const ADMISSION_HEADER: &str = "x-catalyst-query-admitted";
pub const SECRET_ENV: &str = "QUERY_ADMISSION_SECRET";
pub const PER_MINUTE_ENV: &str = "QUERY_RATE_LIMIT_PER_MINUTE";
pub const PER_HOUR_ENV: &str = "QUERY_RATE_LIMIT_PER_HOUR";
pub const OVERRIDES_ENV: &str = "QUERY_RATE_LIMIT_OVERRIDES";

const DEFAULT_PER_MINUTE: usize = 20;
const DEFAULT_PER_HOUR: usize = 200;
const MAX_LIMIT: usize = 1_000_000;
/// How long an admission token stays valid, and how far in the future a
/// token's timestamp may be (clock skew between api and flight pods).
const ADMISSION_TTL_SECS: u64 = 60;
const ADMISSION_SKEW_SECS: u64 = 5;
/// Drop idle principals' windows every this many checks.
const CLEANUP_EVERY: u64 = 1000;

pub const RATE_LIMITED_DETAIL: &str =
    "Query rate limit exceeded. Please wait before submitting more queries.";
pub const RATE_LIMITED_CODE: &str = "RATE_LIMITED";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Limits {
    pub per_minute: usize,
    pub per_hour: usize,
}

/// Limit configuration: a default plus per-principal overrides.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RateConfig {
    pub default: Limits,
    pub overrides: HashMap<String, Limits>,
}

impl RateConfig {
    pub fn from_lookup(get: impl Fn(&str) -> Option<String>) -> Self {
        let default = Limits {
            per_minute: parse_limit(get(PER_MINUTE_ENV), DEFAULT_PER_MINUTE, PER_MINUTE_ENV),
            per_hour: parse_limit(get(PER_HOUR_ENV), DEFAULT_PER_HOUR, PER_HOUR_ENV),
        };
        let overrides = parse_overrides(get(OVERRIDES_ENV).as_deref());
        Self { default, overrides }
    }

    pub fn from_env() -> Self {
        Self::from_lookup(|k| std::env::var(k).ok())
    }

    pub fn limits_for(&self, principal: &str) -> Limits {
        self.overrides.get(principal).copied().unwrap_or(self.default)
    }
}

fn parse_limit(raw: Option<String>, default: usize, name: &str) -> usize {
    let Some(raw) = raw.filter(|r| !r.trim().is_empty()) else {
        return default;
    };
    match raw.trim().parse::<usize>() {
        Ok(v) if (1..=MAX_LIMIT).contains(&v) => v,
        _ => {
            error!("Invalid {name}={raw:?}; using default {default}");
            default
        }
    }
}

/// Parse `id=per_min/per_hour` pairs; malformed entries are skipped.
pub fn parse_overrides(raw: Option<&str>) -> HashMap<String, Limits> {
    let mut out = HashMap::new();
    for entry in raw.unwrap_or("").split(',').map(str::trim).filter(|e| !e.is_empty()) {
        let parsed = entry.split_once('=').and_then(|(id, limits)| {
            let (min, hour) = limits.split_once('/')?;
            let id = id.trim();
            let per_minute = min.trim().parse::<usize>().ok()?;
            let per_hour = hour.trim().parse::<usize>().ok()?;
            let ok = !id.is_empty()
                && (1..=MAX_LIMIT).contains(&per_minute)
                && (1..=MAX_LIMIT).contains(&per_hour);
            ok.then(|| (id.to_string(), Limits { per_minute, per_hour }))
        });
        match parsed {
            Some((id, limits)) => {
                out.insert(id, limits);
            }
            None => error!("Ignoring malformed {OVERRIDES_ENV} entry {entry:?}"),
        }
    }
    out
}

/// A request refused by the limiter.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RateLimited {
    pub retry_after_secs: u64,
}

/// Snapshot of limiter counters for `/metrics`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LimiterStats {
    pub allowed_total: u64,
    pub limited_total: u64,
    pub admitted_bypass_total: u64,
    pub tracked_principals: usize,
}

/// Sliding-window limiter (same algorithm as the API's), one window pair per principal.
#[derive(Debug)]
pub struct QueryRateLimiter {
    config: RateConfig,
    secret: Option<Vec<u8>>,
    windows: Mutex<HashMap<String, VecDeque<Instant>>>,
    checks: AtomicU64,
    allowed: AtomicU64,
    limited: AtomicU64,
    bypassed: AtomicU64,
}

impl QueryRateLimiter {
    pub fn new(config: RateConfig, secret: Option<String>) -> Self {
        Self {
            config,
            secret: secret.filter(|s| !s.is_empty()).map(String::into_bytes),
            windows: Mutex::new(HashMap::new()),
            checks: AtomicU64::new(0),
            allowed: AtomicU64::new(0),
            limited: AtomicU64::new(0),
            bypassed: AtomicU64::new(0),
        }
    }

    pub fn from_env() -> Self {
        Self::new(RateConfig::from_env(), std::env::var(SECRET_ENV).ok())
    }

    /// Count one query for `principal` unless the API already admitted it.
    pub fn check(&self, principal: &str, admitted_header: Option<&str>) -> Result<(), RateLimited> {
        self.check_at(principal, admitted_header, Instant::now(), unix_now())
    }

    fn check_at(
        &self,
        principal: &str,
        admitted_header: Option<&str>,
        now: Instant,
        unix: u64,
    ) -> Result<(), RateLimited> {
        if let (Some(secret), Some(token)) = (&self.secret, admitted_header) {
            if verify_admission(secret, principal, token, unix) {
                self.bypassed.fetch_add(1, Ordering::Relaxed);
                return Ok(());
            }
        }
        let limits = self.config.limits_for(principal);
        let result = {
            let mut windows = self.windows.lock().expect("rate limiter mutex poisoned");
            if self.checks.fetch_add(1, Ordering::Relaxed) % CLEANUP_EVERY == CLEANUP_EVERY - 1 {
                prune_idle(&mut windows, now);
            }
            let hits = windows.entry(principal.to_string()).or_default();
            record_hit(hits, limits, now)
        };
        match &result {
            Ok(()) => self.allowed.fetch_add(1, Ordering::Relaxed),
            Err(_) => self.limited.fetch_add(1, Ordering::Relaxed),
        };
        result
    }

    pub fn stats(&self) -> LimiterStats {
        LimiterStats {
            allowed_total: self.allowed.load(Ordering::Relaxed),
            limited_total: self.limited.load(Ordering::Relaxed),
            admitted_bypass_total: self.bypassed.load(Ordering::Relaxed),
            tracked_principals: self.windows.lock().expect("rate limiter mutex poisoned").len(),
        }
    }

    pub fn render_prometheus(&self) -> String {
        let s = self.stats();
        format!(
            "# HELP flight_query_rate_allowed_total Queries admitted by the per-principal rate limiter.\n\
             # TYPE flight_query_rate_allowed_total counter\nflight_query_rate_allowed_total {}\n\
             # HELP flight_query_rate_limited_total Queries rejected by the per-principal rate limiter (429).\n\
             # TYPE flight_query_rate_limited_total counter\nflight_query_rate_limited_total {}\n\
             # HELP flight_query_rate_admitted_bypass_total Queries the API already rate-limited (valid admission token).\n\
             # TYPE flight_query_rate_admitted_bypass_total counter\nflight_query_rate_admitted_bypass_total {}\n\
             # HELP flight_query_rate_tracked_principals Principals with an active rate-limit window.\n\
             # TYPE flight_query_rate_tracked_principals gauge\nflight_query_rate_tracked_principals {}\n",
            s.allowed_total, s.limited_total, s.admitted_bypass_total, s.tracked_principals
        )
    }
}

const MINUTE: Duration = Duration::from_secs(60);
const HOUR: Duration = Duration::from_secs(3600);

/// Record a hit if within both windows; otherwise report when to retry.
fn record_hit(hits: &mut VecDeque<Instant>, limits: Limits, now: Instant) -> Result<(), RateLimited> {
    while hits.front().is_some_and(|t| now.duration_since(*t) >= HOUR) {
        hits.pop_front();
    }
    let in_minute: Vec<Instant> = hits
        .iter()
        .copied()
        .filter(|t| now.duration_since(*t) < MINUTE)
        .collect();
    if in_minute.len() >= limits.per_minute {
        return Err(retry(in_minute[0], MINUTE, now));
    }
    if hits.len() >= limits.per_hour {
        return Err(retry(hits[0], HOUR, now));
    }
    hits.push_back(now);
    Ok(())
}

fn retry(oldest: Instant, window: Duration, now: Instant) -> RateLimited {
    let remaining = window.saturating_sub(now.duration_since(oldest));
    RateLimited { retry_after_secs: remaining.as_secs() + 1 }
}

fn prune_idle(windows: &mut HashMap<String, VecDeque<Instant>>, now: Instant) {
    windows.retain(|_, hits| hits.back().is_some_and(|t| now.duration_since(*t) < HOUR));
}

fn unix_now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

// ---------------------------------------------------------------------------
// Admission token: HMAC-SHA256 over "<principal>.<unix_ts>"
// ---------------------------------------------------------------------------

const BLOCK: usize = 64;

/// HMAC-SHA256 (RFC 2104).
pub fn hmac_sha256(key: &[u8], message: &[u8]) -> [u8; 32] {
    let mut block = [0u8; BLOCK];
    if key.len() > BLOCK {
        block[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        block[..key.len()].copy_from_slice(key);
    }
    let ipad: Vec<u8> = block.iter().map(|b| b ^ 0x36).collect();
    let opad: Vec<u8> = block.iter().map(|b| b ^ 0x5c).collect();
    let inner = Sha256::new().chain_update(&ipad).chain_update(message).finalize();
    Sha256::new().chain_update(&opad).chain_update(inner).finalize().into()
}

fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().fold(String::with_capacity(bytes.len() * 2), |mut s, b| {
        let _ = write!(s, "{b:02x}");
        s
    })
}

/// Build the header value the API sends (also used by tests).
pub fn sign_admission(secret: &[u8], principal: &str, unix_ts: u64) -> String {
    let mac = hmac_sha256(secret, format!("{principal}.{unix_ts}").as_bytes());
    format!("{unix_ts}.{}", to_hex(&mac))
}

/// Verify `<unix_ts>.<hex mac>` for `principal` at time `now_unix`.
pub fn verify_admission(secret: &[u8], principal: &str, token: &str, now_unix: u64) -> bool {
    let Some((ts_raw, mac_hex)) = token.trim().split_once('.') else {
        return false;
    };
    let Ok(ts) = ts_raw.parse::<u64>() else {
        return false;
    };
    let fresh = ts <= now_unix + ADMISSION_SKEW_SECS && now_unix.saturating_sub(ts) <= ADMISSION_TTL_SECS;
    // Always compute the MAC and compare in constant time, even when stale.
    let expected = to_hex(&hmac_sha256(secret, format!("{principal}.{ts}").as_bytes()));
    let mac_matches: bool = expected.as_bytes().ct_eq(mac_hex.to_ascii_lowercase().as_bytes()).into();
    fresh && mac_matches
}

#[cfg(test)]
mod tests {
    use super::*;

    fn limiter(per_min: usize, per_hour: usize, secret: Option<&str>) -> QueryRateLimiter {
        let config = RateConfig {
            default: Limits { per_minute: per_min, per_hour },
            overrides: HashMap::new(),
        };
        QueryRateLimiter::new(config, secret.map(String::from))
    }

    #[test]
    fn hmac_matches_rfc4231_vector() {
        // RFC 4231 test case 2.
        let mac = hmac_sha256(b"Jefe", b"what do ya want for nothing?");
        assert_eq!(
            to_hex(&mac),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
    }

    #[test]
    fn hmac_handles_keys_longer_than_a_block() {
        // RFC 4231 test case 6 (131-byte key).
        let mac = hmac_sha256(
            &[0xaa; 131],
            b"Test Using Larger Than Block-Size Key - Hash Key First",
        );
        assert_eq!(
            to_hex(&mac),
            "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"
        );
    }

    #[test]
    fn defaults_are_20_per_minute_200_per_hour() {
        let c = RateConfig::from_lookup(|_| None);
        assert_eq!(c.default, Limits { per_minute: 20, per_hour: 200 });
        assert!(c.overrides.is_empty());
    }

    #[test]
    fn env_values_and_overrides_parse_like_the_api() {
        let c = RateConfig::from_lookup(|k| match k {
            PER_MINUTE_ENV => Some("5".into()),
            PER_HOUR_ENV => Some("50".into()),
            OVERRIDES_ENV => Some(
                "bench=60000/1000000, bad, x=0/5, y=a/b, =1/1 ,svc=100/1000".into(),
            ),
            _ => None,
        });
        assert_eq!(c.default, Limits { per_minute: 5, per_hour: 50 });
        assert_eq!(c.overrides.len(), 2);
        assert_eq!(c.limits_for("bench"), Limits { per_minute: 60000, per_hour: 1_000_000 });
        assert_eq!(c.limits_for("svc"), Limits { per_minute: 100, per_hour: 1000 });
        assert_eq!(c.limits_for("someone"), c.default);
    }

    #[test]
    fn invalid_defaults_fall_back_to_the_strict_default() {
        for bad in ["abc", "0", "-3", "99999999999"] {
            let c = RateConfig::from_lookup(|k| (k == PER_MINUTE_ENV).then(|| bad.to_string()));
            assert_eq!(c.default.per_minute, 20, "{bad}");
        }
    }

    #[test]
    fn minute_limit_blocks_then_recovers() {
        let l = limiter(3, 100, None);
        let t0 = Instant::now();
        for _ in 0..3 {
            assert!(l.check_at("u", None, t0, 0).is_ok());
        }
        let err = l.check_at("u", None, t0 + Duration::from_secs(10), 0).unwrap_err();
        assert_eq!(err.retry_after_secs, 51);
        assert!(l.check_at("u", None, t0 + Duration::from_secs(61), 0).is_ok());
    }

    #[test]
    fn hour_limit_applies_across_minutes() {
        let l = limiter(100, 4, None);
        let t0 = Instant::now();
        for i in 0..4 {
            assert!(l.check_at("u", None, t0 + Duration::from_secs(i * 120), 0).is_ok());
        }
        let err = l.check_at("u", None, t0 + Duration::from_secs(600), 0).unwrap_err();
        assert_eq!(err.retry_after_secs, 3000 + 1);
    }

    #[test]
    fn principals_are_isolated() {
        let l = limiter(1, 10, None);
        let t = Instant::now();
        assert!(l.check_at("a", None, t, 0).is_ok());
        assert!(l.check_at("a", None, t, 0).is_err());
        assert!(l.check_at("b", None, t, 0).is_ok());
    }

    #[test]
    fn override_principal_gets_its_own_limits() {
        let mut overrides = HashMap::new();
        overrides.insert("bench".to_string(), Limits { per_minute: 50, per_hour: 500 });
        let l = QueryRateLimiter::new(
            RateConfig { default: Limits { per_minute: 1, per_hour: 10 }, overrides },
            None,
        );
        let t = Instant::now();
        for _ in 0..50 {
            assert!(l.check_at("bench", None, t, 0).is_ok());
        }
        assert!(l.check_at("bench", None, t, 0).is_err());
        assert!(l.check_at("other", None, t, 0).is_ok());
        assert!(l.check_at("other", None, t, 0).is_err());
    }

    #[test]
    fn valid_admission_token_bypasses_the_limiter() {
        let l = limiter(1, 1, Some("s3cret"));
        let t = Instant::now();
        let now = 1_000_000;
        let token = sign_admission(b"s3cret", "u", now);
        assert!(l.check_at("u", None, t, now).is_ok()); // uses the only slot
        assert!(l.check_at("u", None, t, now).is_err());
        assert!(l.check_at("u", Some(&token), t, now).is_ok());
        assert_eq!(l.stats().admitted_bypass_total, 1);
    }

    #[test]
    fn admission_token_is_ignored_without_a_secret() {
        let l = limiter(1, 1, None);
        let t = Instant::now();
        let token = sign_admission(b"s3cret", "u", 1_000_000);
        assert!(l.check_at("u", Some(&token), t, 1_000_000).is_ok());
        assert!(l.check_at("u", Some(&token), t, 1_000_000).is_err());
    }

    #[test]
    fn admission_token_rejections() {
        let secret = b"s3cret";
        let now = 1_000_000;
        let good = sign_admission(secret, "u", now);
        assert!(verify_admission(secret, "u", &good, now));
        // 60s still valid, 61s expired.
        assert!(verify_admission(secret, "u", &sign_admission(secret, "u", now - 60), now));
        assert!(!verify_admission(secret, "u", &sign_admission(secret, "u", now - 61), now));
        // Slightly ahead is skew; far ahead is not.
        assert!(verify_admission(secret, "u", &sign_admission(secret, "u", now + 5), now));
        assert!(!verify_admission(secret, "u", &sign_admission(secret, "u", now + 6), now));
        // Wrong principal, wrong secret, tampered timestamp, junk.
        assert!(!verify_admission(secret, "other", &good, now));
        assert!(!verify_admission(b"wrong", "u", &good, now));
        let (_, mac) = good.split_once('.').unwrap();
        assert!(!verify_admission(secret, "u", &format!("{}.{mac}", now - 1), now));
        for junk in ["", ".", "abc", "1.zz", &format!("{now}.")] {
            assert!(!verify_admission(secret, "u", junk, now), "{junk:?}");
        }
    }

    #[test]
    fn metrics_render_counters() {
        let l = limiter(1, 10, None);
        let t = Instant::now();
        let _ = l.check_at("a", None, t, 0);
        let _ = l.check_at("a", None, t, 0);
        let out = l.render_prometheus();
        assert!(out.contains("flight_query_rate_allowed_total 1"));
        assert!(out.contains("flight_query_rate_limited_total 1"));
        assert!(out.contains("flight_query_rate_tracked_principals 1"));
    }
}
