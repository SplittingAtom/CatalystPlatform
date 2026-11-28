//! Pluggable lake-read permission gate (CAT-253 mechanism).
//!
//! Every query entrypoint (HTTP `/query` and `/explain`, Flight `DoGet`,
//! `list_flights`, `get_schema`, `get_flight_info`) calls a [`LakeReadGate`]
//! with the caller and the table ids it references, before any data is read.
//! [`PermissionLakeGate`] implements the CAT-253 rule: lake reads need `query`
//! module access >= reader (super admins pass), read from the introspected
//! principal. Rollout switch (this server has no feature-flag client, so it is
//! an env var, mirroring the api flag `query_engine_gbac_enforced`):
//! `FLIGHT_LAKE_READ_GBAC=off|audit|enforce`, default `audit` (count would-denies
//! in `flight_lake_read_gbac_would_deny_total`, never block). Shield remains an
//! independent, additional read policy.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

use async_trait::async_trait;

use crate::flight::introspection::Principal;

/// Why a gate refused a read.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LakeReadDenied {
    pub reason: String,
}

impl std::fmt::Display for LakeReadDenied {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Access denied: {}", self.reason)
    }
}

impl std::error::Error for LakeReadDenied {}

/// Decides whether `principal` may read the referenced tables.
///
/// `principal` is `None` only when authentication is disabled or the
/// deprecated `local_jwt` mode is active (no introspected identity).
/// `table_ids` are `catalog.namespace.table` identifiers; an empty slice means
/// "the catalog listing itself" (list_flights).
#[async_trait]
pub trait LakeReadGate: Send + Sync {
    async fn check(
        &self,
        principal: Option<&Principal>,
        table_ids: &[String],
    ) -> Result<(), LakeReadDenied>;

    /// Prometheus text for this gate's counters (empty when it has none).
    fn render_prometheus(&self) -> String {
        String::new()
    }
}

/// The current gate: allows every read.
#[derive(Debug, Default, Clone, Copy)]
pub struct AllowAllGate;

#[async_trait]
impl LakeReadGate for AllowAllGate {
    async fn check(
        &self,
        _principal: Option<&Principal>,
        _table_ids: &[String],
    ) -> Result<(), LakeReadDenied> {
        Ok(())
    }
}

/// The gate the servers use unless another is supplied.
pub fn default_gate() -> Arc<dyn LakeReadGate> {
    Arc::new(AllowAllGate)
}

/// Rollout mode of [`PermissionLakeGate`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GbacMode {
    /// Rule not evaluated at all.
    Off,
    /// Rule evaluated; a would-deny is logged and counted, never blocked.
    Audit,
    /// Rule evaluated and enforced.
    Enforce,
}

impl GbacMode {
    /// Parse `off|audit|enforce` (case-insensitive). Unknown values are an
    /// error so a typo cannot silently weaken or disable the gate.
    pub fn parse(value: &str) -> Result<Self, String> {
        match value.trim().to_ascii_lowercase().as_str() {
            "off" => Ok(Self::Off),
            "audit" | "" => Ok(Self::Audit),
            "enforce" => Ok(Self::Enforce),
            other => Err(format!("FLIGHT_LAKE_READ_GBAC must be off|audit|enforce, got {other:?}")),
        }
    }
}

const MODE_ENV: &str = "FLIGHT_LAKE_READ_GBAC";
const DENY_MESSAGE: &str = "query access required: your account lacks reader access to the query module";

/// CAT-253: requires `query:reader`+ (or super admin) from the principal.
/// No principal (auth disabled / deprecated local_jwt) is allowed: there is no
/// identity to evaluate, mirroring the api where auth-off yields a full-access
/// anonymous user.
#[derive(Debug)]
pub struct PermissionLakeGate {
    mode: GbacMode,
    would_deny: AtomicU64,
}

impl PermissionLakeGate {
    pub fn new(mode: GbacMode) -> Self {
        Self { mode, would_deny: AtomicU64::new(0) }
    }

    /// Mode from `FLIGHT_LAKE_READ_GBAC` (default `audit`); an invalid value
    /// is a startup error.
    pub fn from_env() -> anyhow::Result<Self> {
        let raw = std::env::var(MODE_ENV).unwrap_or_default();
        let mode = GbacMode::parse(&raw).map_err(|e| anyhow::anyhow!(e))?;
        Ok(Self::new(mode))
    }

    pub fn mode(&self) -> GbacMode {
        self.mode
    }

    pub fn would_deny_total(&self) -> u64 {
        self.would_deny.load(Ordering::Relaxed)
    }
}

#[async_trait]
impl LakeReadGate for PermissionLakeGate {
    async fn check(
        &self,
        principal: Option<&Principal>,
        _table_ids: &[String],
    ) -> Result<(), LakeReadDenied> {
        if self.mode == GbacMode::Off {
            return Ok(());
        }
        let Some(p) = principal else { return Ok(()) };
        if p.can_read_lake() {
            return Ok(());
        }
        match self.mode {
            GbacMode::Enforce => {
                tracing::warn!("Lake read denied (query access required) principal={}", p.sub);
                Err(LakeReadDenied { reason: DENY_MESSAGE.to_string() })
            }
            _ => {
                self.would_deny.fetch_add(1, Ordering::Relaxed);
                tracing::warn!("Lake read would be denied (audit mode) principal={}", p.sub);
                Ok(())
            }
        }
    }

    fn render_prometheus(&self) -> String {
        format!(
            "# HELP flight_lake_read_gbac_would_deny_total Lake reads the query-access rule would deny (CAT-253).\n\
             # TYPE flight_lake_read_gbac_would_deny_total counter\n\
             flight_lake_read_gbac_would_deny_total{{engine=\"datafusion\"}} {}\n",
            self.would_deny_total()
        )
    }
}

#[cfg(test)]
pub mod testing {
    use super::*;
    use std::sync::Mutex;

    /// Denies any table id in `denied`; records every call.
    #[derive(Default)]
    pub struct RecordingGate {
        pub denied: Vec<String>,
        pub calls: Mutex<Vec<(Option<String>, Vec<String>)>>,
    }

    #[async_trait]
    impl LakeReadGate for RecordingGate {
        async fn check(
            &self,
            principal: Option<&Principal>,
            table_ids: &[String],
        ) -> Result<(), LakeReadDenied> {
            self.calls
                .lock()
                .unwrap()
                .push((principal.map(|p| p.sub.clone()), table_ids.to_vec()));
            match table_ids.iter().find(|t| self.denied.contains(t)) {
                Some(t) => Err(LakeReadDenied { reason: format!("no read access to {t}") }),
                None => Ok(()),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn default_gate_allows_everything() {
        let gate = default_gate();
        assert!(gate.check(None, &[]).await.is_ok());
        assert!(gate.check(None, &["c.n.t".to_string()]).await.is_ok());
    }

    fn principal(super_admin: bool, query: Option<&str>, token_type: &str) -> Principal {
        Principal {
            sub: "u1".into(),
            principal_type: "user".into(),
            email: "u@x.test".into(),
            is_super_admin: super_admin,
            group_ids: vec![],
            group_names: vec![],
            token_type: token_type.into(),
            permissions: query
                .map(|l| [("query".to_string(), l.to_string())].into())
                .unwrap_or_default(),
        }
    }

    fn ids() -> Vec<String> {
        vec!["c.n.t".to_string()]
    }

    #[tokio::test]
    async fn enforce_allows_reader_contributor_admin_and_super_admin() {
        let g = PermissionLakeGate::new(GbacMode::Enforce);
        for p in [
            principal(false, Some("reader"), "jwt"),
            principal(false, Some("contributor"), "jwt"),
            principal(false, Some("admin"), "jwt"),
            principal(true, None, "jwt"),
            principal(false, Some("reader"), "service_key"),
            principal(false, Some("reader"), "personal_key"),
        ] {
            assert!(g.check(Some(&p), &ids()).await.is_ok());
        }
        assert_eq!(g.would_deny_total(), 0);
    }

    #[tokio::test]
    async fn enforce_denies_none_and_unknown_levels_for_every_credential_type() {
        let g = PermissionLakeGate::new(GbacMode::Enforce);
        for p in [
            principal(false, None, "jwt"),
            principal(false, Some("none"), "jwt"),
            principal(false, None, "service_key"),
            principal(false, None, "personal_key"),
        ] {
            let err = g.check(Some(&p), &ids()).await.unwrap_err();
            assert!(err.to_string().contains("query access required"));
            // The listing itself is gated too.
            assert!(g.check(Some(&p), &[]).await.is_err());
        }
    }

    #[tokio::test]
    async fn audit_never_blocks_but_counts_would_denies() {
        let g = PermissionLakeGate::new(GbacMode::Audit);
        assert!(g.check(Some(&principal(false, None, "jwt")), &ids()).await.is_ok());
        assert!(g.check(Some(&principal(false, Some("reader"), "jwt")), &ids()).await.is_ok());
        assert_eq!(g.would_deny_total(), 1);
        assert!(g.render_prometheus().contains("flight_lake_read_gbac_would_deny_total{engine=\"datafusion\"} 1"));
    }

    #[tokio::test]
    async fn off_skips_the_rule_entirely() {
        let g = PermissionLakeGate::new(GbacMode::Off);
        assert!(g.check(Some(&principal(false, None, "jwt")), &ids()).await.is_ok());
        assert_eq!(g.would_deny_total(), 0);
    }

    #[tokio::test]
    async fn no_principal_is_allowed() {
        let g = PermissionLakeGate::new(GbacMode::Enforce);
        assert!(g.check(None, &ids()).await.is_ok());
    }

    #[test]
    fn mode_parsing_is_strict() {
        assert_eq!(GbacMode::parse("ENFORCE"), Ok(GbacMode::Enforce));
        assert_eq!(GbacMode::parse(""), Ok(GbacMode::Audit));
        assert_eq!(GbacMode::parse("off"), Ok(GbacMode::Off));
        assert!(GbacMode::parse("enforced").is_err());
    }
}
