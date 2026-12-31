//! Per-caller table visibility for Flight metadata calls (CAT-253).
//!
//! `list_flights`, `get_schema` and `get_flight_info` used to answer from the
//! catalog without asking Shield, so a table `DoGet` would refuse still showed
//! up (and its schema was readable). These helpers apply the same rule to
//! metadata: Shield deny (see `QueryExecutor::shield_denied_tables`) and the
//! pluggable [`LakeReadGate`] both hide a table (`not_found`, never revealing
//! that it exists).

use std::collections::HashSet;

use arrow_flight::FlightDescriptor;
use tokio::sync::RwLock;
use tonic::Status;
use tracing::warn;

use crate::flight::introspection::Principal;
use crate::lake_gate::{LakeReadGate, ReadScope};
use crate::query::executor::{QueryExecutor, NO_IDENTITY_DENIAL};
use crate::query::sql_parser::extract_table_references;

/// Table ids a descriptor refers to: its path, else the tables a SQL command
/// references, else a bare table identifier given as the command.
pub fn descriptor_table_ids(descriptor: &FlightDescriptor) -> Vec<String> {
    if !descriptor.path.is_empty() {
        return vec![descriptor.path.join(".")];
    }
    let Ok(cmd) = std::str::from_utf8(&descriptor.cmd) else {
        return vec![];
    };
    let cmd = cmd.trim();
    let cmd = cmd.strip_prefix("sql:").unwrap_or(cmd).trim();
    let refs = extract_table_references(cmd);
    if !refs.is_empty() {
        return refs;
    }
    if !cmd.is_empty() && !cmd.contains(char::is_whitespace) {
        return vec![cmd.to_string()];
    }
    vec![]
}

/// gRPC status for a policy-evaluation failure (identity missing, Shield down).
pub fn policy_status(e: &anyhow::Error) -> Status {
    let msg = e.to_string();
    if msg == NO_IDENTITY_DENIAL || msg.starts_with("Access denied") {
        Status::permission_denied(msg)
    } else {
        warn!("Policy evaluation failed for a metadata call: {msg}");
        Status::unavailable("Data policy evaluation unavailable")
    }
}

/// The subset of `table_ids` the caller may see, in order. Errors only when
/// policy evaluation itself fails (fail closed).
pub async fn filter_visible(
    executor: &RwLock<QueryExecutor>,
    gate: &dyn LakeReadGate,
    principal: Option<&Principal>,
    token: Option<&str>,
    table_ids: Vec<String>,
) -> Result<Vec<String>, Status> {
    let denied: HashSet<String> = executor
        .read()
        .await
        .shield_denied_tables(token, principal, &table_ids)
        .await
        .map_err(|e| policy_status(&e))?;
    let mut visible = Vec::with_capacity(table_ids.len());
    for id in table_ids {
        if denied.contains(&id) {
            continue;
        }
        if gate
            .check(principal, ReadScope::Tables(std::slice::from_ref(&id)))
            .await
            .is_ok()
        {
            visible.push(id);
        }
    }
    Ok(visible)
}

/// Every table in `table_ids` must be visible; otherwise `not_found` (the same
/// answer as a table that does not exist).
pub async fn ensure_visible(
    executor: &RwLock<QueryExecutor>,
    gate: &dyn LakeReadGate,
    principal: Option<&Principal>,
    token: Option<&str>,
    table_ids: &[String],
) -> Result<(), Status> {
    if table_ids.is_empty() {
        return Ok(());
    }
    let visible = filter_visible(executor, gate, principal, token, table_ids.to_vec()).await?;
    match table_ids.iter().find(|t| !visible.contains(t)) {
        Some(hidden) => Err(Status::not_found(format!("Table not found: {hidden}"))),
        None => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lake_gate::testing::RecordingGate;
    use std::sync::Arc;

    fn executor() -> Arc<RwLock<QueryExecutor>> {
        let config = crate::config::Config::default();
        let catalog = Arc::new(
            crate::catalog::RestCatalogClient::from_config_and_env(&config.catalog).unwrap(),
        );
        Arc::new(RwLock::new(QueryExecutor::new(catalog, &config).unwrap()))
    }

    fn user() -> Principal {
        Principal {
            sub: "u-1".into(),
            principal_type: "user".into(),
            email: String::new(),
            is_super_admin: false,
            group_ids: vec![],
            group_names: vec![],
            token_type: "jwt".into(),
            permissions: Default::default(),
        }
    }

    #[test]
    fn descriptor_ids_from_path_sql_and_bare_command() {
        let path = FlightDescriptor::new_path(vec!["c".into(), "n".into(), "t".into()]);
        assert_eq!(descriptor_table_ids(&path), vec!["c.n.t"]);
        let sql = FlightDescriptor::new_cmd("sql:SELECT * FROM c.n.a JOIN c.n.b ON 1=1");
        let mut ids = descriptor_table_ids(&sql);
        ids.sort();
        assert_eq!(ids, vec!["c.n.a", "c.n.b"]);
        assert_eq!(
            descriptor_table_ids(&FlightDescriptor::new_cmd("c.n.t")),
            vec!["c.n.t"]
        );
        assert!(descriptor_table_ids(&FlightDescriptor::new_cmd("  ")).is_empty());
    }

    #[tokio::test]
    async fn gate_denial_hides_tables_from_listing_and_lookup() {
        let ex = executor();
        let gate = RecordingGate {
            denied: vec!["c.n.secret".into()],
            ..Default::default()
        };
        let ids: Vec<String> = ["c.n.a", "c.n.secret", "c.n.b"].map(String::from).to_vec();
        let visible = filter_visible(&ex, &gate, Some(&user()), None, ids)
            .await
            .unwrap();
        assert_eq!(visible, vec!["c.n.a", "c.n.b"]);

        let err = ensure_visible(&ex, &gate, Some(&user()), None, &["c.n.secret".into()])
            .await
            .unwrap_err();
        assert_eq!(err.code(), tonic::Code::NotFound);
        assert!(
            ensure_visible(&ex, &gate, Some(&user()), None, &["c.n.a".into()])
                .await
                .is_ok()
        );
        // The gate saw the caller and each table.
        let calls = gate.calls.lock().unwrap();
        assert!(calls.iter().all(|(who, _)| who.as_deref() == Some("u-1")));
    }

    #[tokio::test]
    async fn permission_gate_empties_listing_for_callers_without_query_access() {
        use crate::lake_gate::{GbacMode, PermissionLakeGate};
        let ex = executor();
        let ids = || ["c.n.a", "c.n.b"].map(String::from).to_vec();
        let enforce = PermissionLakeGate::new(GbacMode::Enforce);

        // No query access (e.g. a service key without the module): nothing listed.
        let none = user();
        assert!(filter_visible(&ex, &enforce, Some(&none), None, ids())
            .await
            .unwrap()
            .is_empty());
        let err = ensure_visible(&ex, &enforce, Some(&none), None, &["c.n.a".into()])
            .await
            .unwrap_err();
        assert_eq!(err.code(), tonic::Code::NotFound);

        // Reader sees everything; so does a super admin with no module grants.
        let mut reader = user();
        reader.permissions.insert("query".into(), "reader".into());
        assert_eq!(
            filter_visible(&ex, &enforce, Some(&reader), None, ids())
                .await
                .unwrap()
                .len(),
            2
        );
        let mut admin = user();
        admin.is_super_admin = true;
        assert_eq!(
            filter_visible(&ex, &enforce, Some(&admin), None, ids())
                .await
                .unwrap()
                .len(),
            2
        );

        // Audit mode lists everything for the denied caller (and counts).
        let audit = PermissionLakeGate::new(GbacMode::Audit);
        assert_eq!(
            filter_visible(&ex, &audit, Some(&none), None, ids())
                .await
                .unwrap()
                .len(),
            2
        );
        assert!(audit.would_deny_total() >= 1);
    }

    #[test]
    fn policy_failures_map_to_grpc_codes() {
        let denied = anyhow::anyhow!("{}", NO_IDENTITY_DENIAL);
        assert_eq!(policy_status(&denied).code(), tonic::Code::PermissionDenied);
        let down = anyhow::anyhow!("Shield unreachable (connection refused) with details");
        let status = policy_status(&down);
        assert_eq!(status.code(), tonic::Code::Unavailable);
        assert!(!status.message().contains("connection refused"));
    }
}
