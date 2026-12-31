//! Arrow Flight `DoPut`: append Arrow data to an Iceberg table (CAT-165).
//!
//! Off unless `FLIGHT_PUT_ENABLED=true`. Append only, strict schema, one Iceberg
//! commit per upload. The table is loaded with the server's catalog identity,
//! like a query, but the commit carries the CALLER's credential: the REST
//! catalog decides whether they may write, never this server's own rights.

pub mod commit;
pub mod descriptor;
pub mod events;
pub mod metrics;
pub mod schema;
pub mod upload_end;
pub mod writer;

use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result};
use tokio::sync::Semaphore;

use crate::flight::introspection::Principal;

const MIB: usize = 1024 * 1024;

/// Limits for uploads. The defaults are sized for a pod that also runs queries.
#[derive(Debug, Clone)]
pub struct PutConfig {
    pub enabled: bool,
    /// Decoded bytes one upload may carry (`FLIGHT_PUT_MAX_MB`).
    pub max_bytes: usize,
    /// The same for partitioned tables, where every open partition keeps its
    /// own row group in memory (`FLIGHT_PUT_PARTITIONED_MAX_MB`).
    pub max_partitioned_bytes: usize,
    /// Partitions one upload may write to (`FLIGHT_PUT_MAX_PARTITIONS`).
    pub max_partitions: usize,
    pub max_rows: usize,
    pub target_file_bytes: usize,
    /// Row group ceiling: what an open data file buffers.
    pub max_row_group_bytes: usize,
    pub max_concurrent: usize,
    /// Longest wait for the client's next message.
    pub idle_timeout: Duration,
}

impl Default for PutConfig {
    fn default() -> Self {
        Self {
            enabled: false,
            max_bytes: 2048 * MIB,
            max_partitioned_bytes: 256 * MIB,
            max_partitions: 100,
            max_rows: 50_000_000,
            target_file_bytes: 128 * MIB,
            max_row_group_bytes: 64 * MIB,
            max_concurrent: 2,
            idle_timeout: Duration::from_secs(60),
        }
    }
}

impl PutConfig {
    /// Read the settings. A malformed value is a startup error, not a default.
    pub fn from_env() -> Result<Self> {
        Self::from_lookup(|name| std::env::var(name).ok())
    }

    fn from_lookup(get: impl Fn(&str) -> Option<String>) -> Result<Self> {
        let positive = |name: &str, default: usize| -> Result<usize> {
            match get(name).filter(|v| !v.trim().is_empty()) {
                None => Ok(default),
                Some(v) => {
                    let n: usize = v
                        .trim()
                        .parse()
                        .with_context(|| format!("Invalid {name}"))?;
                    anyhow::ensure!(n > 0, "Invalid {name}: must be greater than zero");
                    Ok(n)
                }
            }
        };
        let megabytes = |name: &str, default: usize| -> Result<usize> {
            positive(name, default / MIB)?
                .checked_mul(MIB)
                .with_context(|| format!("Invalid {name}: too large"))
        };
        let enabled = match get("FLIGHT_PUT_ENABLED").unwrap_or_default().trim() {
            "true" => true,
            "" | "false" => false,
            other => anyhow::bail!("Invalid FLIGHT_PUT_ENABLED {other:?}: expected true or false"),
        };
        let d = Self::default();
        Ok(Self {
            enabled,
            max_bytes: megabytes("FLIGHT_PUT_MAX_MB", d.max_bytes)?,
            max_partitioned_bytes: megabytes(
                "FLIGHT_PUT_PARTITIONED_MAX_MB",
                d.max_partitioned_bytes,
            )?,
            max_partitions: positive("FLIGHT_PUT_MAX_PARTITIONS", d.max_partitions)?,
            max_rows: positive("FLIGHT_PUT_MAX_ROWS", d.max_rows)?,
            target_file_bytes: megabytes("FLIGHT_PUT_TARGET_FILE_MB", d.target_file_bytes)?,
            max_row_group_bytes: d.max_row_group_bytes,
            max_concurrent: positive("FLIGHT_PUT_MAX_CONCURRENT", d.max_concurrent)?,
            idle_timeout: Duration::from_secs(positive(
                "FLIGHT_PUT_IDLE_TIMEOUT_SECONDS",
                d.idle_timeout.as_secs() as usize,
            )? as u64),
        })
    }
}

/// Settings plus the upload slots shared by every connection.
#[derive(Clone)]
pub struct PutService {
    pub config: PutConfig,
    pub slots: Arc<Semaphore>,
}

impl PutService {
    pub fn new(config: PutConfig) -> Self {
        let slots = Arc::new(Semaphore::new(config.max_concurrent));
        Self { config, slots }
    }
}

/// Whether the caller may upload, checked before any data is accepted.
///
/// Needs contributor access to `ingestion` (what `/ingest` asks for) and to
/// `catalog` (what the commit route asks for). This only fails early: the REST
/// catalog checks the caller's credential again at commit time.
pub fn may_write(auth_enabled: bool, principal: Option<&Principal>) -> Result<(), &'static str> {
    if !auth_enabled {
        return Ok(());
    }
    let Some(p) = principal else {
        return Err("uploads need FLIGHT_AUTH_MODE=introspection");
    };
    let contributor = |module: &str| {
        matches!(
            p.permissions.get(module).map(String::as_str),
            Some("contributor" | "admin")
        )
    };
    if p.is_super_admin || (contributor("ingestion") && contributor("catalog")) {
        return Ok(());
    }
    Err("Access denied: uploads require contributor access to the ingestion and catalog modules")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn principal(perms: &[(&str, &str)]) -> Principal {
        Principal {
            sub: "u-1".into(),
            principal_type: "user".into(),
            email: String::new(),
            is_super_admin: false,
            group_ids: vec![],
            group_names: vec![],
            token_type: "jwt".into(),
            permissions: perms
                .iter()
                .map(|(k, v)| (k.to_string(), v.to_string()))
                .collect(),
        }
    }

    #[test]
    fn uploads_are_off_by_default_and_bad_settings_refuse_to_start() {
        assert!(!PutConfig::from_lookup(|_| None).unwrap().enabled);
        let with = |k: &'static str, v: &'static str| {
            PutConfig::from_lookup(move |n| (n == k).then(|| v.to_string()))
        };
        assert!(with("FLIGHT_PUT_ENABLED", "true").unwrap().enabled);
        assert!(with("FLIGHT_PUT_ENABLED", "yes").is_err());
        assert_eq!(with("FLIGHT_PUT_MAX_MB", "3").unwrap().max_bytes, 3 * MIB);
        assert!(with("FLIGHT_PUT_MAX_MB", "0").is_err());
        assert!(with("FLIGHT_PUT_MAX_ROWS", "lots").is_err());
    }

    #[test]
    fn writing_needs_contributor_on_both_modules() {
        let both = [("ingestion", "contributor"), ("catalog", "admin")];
        assert!(may_write(true, Some(&principal(&both))).is_ok());
        for perms in [
            &[][..],
            &[("ingestion", "contributor")],
            &[("catalog", "contributor")],
            &[("ingestion", "reader"), ("catalog", "contributor")],
            &[("query", "admin")],
        ] {
            assert!(
                may_write(true, Some(&principal(perms))).is_err(),
                "{perms:?}"
            );
        }
        let mut admin = principal(&[]);
        admin.is_super_admin = true;
        assert!(may_write(true, Some(&admin)).is_ok());
    }

    #[test]
    fn an_unidentified_caller_may_write_only_when_auth_is_off() {
        assert!(may_write(true, None).is_err());
        assert!(may_write(false, None).is_ok());
    }
}
