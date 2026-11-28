//! Pluggable lake-read permission gate (CAT-253 mechanism).
//!
//! Every query entrypoint (HTTP `/query` and `/explain`, Flight `DoGet`,
//! `list_flights`, `get_schema`, `get_flight_info`) calls a [`LakeReadGate`]
//! with the caller and the table ids it references, before any data is read.
//! The shipped gate allows everything: the owner's decision on which
//! permissions (query:read / catalog:read) guard lake reads is still open and
//! wave 2 plugs the real check in by providing another implementation. Shield
//! remains the only read policy until then.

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
}
