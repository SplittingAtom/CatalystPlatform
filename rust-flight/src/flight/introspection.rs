//! Token introspection client (CAT-197).
//!
//! Validates credentials (JWT, `sk_live_`, `pk_live_`) by calling the Python
//! API's `POST /auth/introspect`, the language-neutral contract documented in
//! `docs/external-integration/auth-introspection.md`. The credential
//! introspects itself: it is forwarded in the header form it arrived in.
//!
//! Active results are cached in a bounded map keyed by SHA-256 of the
//! credential, for at most the configured TTL (≤ 60 s) and never past the
//! credential's own `exp`. Inactive results and errors are never cached.
//! Revocation latency is therefore the TTL. Every failure is fail-closed.
//!
//! The resolved end client's IP is forwarded as `X-Forwarded-For` (with the edge secret) so the endpoint's
//! per-IP rate limit applies per client, not to this server's pod IP (which
//! would let one heavy client spend every Flight user's budget).

use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::sync::RwLock;
use tracing::{debug, warn};

use crate::config::AuthConfig;

/// Introspection contract major version this client understands.
pub const SUPPORTED_CONTRACT_VERSION: &str = "1";

const SERVICE_KEY_PREFIX: &str = "sk_live_";
const PERSONAL_KEY_PREFIX: &str = "pk_live_";

/// A credential presented by a client, in the header form it arrived in.
#[derive(Clone, PartialEq, Eq)]
pub enum Credential {
    /// `Authorization: Bearer <jwt>`
    Bearer(String),
    /// `X-API-Key: <key>` or `Authorization: Bearer sk_live_/pk_live_…`
    ApiKey(String),
}

impl std::fmt::Debug for Credential {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // Never print the secret.
        match self {
            Self::Bearer(_) => f.write_str("Credential::Bearer(<redacted>)"),
            Self::ApiKey(_) => f.write_str("Credential::ApiKey(<redacted>)"),
        }
    }
}

impl Credential {
    /// Extract a credential from header values. `X-API-Key` wins; a bearer
    /// value carrying an API-key prefix is an API key, anything else a JWT.
    pub fn from_headers(authorization: Option<&str>, x_api_key: Option<&str>) -> Option<Self> {
        if let Some(key) = x_api_key.map(str::trim).filter(|k| !k.is_empty()) {
            return Some(Self::ApiKey(key.to_string()));
        }
        let token = authorization?.strip_prefix("Bearer ")?.trim();
        if token.is_empty() {
            return None;
        }
        if token.starts_with(SERVICE_KEY_PREFIX) || token.starts_with(PERSONAL_KEY_PREFIX) {
            Some(Self::ApiKey(token.to_string()))
        } else {
            Some(Self::Bearer(token.to_string()))
        }
    }

    /// The raw secret.
    pub fn secret(&self) -> &str {
        match self {
            Self::Bearer(s) | Self::ApiKey(s) => s,
        }
    }

    /// The bearer JWT, if this is one.
    pub fn bearer_token(&self) -> Option<&str> {
        match self {
            Self::Bearer(s) => Some(s),
            Self::ApiKey(_) => None,
        }
    }

    fn cache_key(&self) -> [u8; 32] {
        Sha256::digest(self.secret().as_bytes()).into()
    }
}

/// The principal an active credential resolved to.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Principal {
    /// Catalyst principal id (user or service account)
    pub sub: String,
    /// `user` or `service_account`
    pub principal_type: String,
    pub email: String,
    pub is_super_admin: bool,
    pub group_ids: Vec<String>,
    pub group_names: Vec<String>,
    /// `jwt`, `service_key` or `personal_key`
    pub token_type: String,
    /// Effective access level per module (`reader`, `contributor`, `admin`);
    /// a module the principal has no access to is absent. Super admins may
    /// have an empty map: check `is_super_admin` first.
    pub permissions: HashMap<String, String>,
}

impl Principal {
    /// Whether the principal may read lake data: super admin, or `query`
    /// module access of reader or above (CAT-253).
    pub fn can_read_lake(&self) -> bool {
        self.is_super_admin
            || matches!(
                self.permissions.get("query").map(String::as_str),
                Some("reader" | "contributor" | "admin")
            )
    }
}

/// Why introspection could not produce an answer (always fail-closed).
#[derive(Debug, thiserror::Error)]
pub enum IntrospectionError {
    #[error("introspection endpoint unreachable")]
    Transport,
    #[error("introspection endpoint returned HTTP {0}")]
    Status(u16),
    #[error("introspection response malformed")]
    Malformed,
    #[error("unsupported introspection contract version")]
    UnsupportedVersion,
}

#[derive(Debug, Deserialize)]
struct GroupRef {
    id: String,
    name: String,
}

#[derive(Debug, Deserialize)]
struct IntrospectionResponse {
    active: bool,
    #[serde(default)]
    ver: Option<String>,
    #[serde(default)]
    sub: Option<String>,
    #[serde(default)]
    principal_type: Option<String>,
    #[serde(default)]
    email: Option<String>,
    #[serde(default)]
    is_super_admin: bool,
    #[serde(default)]
    groups: Vec<GroupRef>,
    #[serde(default)]
    token_type: Option<String>,
    #[serde(default)]
    permissions: HashMap<String, String>,
    #[serde(default)]
    exp: Option<i64>,
}

impl IntrospectionResponse {
    /// `Ok(None)` for inactive, `Ok(Some)` for a well-formed active result.
    fn into_principal(self) -> Result<Option<(Principal, Option<i64>)>, IntrospectionError> {
        if !self.active {
            return Ok(None);
        }
        if self.ver.as_deref() != Some(SUPPORTED_CONTRACT_VERSION) {
            return Err(IntrospectionError::UnsupportedVersion);
        }
        let sub = self
            .sub
            .filter(|s| !s.is_empty())
            .ok_or(IntrospectionError::Malformed)?;
        let principal = Principal {
            sub,
            principal_type: self.principal_type.ok_or(IntrospectionError::Malformed)?,
            email: self.email.unwrap_or_default(),
            is_super_admin: self.is_super_admin,
            group_ids: self.groups.iter().map(|g| g.id.clone()).collect(),
            group_names: self.groups.into_iter().map(|g| g.name).collect(),
            token_type: self.token_type.ok_or(IntrospectionError::Malformed)?,
            permissions: self.permissions,
        };
        Ok(Some((principal, self.exp)))
    }
}

struct CacheEntry {
    principal: Principal,
    expires_at: Instant,
}

/// Bounded, positive-only TTL cache keyed by SHA-256 of the credential.
pub struct IntrospectionCache {
    entries: RwLock<HashMap<[u8; 32], CacheEntry>>,
    ttl: Duration,
    max_entries: usize,
}

impl IntrospectionCache {
    pub fn new(ttl: Duration, max_entries: usize) -> Self {
        Self {
            entries: RwLock::new(HashMap::new()),
            ttl,
            max_entries: max_entries.max(1),
        }
    }

    async fn get(&self, key: &[u8; 32], now: Instant) -> Option<Principal> {
        let entries = self.entries.read().await;
        entries
            .get(key)
            .filter(|e| e.expires_at > now)
            .map(|e| e.principal.clone())
    }

    /// Cache an active result until `min(now + ttl, exp)`; skip if already expired.
    async fn insert(&self, key: [u8; 32], principal: Principal, exp: Option<i64>, now: Instant) {
        let mut lifetime = self.ttl;
        if let Some(exp) = exp {
            let remaining = exp - unix_now();
            if remaining <= 0 {
                return;
            }
            lifetime = lifetime.min(Duration::from_secs(remaining as u64));
        }
        let mut entries = self.entries.write().await;
        if entries.len() >= self.max_entries && !entries.contains_key(&key) {
            entries.retain(|_, e| e.expires_at > now);
            if entries.len() >= self.max_entries {
                let oldest = entries
                    .iter()
                    .min_by_key(|(_, e)| e.expires_at)
                    .map(|(k, _)| *k);
                if let Some(k) = oldest {
                    entries.remove(&k);
                }
            }
        }
        entries.insert(
            key,
            CacheEntry {
                principal,
                expires_at: now + lifetime,
            },
        );
    }

    #[cfg(test)]
    pub async fn len(&self) -> usize {
        self.entries.read().await.len()
    }
}

/// Header Traefik overwrites with the shared edge secret on public routes.
pub const EDGE_HEADER: &str = "x-catalyst-edge";

/// The end client's IP (CAT-204). `X-Forwarded-For` is honoured only when the
/// edge header matches the configured secret (constant-time); then the
/// RIGHT-most hop is used, because Traefik appends the real peer and anything
/// to its left was supplied by the caller. Otherwise (no secret configured,
/// header missing or wrong, garbled chain) the transport peer is returned.
/// Only well-formed IP addresses are ever returned.
pub fn client_ip(
    edge_header: Option<&str>,
    forwarded_for: Option<&str>,
    peer: Option<IpAddr>,
    edge_secret: Option<&str>,
) -> Option<IpAddr> {
    let attested = match (edge_header, edge_secret) {
        (Some(presented), Some(secret)) if !secret.is_empty() => {
            use subtle::ConstantTimeEq;
            presented.as_bytes().ct_eq(secret.as_bytes()).into()
        }
        _ => false,
    };
    if !attested {
        return peer;
    }
    forwarded_for
        .and_then(|v| v.rsplit(',').next())
        .and_then(|last| last.trim().parse::<IpAddr>().ok())
        .or(peer)
}

fn unix_now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// Idle pooled connections are dropped well before the api's uvicorn keep-alive
/// (5 s) closes them server-side; reusing a server-closed socket fails the
/// request and, fail-closed, denies the caller (CAT-267).
const POOL_IDLE_TIMEOUT: Duration = Duration::from_secs(2);

/// HTTP client for `POST /auth/introspect` with a bounded local cache.
pub struct IntrospectionClient {
    http: reqwest::Client,
    url: String,
    /// Shared edge secret forwarded with the resolved client IP so the api
    /// honours it (`EDGE_PROXY_SECRET`); never logged.
    edge_secret: Option<String>,
    cache: IntrospectionCache,
    /// Per-credential single-flight locks: concurrent cache misses for one
    /// credential wait for a single upstream call instead of stampeding the api.
    inflight: tokio::sync::Mutex<HashMap<[u8; 32], Arc<tokio::sync::Mutex<()>>>>,
}

impl IntrospectionClient {
    pub fn new(config: &AuthConfig) -> anyhow::Result<Self> {
        let http = reqwest::Client::builder()
            .timeout(Duration::from_millis(config.introspection_timeout_ms))
            .pool_idle_timeout(POOL_IDLE_TIMEOUT)
            .build()?;
        Ok(Self {
            http,
            url: config.introspection_url.clone(),
            edge_secret: config.edge_proxy_secret.clone().filter(|s| !s.is_empty()),
            cache: IntrospectionCache::new(
                Duration::from_secs(config.introspection_cache_ttl_seconds),
                config.introspection_cache_max_entries,
            ),
            inflight: tokio::sync::Mutex::new(HashMap::new()),
        })
    }

    pub fn edge_secret(&self) -> Option<&str> {
        self.edge_secret.as_deref()
    }

    /// Resolve a credential: `Ok(Some)` active, `Ok(None)` inactive, `Err` unavailable.
    ///
    /// `client_ip` is the end client's address, forwarded for rate limiting.
    pub async fn introspect(
        &self,
        credential: &Credential,
        client_ip: Option<IpAddr>,
    ) -> Result<Option<Principal>, IntrospectionError> {
        self.introspect_at(credential, client_ip, Instant::now())
            .await
    }

    async fn introspect_at(
        &self,
        credential: &Credential,
        client_ip: Option<IpAddr>,
        now: Instant,
    ) -> Result<Option<Principal>, IntrospectionError> {
        let key = credential.cache_key();
        if let Some(principal) = self.cache.get(&key, now).await {
            debug!("Introspection cache hit");
            return Ok(Some(principal));
        }

        // Single-flight: one upstream call per credential at a time; the others
        // wait, then find the fresh entry in the cache.
        let lock = {
            let mut inflight = self.inflight.lock().await;
            inflight.entry(key).or_default().clone()
        };
        let result = {
            let _guard = lock.lock().await;
            match self.cache.get(&key, now).await {
                Some(principal) => Ok(Some(principal)),
                None => self.fetch(credential, client_ip, key, now).await,
            }
        };
        {
            let mut inflight = self.inflight.lock().await;
            // Only the map and this call still hold the lock: nobody is waiting.
            if Arc::strong_count(&lock) == 2 {
                inflight.remove(&key);
            }
        }
        result
    }

    /// Send the request, retrying once if the connection itself failed (e.g. a
    /// pooled socket the server already closed). Still fail-closed afterwards.
    async fn send_with_retry(
        &self,
        credential: &Credential,
        client_ip: Option<IpAddr>,
    ) -> Result<reqwest::Response, IntrospectionError> {
        let build = || {
            let request = match credential {
                Credential::Bearer(t) => self.http.post(&self.url).bearer_auth(t),
                Credential::ApiKey(k) => self.http.post(&self.url).header("X-API-Key", k),
            };
            match (client_ip, &self.edge_secret) {
                (Some(ip), Some(secret)) => request
                    .header("X-Forwarded-For", ip.to_string())
                    .header("X-Catalyst-Edge", secret),
                (Some(ip), None) => request.header("X-Forwarded-For", ip.to_string()),
                (None, _) => request,
            }
        };
        match build().send().await {
            Ok(response) => Ok(response),
            Err(e) if !e.is_timeout() && (e.is_connect() || e.is_request()) => {
                debug!(
                    "Introspection connection failed ({}); retrying once",
                    e.without_url()
                );
                build().send().await.map_err(|e| {
                    warn!(
                        "Introspection request failed after retry: {}",
                        e.without_url()
                    );
                    IntrospectionError::Transport
                })
            }
            Err(e) => {
                warn!("Introspection request failed: {}", e.without_url());
                Err(IntrospectionError::Transport)
            }
        }
    }

    async fn fetch(
        &self,
        credential: &Credential,
        client_ip: Option<IpAddr>,
        key: [u8; 32],
        now: Instant,
    ) -> Result<Option<Principal>, IntrospectionError> {
        let response = self.send_with_retry(credential, client_ip).await?;
        let status = response.status();
        if !status.is_success() {
            warn!("Introspection endpoint returned HTTP {}", status.as_u16());
            return Err(IntrospectionError::Status(status.as_u16()));
        }
        let body: IntrospectionResponse = response
            .json()
            .await
            .map_err(|_| IntrospectionError::Malformed)?;

        match body.into_principal()? {
            Some((principal, exp)) => {
                self.cache.insert(key, principal.clone(), exp, now).await;
                Ok(Some(principal))
            }
            None => Ok(None),
        }
    }

    #[cfg(test)]
    fn cache(&self) -> &IntrospectionCache {
        &self.cache
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{extract::State, http::HeaderMap, routing::post, Json, Router};
    use serde_json::{json, Value};
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;

    const SK: &str = "sk_live_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const PK: &str = "pk_live_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    const JWT: &str = "eyJ.good.jwt";

    #[derive(Clone, Default)]
    struct Mock {
        calls: Arc<AtomicUsize>,
        status: Arc<std::sync::Mutex<u16>>,
        ver: Arc<std::sync::Mutex<String>>,
        forwarded_for: Arc<std::sync::Mutex<Option<String>>>,
        edge: Arc<std::sync::Mutex<Option<String>>>,
        delay_ms: Arc<std::sync::Mutex<u64>>,
    }

    fn active(token_type: &str, sub: &str, ver: &str) -> Value {
        json!({
            "active": true, "ver": ver, "token_type": token_type, "sub": sub,
            "principal_type": if token_type == "service_key" { "service_account" } else { "user" },
            "email": "ada@x.test", "is_super_admin": false,
            "groups": [{"id": "g1", "name": "analysts"}],
            "permissions": {"query": "reader"}, "scope": "query:read",
            "exp": unix_now() + 3600,
        })
    }

    async fn handler(
        State(m): State<Mock>,
        headers: HeaderMap,
    ) -> (axum::http::StatusCode, Json<Value>) {
        m.calls.fetch_add(1, Ordering::SeqCst);
        let delay = *m.delay_ms.lock().unwrap();
        if delay > 0 {
            tokio::time::sleep(Duration::from_millis(delay)).await;
        }
        *m.forwarded_for.lock().unwrap() = headers
            .get("x-forwarded-for")
            .and_then(|v| v.to_str().ok())
            .map(String::from);
        *m.edge.lock().unwrap() = headers
            .get("x-catalyst-edge")
            .and_then(|v| v.to_str().ok())
            .map(String::from);
        let status = *m.status.lock().unwrap();
        let code = axum::http::StatusCode::from_u16(status).unwrap();
        let ver = m.ver.lock().unwrap().clone();
        let api_key = headers.get("x-api-key").and_then(|v| v.to_str().ok());
        let bearer = headers
            .get("authorization")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.strip_prefix("Bearer "));
        let body = match (api_key, bearer) {
            (Some(SK), None) => active("service_key", "svc-1", &ver),
            (Some(PK), None) => active("personal_key", "user-2", &ver),
            (None, Some(JWT)) => active("jwt", "user-1", &ver),
            _ => json!({"active": false}),
        };
        (code, Json(body))
    }

    async fn mock_server() -> (String, Mock) {
        let mock = Mock::default();
        *mock.status.lock().unwrap() = 200;
        *mock.ver.lock().unwrap() = "1".to_string();
        let app = Router::new()
            .route("/auth/introspect", post(handler))
            .with_state(mock.clone());
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        (format!("http://{}/auth/introspect", addr), mock)
    }

    fn client(url: &str, ttl_secs: u64, max: usize) -> IntrospectionClient {
        let config = AuthConfig {
            introspection_url: url.to_string(),
            introspection_cache_ttl_seconds: ttl_secs,
            introspection_cache_max_entries: max,
            introspection_timeout_ms: 2_000,
            ..AuthConfig::default()
        };
        IntrospectionClient::new(&config).unwrap()
    }

    #[test]
    fn credential_from_headers() {
        assert_eq!(
            Credential::from_headers(None, Some(SK)),
            Some(Credential::ApiKey(SK.into()))
        );
        assert_eq!(
            Credential::from_headers(Some(&format!("Bearer {PK}")), None),
            Some(Credential::ApiKey(PK.into()))
        );
        assert_eq!(
            Credential::from_headers(Some("Bearer eyJ.x.y"), None),
            Some(Credential::Bearer("eyJ.x.y".into()))
        );
        // X-API-Key wins over Authorization.
        assert_eq!(
            Credential::from_headers(Some("Bearer eyJ.x.y"), Some(SK)),
            Some(Credential::ApiKey(SK.into()))
        );
        assert_eq!(Credential::from_headers(Some("Basic abc"), None), None);
        assert_eq!(Credential::from_headers(Some("Bearer "), None), None);
        assert_eq!(Credential::from_headers(None, Some("  ")), None);
        assert_eq!(Credential::from_headers(None, None), None);
    }

    #[test]
    fn credential_debug_redacts_secret() {
        let shown = format!("{:?}", Credential::ApiKey(SK.into()));
        assert!(!shown.contains("sk_live_"));
    }

    #[tokio::test]
    async fn active_for_all_three_credential_types() {
        let (url, _) = mock_server().await;
        let c = client(&url, 30, 100);
        let jwt = c
            .introspect(&Credential::Bearer(JWT.into()), None)
            .await
            .unwrap()
            .unwrap();
        assert_eq!(
            (jwt.sub.as_str(), jwt.token_type.as_str()),
            ("user-1", "jwt")
        );
        assert_eq!(jwt.group_ids, vec!["g1"]);
        assert_eq!(jwt.group_names, vec!["analysts"]);
        assert_eq!(
            jwt.permissions.get("query").map(String::as_str),
            Some("reader")
        );
        assert!(jwt.can_read_lake());
        let sk = c
            .introspect(&Credential::ApiKey(SK.into()), None)
            .await
            .unwrap()
            .unwrap();
        assert_eq!(
            (sk.sub.as_str(), sk.principal_type.as_str()),
            ("svc-1", "service_account")
        );
        let pk = c
            .introspect(&Credential::ApiKey(PK.into()), None)
            .await
            .unwrap()
            .unwrap();
        assert_eq!(pk.token_type, "personal_key");
    }

    #[tokio::test]
    async fn inactive_is_none_and_never_cached() {
        let (url, mock) = mock_server().await;
        let c = client(&url, 30, 100);
        let bad = Credential::Bearer("eyJ.revoked".into());
        assert!(c.introspect(&bad, None).await.unwrap().is_none());
        assert!(c.introspect(&bad, None).await.unwrap().is_none());
        assert_eq!(mock.calls.load(Ordering::SeqCst), 2);
        assert_eq!(c.cache().len().await, 0);
    }

    #[tokio::test]
    async fn cache_hit_skips_the_endpoint() {
        let (url, mock) = mock_server().await;
        let c = client(&url, 30, 100);
        let cred = Credential::ApiKey(SK.into());
        let first = c.introspect(&cred, None).await.unwrap();
        let second = c.introspect(&cred, None).await.unwrap();
        assert_eq!(first, second);
        assert_eq!(mock.calls.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn cache_expires_after_ttl() {
        let (url, mock) = mock_server().await;
        let c = client(&url, 30, 100);
        let cred = Credential::ApiKey(SK.into());
        let t0 = Instant::now();
        c.introspect_at(&cred, None, t0).await.unwrap();
        c.introspect_at(&cred, None, t0 + Duration::from_secs(29))
            .await
            .unwrap();
        assert_eq!(mock.calls.load(Ordering::SeqCst), 1);
        c.introspect_at(&cred, None, t0 + Duration::from_secs(31))
            .await
            .unwrap();
        assert_eq!(mock.calls.load(Ordering::SeqCst), 2);
    }

    #[tokio::test]
    async fn cache_never_outlives_credential_exp() {
        let cache = IntrospectionCache::new(Duration::from_secs(60), 10);
        let p = Principal {
            sub: "u".into(),
            principal_type: "user".into(),
            email: String::new(),
            is_super_admin: false,
            group_ids: vec![],
            group_names: vec![],
            token_type: "jwt".into(),
            permissions: Default::default(),
        };
        let now = Instant::now();
        cache
            .insert([1; 32], p.clone(), Some(unix_now() + 5), now)
            .await;
        assert!(cache
            .get(&[1; 32], now + Duration::from_secs(4))
            .await
            .is_some());
        assert!(cache
            .get(&[1; 32], now + Duration::from_secs(6))
            .await
            .is_none());
        // Already-expired credentials are not cached at all.
        cache.insert([2; 32], p, Some(unix_now() - 1), now).await;
        assert!(cache.get(&[2; 32], now).await.is_none());
    }

    #[tokio::test]
    async fn cache_is_bounded() {
        let cache = IntrospectionCache::new(Duration::from_secs(30), 2);
        let p = Principal {
            sub: "u".into(),
            principal_type: "user".into(),
            email: String::new(),
            is_super_admin: false,
            group_ids: vec![],
            group_names: vec![],
            token_type: "jwt".into(),
            permissions: Default::default(),
        };
        let now = Instant::now();
        for i in 0..5u8 {
            cache
                .insert(
                    [i; 32],
                    p.clone(),
                    None,
                    now + Duration::from_millis(i as u64),
                )
                .await;
        }
        assert_eq!(cache.len().await, 2);
        // The newest entries survive.
        assert!(cache.get(&[4; 32], now).await.is_some());
        assert!(cache.get(&[0; 32], now).await.is_none());
    }

    #[tokio::test]
    async fn endpoint_errors_fail_closed_and_are_not_cached() {
        let (url, mock) = mock_server().await;
        let c = client(&url, 30, 100);
        *mock.status.lock().unwrap() = 503;
        let cred = Credential::ApiKey(SK.into());
        assert!(matches!(
            c.introspect(&cred, None).await,
            Err(IntrospectionError::Status(503))
        ));
        assert_eq!(c.cache().len().await, 0);
        *mock.status.lock().unwrap() = 429;
        assert!(matches!(
            c.introspect(&cred, None).await,
            Err(IntrospectionError::Status(429))
        ));
    }

    #[tokio::test]
    async fn unsupported_contract_version_fails_closed() {
        let (url, mock) = mock_server().await;
        *mock.ver.lock().unwrap() = "2".to_string();
        let c = client(&url, 30, 100);
        let r = c.introspect(&Credential::Bearer(JWT.into()), None).await;
        assert!(matches!(r, Err(IntrospectionError::UnsupportedVersion)));
    }

    #[tokio::test]
    async fn unreachable_endpoint_fails_closed() {
        let c = client("http://127.0.0.1:1/auth/introspect", 30, 100);
        let r = c.introspect(&Credential::ApiKey(SK.into()), None).await;
        assert!(matches!(r, Err(IntrospectionError::Transport)));
    }

    #[tokio::test]
    async fn end_client_ip_is_forwarded() {
        let (url, mock) = mock_server().await;
        let c = client(&url, 30, 100);
        let ip: IpAddr = "203.0.113.7".parse().unwrap();
        c.introspect(&Credential::ApiKey(SK.into()), Some(ip))
            .await
            .unwrap();
        assert_eq!(
            mock.forwarded_for.lock().unwrap().as_deref(),
            Some("203.0.113.7")
        );
    }

    const EDGE: &str = "edge-secret";

    #[test]
    fn client_ip_trusts_xff_only_with_matching_edge_header() {
        let peer: IpAddr = "10.0.0.9".parse().unwrap();
        let ip = |edge, xff, peer, secret| client_ip(edge, xff, peer, secret);
        // Attested: right-most hop (Traefik appends), never the forgeable left-most.
        assert_eq!(
            ip(
                Some(EDGE),
                Some("198.51.100.1, 203.0.113.7"),
                Some(peer),
                Some(EDGE)
            ),
            "203.0.113.7".parse().ok()
        );
        // Missing / wrong header or no configured secret: peer.
        assert_eq!(
            ip(None, Some("203.0.113.7"), Some(peer), Some(EDGE)),
            Some(peer)
        );
        assert_eq!(
            ip(Some("nope"), Some("203.0.113.7"), Some(peer), Some(EDGE)),
            Some(peer)
        );
        assert_eq!(
            ip(Some(EDGE), Some("203.0.113.7"), Some(peer), None),
            Some(peer)
        );
        assert_eq!(
            ip(Some(""), Some("203.0.113.7"), Some(peer), Some("")),
            Some(peer)
        );
        // Garbled chain falls back to the peer; no peer and nothing trusted is None.
        assert_eq!(
            ip(
                Some(EDGE),
                Some("not-an-ip\r\nX-Evil: 1"),
                Some(peer),
                Some(EDGE)
            ),
            Some(peer)
        );
        assert_eq!(
            ip(Some(EDGE), Some("1.2.3.4, junk"), Some(peer), Some(EDGE)),
            Some(peer)
        );
        assert_eq!(ip(None, None, Some(peer), Some(EDGE)), Some(peer));
        assert_eq!(
            ip(Some(EDGE), Some("2001:db8::1"), None, Some(EDGE)),
            "2001:db8::1".parse().ok()
        );
        assert_eq!(ip(None, None, None, None), None);
    }

    #[tokio::test]
    async fn edge_secret_is_forwarded_with_the_resolved_ip() {
        let (url, mock) = mock_server().await;
        let mut c = client(&url, 30, 100);
        c.edge_secret = Some(EDGE.to_string());
        let ip: IpAddr = "203.0.113.7".parse().unwrap();
        c.introspect(&Credential::ApiKey(SK.into()), Some(ip))
            .await
            .unwrap();
        assert_eq!(mock.edge.lock().unwrap().as_deref(), Some(EDGE));
        assert_eq!(
            mock.forwarded_for.lock().unwrap().as_deref(),
            Some("203.0.113.7")
        );
    }

    #[tokio::test]
    async fn no_edge_header_without_configured_secret() {
        let (url, mock) = mock_server().await;
        let c = client(&url, 30, 100);
        let ip: IpAddr = "203.0.113.7".parse().unwrap();
        c.introspect(&Credential::ApiKey(SK.into()), Some(ip))
            .await
            .unwrap();
        assert_eq!(mock.edge.lock().unwrap().as_deref(), None);
    }

    #[test]
    fn active_response_without_sub_is_malformed() {
        let r: IntrospectionResponse = serde_json::from_value(
            json!({"active": true, "ver": "1", "principal_type": "user", "token_type": "jwt"}),
        )
        .unwrap();
        assert!(matches!(
            r.into_principal(),
            Err(IntrospectionError::Malformed)
        ));
    }

    /// CAT-267: concurrent misses for one credential make exactly one call.
    #[tokio::test]
    async fn concurrent_misses_are_single_flight() {
        let (url, mock) = mock_server().await;
        *mock.delay_ms.lock().unwrap() = 150;
        let c = Arc::new(client(&url, 30, 100));
        let tasks: Vec<_> = (0..20)
            .map(|_| {
                let c = c.clone();
                tokio::spawn(
                    async move { c.introspect(&Credential::Bearer(JWT.into()), None).await },
                )
            })
            .collect();
        for t in tasks {
            assert_eq!(t.await.unwrap().unwrap().unwrap().sub, "user-1");
        }
        assert_eq!(mock.calls.load(Ordering::SeqCst), 1);
        assert!(
            c.inflight.lock().await.is_empty(),
            "single-flight locks are cleaned up"
        );
    }

    /// Different credentials never wait on each other's single-flight lock.
    #[tokio::test]
    async fn different_credentials_resolve_independently() {
        let (url, mock) = mock_server().await;
        *mock.delay_ms.lock().unwrap() = 100;
        let c = Arc::new(client(&url, 30, 100));
        let (sk, pk) = (Credential::ApiKey(SK.into()), Credential::ApiKey(PK.into()));
        let (a, b) = tokio::join!(c.introspect(&sk, None), c.introspect(&pk, None));
        assert_eq!(a.unwrap().unwrap().sub, "svc-1");
        assert_eq!(b.unwrap().unwrap().sub, "user-2");
        assert_eq!(mock.calls.load(Ordering::SeqCst), 2);
    }

    /// A connection the server drops without answering (what a reused,
    /// server-closed keep-alive socket looks like) is retried once.
    #[tokio::test]
    async fn dropped_connection_is_retried_once() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let accepted = Arc::new(AtomicUsize::new(0));
        let counter = accepted.clone();
        tokio::spawn(async move {
            loop {
                let (mut sock, _) = listener.accept().await.unwrap();
                let n = counter.fetch_add(1, Ordering::SeqCst);
                let mut buf = vec![0u8; 8192];
                let _ = sock.read(&mut buf).await;
                if n == 0 {
                    drop(sock); // first connection: close without a response
                    continue;
                }
                let body = active("jwt", "user-1", "1").to_string();
                let resp = format!(
                    "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{}",
                    body.len(), body
                );
                let _ = sock.write_all(resp.as_bytes()).await;
            }
        });
        let c = client(&format!("http://{addr}/auth/introspect"), 30, 100);
        let principal = c
            .introspect(&Credential::Bearer(JWT.into()), None)
            .await
            .unwrap()
            .unwrap();
        assert_eq!(principal.sub, "user-1");
        assert_eq!(
            accepted.load(Ordering::SeqCst),
            2,
            "one failed attempt + one retry"
        );
    }
}
