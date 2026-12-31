//! Commit written files to the table through the Iceberg REST catalog.
//!
//! iceberg-rust's `Transaction` builds the snapshot and retries conflicts;
//! [`CallerCatalog`] is the catalog it talks to. Loads use the server's catalog
//! identity, as queries do. The commit uses only the caller's credential.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use async_trait::async_trait;
use iceberg::spec::DataFile;
use iceberg::table::Table;
use iceberg::transaction::{ApplyTransactionAction, Transaction};
use iceberg::{
    Catalog, Error, ErrorKind, Namespace, NamespaceIdent, Result, TableCommit, TableCreation,
    TableIdent, TableUpdate,
};
use uuid::Uuid;

use super::descriptor::PutDescriptor;
use crate::catalog::rest::CommitFailure;
use crate::catalog::RestCatalogClient;

/// Snapshot summary property naming the upload that made the snapshot.
pub const PUT_ID_PROPERTY: &str = "catalyst.flight-put-id";

/// How a commit ended when it did not succeed.
#[derive(Debug)]
pub enum CommitError {
    /// The caller may not write (or their credential expired meanwhile).
    Denied(String),
    /// Other writers kept winning, or the table changed shape meanwhile.
    Conflict(String),
    /// The catalog refused the commit.
    Rejected(String),
    /// No definite answer: the commit may have been applied, so the data files
    /// must stay where they are.
    Unknown(String),
}

#[derive(Debug, Default)]
struct Attempt {
    snapshot_id: Option<i64>,
    failure: Option<CommitError>,
}

pub struct CallerCatalog {
    client: Arc<RestCatalogClient>,
    target: PutDescriptor,
    token: Option<String>,
    /// Schema and partition spec the files were written for.
    layout: Mutex<Option<(i32, i32)>>,
    attempt: Mutex<Attempt>,
    /// The version the current attempt is based on.
    base: Mutex<Option<Table>>,
}

impl std::fmt::Debug for CallerCatalog {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // Never print the credential.
        f.debug_struct("CallerCatalog")
            .field("target", &self.target)
            .finish_non_exhaustive()
    }
}

fn unsupported<T>() -> Result<T> {
    Err(Error::new(
        ErrorKind::FeatureUnsupported,
        "not used by uploads",
    ))
}

fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl CallerCatalog {
    pub fn new(
        client: Arc<RestCatalogClient>,
        target: PutDescriptor,
        token: Option<String>,
    ) -> Self {
        Self {
            client,
            target,
            token,
            layout: Mutex::new(None),
            attempt: Mutex::new(Attempt::default()),
            base: Mutex::new(None),
        }
    }

    /// Load the table with its full metadata (the REST answer is trimmed).
    pub async fn load(&self) -> anyhow::Result<Table> {
        let d = &self.target;
        let loaded = self
            .client
            .load_table_with_token(&d.namespace, &d.table, self.token.as_deref())
            .await?;
        crate::query::executor::load_iceberg_table(
            &d.table_id(),
            &loaded.metadata_location,
            &loaded.config,
        )
        .await
    }

    /// Append `files` in one commit and return the new snapshot id.
    pub async fn append(
        &self,
        table: &Table,
        files: Vec<DataFile>,
        put_id: Uuid,
    ) -> std::result::Result<i64, CommitError> {
        let metadata = table.metadata();
        *lock(&self.layout) = Some((
            metadata.current_schema_id(),
            metadata.default_partition_spec_id(),
        ));

        let rejected = |e: Error| CommitError::Rejected(e.to_string());
        let tx = Transaction::new(table);
        let tx = tx
            .fast_append()
            // The file names carry a fresh UUID; skip reading every manifest.
            .with_check_duplicate(false)
            .set_snapshot_properties(HashMap::from([(
                PUT_ID_PROPERTY.to_string(),
                put_id.to_string(),
            )]))
            .add_data_files(files)
            .apply(tx)
            .map_err(rejected)?;
        let result = tx.commit(self).await;

        let attempt = std::mem::take(&mut *lock(&self.attempt));
        match (result, attempt.failure, attempt.snapshot_id) {
            (Ok(_), _, Some(id)) => Ok(id),
            (Ok(_), _, None) => Err(CommitError::Unknown("no snapshot was committed".into())),
            (Err(_), Some(CommitError::Unknown(why)), Some(id)) => {
                if self.was_applied(id).await {
                    Ok(id)
                } else {
                    Err(CommitError::Unknown(why))
                }
            }
            (Err(_), Some(failure), _) => Err(failure),
            // Failed before anything was sent to the catalog.
            (Err(e), None, _) => Err(CommitError::Rejected(e.to_string())),
        }
    }

    /// After an unclear answer: is the snapshot in the table? Only a yes counts;
    /// a commit may still be running when it is not there yet.
    async fn was_applied(&self, snapshot_id: i64) -> bool {
        for wait in [1, 3, 5] {
            tokio::time::sleep(Duration::from_secs(wait)).await;
            if let Ok(table) = self.load().await {
                if table.metadata().snapshot_by_id(snapshot_id).is_some() {
                    return true;
                }
            }
        }
        false
    }
}

#[async_trait]
impl Catalog for CallerCatalog {
    async fn load_table(&self, _: &TableIdent) -> Result<Table> {
        let table = self.load().await.map_err(|e| {
            Error::new(
                ErrorKind::Unexpected,
                format!("Cannot reload the table: {e}"),
            )
        })?;
        let now = (
            table.metadata().current_schema_id(),
            table.metadata().default_partition_spec_id(),
        );
        if lock(&self.layout).is_some_and(|written_for| written_for != now) {
            let why = "The table's schema or partitioning changed during the upload";
            lock(&self.attempt).failure = Some(CommitError::Conflict(why.into()));
            return Err(Error::new(ErrorKind::PreconditionFailed, why));
        }
        *lock(&self.base) = Some(table.clone());
        Ok(table)
    }

    async fn update_table(&self, mut commit: TableCommit) -> Result<Table> {
        let updates = commit.take_updates();
        let snapshot_id = updates.iter().find_map(|u| match u {
            TableUpdate::AddSnapshot { snapshot } => Some(snapshot.snapshot_id()),
            _ => None,
        });
        *lock(&self.attempt) = Attempt {
            snapshot_id,
            failure: None,
        };

        let d = &self.target;
        let body = serde_json::json!({
            "identifier": {
                "namespace": d.namespace.split('.').collect::<Vec<_>>(),
                "name": d.table,
            },
            "requirements": commit.take_requirements(),
            "updates": updates,
        });
        match self
            .client
            .commit_table_as_caller(&d.namespace, &d.table, self.token.as_deref(), &body)
            .await
        {
            // `append` reads the snapshot id recorded above and ignores this
            // table, so do not spend (or fail) another load on it.
            Ok(()) => lock(&self.base)
                .clone()
                .ok_or_else(|| Error::new(ErrorKind::Unexpected, "commit without a loaded table")),
            Err(failure) => {
                let (failure, kind, retry) = match failure {
                    CommitFailure::Conflict(m) => (
                        CommitError::Conflict(m),
                        ErrorKind::CatalogCommitConflicts,
                        true,
                    ),
                    CommitFailure::Denied(m) => {
                        (CommitError::Denied(m), ErrorKind::PreconditionFailed, false)
                    }
                    CommitFailure::Rejected(m) => {
                        (CommitError::Rejected(m), ErrorKind::DataInvalid, false)
                    }
                    CommitFailure::Unknown(m) => {
                        (CommitError::Unknown(m), ErrorKind::Unexpected, false)
                    }
                };
                lock(&self.attempt).failure = Some(failure);
                Err(Error::new(kind, "commit failed").with_retryable(retry))
            }
        }
    }

    async fn list_namespaces(&self, _: Option<&NamespaceIdent>) -> Result<Vec<NamespaceIdent>> {
        unsupported()
    }
    async fn create_namespace(
        &self,
        _: &NamespaceIdent,
        _: HashMap<String, String>,
    ) -> Result<Namespace> {
        unsupported()
    }
    async fn get_namespace(&self, _: &NamespaceIdent) -> Result<Namespace> {
        unsupported()
    }
    async fn namespace_exists(&self, _: &NamespaceIdent) -> Result<bool> {
        unsupported()
    }
    async fn update_namespace(&self, _: &NamespaceIdent, _: HashMap<String, String>) -> Result<()> {
        unsupported()
    }
    async fn drop_namespace(&self, _: &NamespaceIdent) -> Result<()> {
        unsupported()
    }
    async fn list_tables(&self, _: &NamespaceIdent) -> Result<Vec<TableIdent>> {
        unsupported()
    }
    async fn create_table(&self, _: &NamespaceIdent, _: TableCreation) -> Result<Table> {
        unsupported()
    }
    async fn drop_table(&self, _: &TableIdent) -> Result<()> {
        unsupported()
    }
    async fn purge_table(&self, _: &TableIdent) -> Result<()> {
        unsupported()
    }
    async fn table_exists(&self, _: &TableIdent) -> Result<bool> {
        unsupported()
    }
    async fn rename_table(&self, _: &TableIdent, _: &TableIdent) -> Result<()> {
        unsupported()
    }
    async fn register_table(&self, _: &TableIdent, _: String) -> Result<Table> {
        unsupported()
    }
}
