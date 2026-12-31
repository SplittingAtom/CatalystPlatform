//! SQL query executor using DataFusion.
//!
//! This module executes SQL queries using Apache DataFusion, loading table
//! data directly from S3 using credentials provided by the REST Catalog.

use anyhow::{Context, Result};
use arrow::array::Int64Array;
use arrow::datatypes::{DataType, Field, Schema};
use arrow::record_batch::RecordBatch;
use datafusion::common::tree_node::TreeNodeRecursion;
use datafusion::datasource::listing::ListingOptions;
use datafusion::datasource::memory::MemTable;
use datafusion::execution::context::{SQLOptions, SessionContext};
use datafusion::execution::memory_pool::FairSpillPool;
use datafusion::execution::runtime_env::RuntimeEnvBuilder;
use datafusion::logical_expr::LogicalPlan;
use datafusion::prelude::*;
use iceberg::arrow::schema_to_arrow_schema;
use iceberg::io::{FileIO, FileIOBuilder};
use iceberg::table::Table as IcebergTable;
use iceberg::{NamespaceIdent, TableIdent};
use iceberg_datafusion::IcebergStaticTableProvider;
use iceberg_storage_opendal::OpenDalResolvingStorageFactory;
use object_store::aws::AmazonS3Builder;
use std::collections::{HashMap, HashSet};
use std::time::Instant;

use datafusion::catalog::TableProvider;

use crate::query::refreshing_table::{
    credentials_expire_at_ms, credentials_need_renewal, needs_check, now_unix_ms, refresh_interval,
    RefreshingTable, TableEntry, CREDENTIAL_RENEWAL_MARGIN,
};
use std::sync::{Arc, Mutex};
use tracing::{debug, info, warn};
use url::Url;

use crate::catalog::{rest::S3Credentials, RestCatalogClient};
use crate::config::Config;
use crate::flight::introspection::Principal;
use crate::groups::GroupResolver;
use crate::policy::masking::check_hash_salt;
use crate::policy::models::{MaskingDirective, RowFilterDirective};
use crate::policy::ShieldClient;
use crate::query::policy_view::{self, PolicyError};
use crate::storage::read_cache;
use crate::storage::S3StorageConfig;

/// Planner options for every caller-supplied statement: queries only.
///
/// The SessionContext is shared by all callers, so DDL (`CREATE EXTERNAL TABLE
/// ... LOCATION '<path>'` would read pod-local files and stay registered for
/// everyone), DML (`INSERT`, `COPY ... TO`) and statements (`SET`) are refused
/// by DataFusion's planner. Enforced here, under every entry point (HTTP and
/// Flight), rather than by keyword checks a comment can slip past.
/// Denial message when Shield is enabled and the caller cannot be identified.
pub const NO_IDENTITY_DENIAL: &str =
    "Access denied: authentication is required because data policies are enforced";

pub fn read_only_sql_options() -> SQLOptions {
    SQLOptions::new()
        .with_allow_ddl(false)
        .with_allow_dml(false)
        .with_allow_statements(false)
}

/// True when `err` (formatted with `{:#}` so the cause chain is included) is a
/// refusal from [`read_only_sql_options`].
pub fn is_read_only_violation(err: &str) -> bool {
    [
        "DDL not supported",
        "DML not supported",
        "Statement not supported",
    ]
    .iter()
    .any(|m| err.contains(m))
}

/// The caller-facing message of a table-reference refusal (see
/// [`session_name_reference`] and [`unchecked_scans`]).
pub const TABLE_REFERENCE_REFUSAL: &str = "Tables must be referenced as catalog.namespace.table";

/// True when `err` is a table-reference refusal.
pub fn is_table_reference_violation(err: &str) -> bool {
    err.contains(TABLE_REFERENCE_REFUSAL)
}

/// The session (registered) name of a lake table: dots become underscores.
fn session_name(table_ref: &str) -> String {
    table_ref.replace('.', "_").to_lowercase()
}

/// The first session table name that `sql` names directly, if any.
///
/// Registered tables live in the SessionContext shared by every caller under
/// `catalog_ns_table`. Shield evaluates, and the row-filter rewrite matches,
/// only `catalog.namespace.table`, so a direct reference to a session name
/// would skip deny rules, row filters and masking (security review).
fn session_name_reference<'a>(
    sql: &str,
    names: impl IntoIterator<Item = &'a String>,
) -> Option<String> {
    let lower = sql.to_lowercase();
    names
        .into_iter()
        .find(|name| contains_identifier(&lower, name))
        .cloned()
}

/// Whether `haystack` contains `ident` as a whole identifier token.
fn contains_identifier(haystack: &str, ident: &str) -> bool {
    let is_ident = |c: char| c.is_ascii_alphanumeric() || c == '_';
    haystack.match_indices(ident).any(|(at, _)| {
        let before = haystack[..at].chars().next_back();
        let after = haystack[at + ident.len()..].chars().next();
        !before.is_some_and(is_ident) && !after.is_some_and(is_ident)
    })
}

/// Tables a plan scans (subqueries included) that are not in `allowed`.
/// Anything outside the Shield-checked set (another caller's registered
/// table, information_schema) is refused before execution.
fn unchecked_scans(plan: &LogicalPlan, allowed: &HashSet<String>) -> Result<Vec<String>> {
    let mut found = Vec::new();
    plan.apply_with_subqueries(|node| {
        if let LogicalPlan::TableScan(scan) = node {
            let name = scan.table_name.table().to_lowercase();
            let qualified = scan.table_name.to_string().to_lowercase();
            if scan.table_name.schema().is_some() || !allowed.contains(&name) {
                found.push(qualified);
            }
        }
        Ok(TreeNodeRecursion::Continue)
    })?;
    Ok(found)
}

/// The caller identity Shield evaluates policies against.
#[derive(Debug, Clone, PartialEq, Eq)]
struct ShieldUserContext {
    /// Empty when the caller could not be identified (denied by `shield_context`).
    user_id: String,
    group_ids: Vec<String>,
    group_names: Vec<String>,
    email: String,
    is_super_admin: bool,
}

impl ShieldUserContext {
    fn from_principal(p: &Principal) -> Self {
        Self {
            user_id: p.sub.clone(),
            group_ids: p.group_ids.clone(),
            group_names: p.group_names.clone(),
            email: p.email.clone(),
            is_super_admin: p.is_super_admin,
        }
    }
}

pub struct QueryExecutor {
    /// DataFusion session context
    ctx: SessionContext,

    /// REST catalog client
    catalog_client: Arc<RestCatalogClient>,

    /// Shield policy client
    shield_client: Option<Arc<ShieldClient>>,

    /// Group resolver for user group lookups
    group_resolver: Option<Arc<GroupResolver>>,

    /// Registered tables (interior-mutable so the query hot path executes under a
    /// READ lock — C0-F2: registration is idempotent table bookkeeping, not a
    /// reason to serialize every query behind a global write lock).
    /// CAT-265: each entry records the metadata-location its provider was built
    /// from and when the catalog was last checked, so tables refresh with bounded
    /// staleness instead of being frozen at their first-query snapshot.
    registered_tables: Mutex<HashMap<String, TableEntry>>,

    /// Server configuration
    config: Config,
}

/// Default DataFusion memory-pool budget (MB) when `DATAFUSION_MEMORY_POOL_MB`
/// is unset. Sized below the container memory limit (C0-F3: pod is 4Gi) so the
/// pool triggers spill-or-error before the kernel OOM-kills the pod.
const DEFAULT_MEMORY_POOL_MB: usize = 3072;

/// Resolve the DataFusion memory-pool budget in bytes from the environment.
fn datafusion_memory_pool_bytes() -> usize {
    std::env::var("DATAFUSION_MEMORY_POOL_MB")
        .ok()
        .and_then(|v| v.trim().parse::<usize>().ok())
        .filter(|mb| *mb > 0)
        .unwrap_or(DEFAULT_MEMORY_POOL_MB)
        .saturating_mul(1024 * 1024)
}

/// Env switch for the legacy Parquet glob-scan fallback (CAT-264). Off by default:
/// a glob over `<location>/data/` reads files removed by delete/overwrite snapshots,
/// so it silently returns duplicate or stale rows. Only for emergency availability.
const GLOB_FALLBACK_ENV: &str = "FLIGHT_ALLOW_GLOB_FALLBACK";

fn glob_fallback_allowed() -> bool {
    std::env::var(GLOB_FALLBACK_ENV)
        .map(|v| v.eq_ignore_ascii_case("true") || v == "1")
        .unwrap_or(false)
}

/// Build an iceberg `Table` for a static (catalog-less) read.
///
/// iceberg-rust 0.10 made `TableBuilder::build()` require a `Runtime`; without it
/// every build failed and every query silently used the glob fallback (CAT-264).
/// Must be called from within a tokio runtime (the Flight/HTTP servers always are).
fn build_iceberg_table(
    file_io: FileIO,
    metadata: iceberg::spec::TableMetadata,
    identifier: TableIdent,
    metadata_location: &str,
) -> Result<IcebergTable> {
    let runtime = iceberg::Runtime::try_current()
        .context("No tokio runtime available for the Iceberg table")?;
    IcebergTable::builder()
        .file_io(file_io)
        .metadata(metadata)
        .identifier(identifier)
        .metadata_location(metadata_location.to_string())
        .runtime(runtime)
        .build()
        .context("Failed to build Iceberg Table")
}

/// Load a table's full metadata from its current metadata file.
///
/// `catalog_config` is the catalog's answer for the table: standard Iceberg S3
/// property keys, which the opendal storage backend understands natively.
pub async fn load_iceberg_table(
    table_id: &str,
    metadata_location: &str,
    catalog_config: &HashMap<String, String>,
) -> Result<IcebergTable> {
    // Table identifier from the dotted name (e.g., "baseball.mlb.batting")
    let parts: Vec<&str> = table_id.split('.').collect();
    let (table_name, namespace) = match parts.split_last() {
        Some((name, ns)) if matches!(ns.len(), 1 | 2) => (*name, ns),
        _ => anyhow::bail!("Invalid table identifier for Iceberg: {}", table_id),
    };
    let namespace =
        NamespaceIdent::from_strs(namespace).context("Failed to build NamespaceIdent")?;
    let table_ident = TableIdent::new(namespace, table_name.to_string());

    let file_io = build_file_io(catalog_config);
    let metadata_bytes = file_io
        .new_input(metadata_location)
        .context("Failed to create input for metadata file")?
        .read()
        .await
        .context("Failed to read metadata file from S3")?;
    let table_metadata: iceberg::spec::TableMetadata =
        serde_json::from_slice(&metadata_bytes).context("Failed to parse Iceberg metadata JSON")?;
    build_iceberg_table(file_io, table_metadata, table_ident, metadata_location)
}

/// Build a `SessionContext` with a bounded, spill-capable runtime (C0-F3).
///
/// A `FairSpillPool` sized to `DATAFUSION_MEMORY_POOL_MB` reserves headroom for
/// spilling operators and reports back-pressure to memory-tracked operators
/// (sorts, grouped aggregations, spill-aware joins) instead of allocating
/// unbounded and OOM-killing the pod. The default `RuntimeEnvBuilder` disk
/// manager (OS temp dir) provides the spill target.
fn build_spill_session_context() -> SessionContext {
    let session_config = SessionConfig::new()
        .with_information_schema(true)
        .with_default_catalog_and_schema("catalyst", "public");

    let runtime = RuntimeEnvBuilder::new()
        .with_memory_pool(Arc::new(FairSpillPool::new(datafusion_memory_pool_bytes())))
        .build()
        .map(Arc::new)
        .expect("failed to build DataFusion RuntimeEnv with spill pool");

    SessionContext::new_with_config_rt(session_config, runtime)
}

/// Build a FileIO for the catalog-provided S3 properties.
///
/// iceberg 0.10 moved storage backends out of the core crate; the opendal
/// resolving factory picks the backend from the path scheme. opendal defaults
/// to virtual-host-style S3 addressing, but MinIO requires path-style and the
/// REST catalog config doesn't carry the key — default it on unless the
/// catalog explicitly set one.
fn build_file_io(props: &HashMap<String, String>) -> FileIO {
    let mut props = props.clone();
    props
        .entry("s3.path-style-access".to_string())
        .or_insert_with(|| "true".to_string());
    let opendal: Arc<dyn iceberg::io::StorageFactory> =
        Arc::new(OpenDalResolvingStorageFactory::new());
    // CAT-266: every table's FileIO reads through one process-wide cache of
    // immutable Iceberg file bytes, so repeat queries skip MinIO.
    let factory: Arc<dyn iceberg::io::StorageFactory> = match read_cache::global_cache() {
        Some(cache) => Arc::new(read_cache::CachingStorageFactory::new(opendal, cache)),
        None => opendal,
    };
    FileIOBuilder::new(factory).with_props(props).build()
}

/// Live rows according to a snapshot summary, or None when only a scan can tell.
///
/// `total-records` counts the rows in data files. Rows removed by delete files
/// (merge-on-read: position deletes, equality deletes, deletion vectors) are
/// still in it, so it is the answer only when the snapshot has no delete files.
fn live_records(summary: &HashMap<String, String>) -> Option<i64> {
    let total = |key: &str| summary.get(key)?.parse::<i64>().ok();
    if total("total-delete-files")? != 0 {
        return None;
    }
    total("total-records")
}

/// Detect a metadata-only `SELECT count(*) [AS <alias>] FROM <table>` (C0-F2).
///
/// Returns `(table_id, output_column_name)` only for a bare single-table count
/// with no WHERE/GROUP BY/JOIN/DISTINCT — anything else must go through the
/// scan path. The output column preserves the query alias (parity fingerprints
/// hash column names) and defaults to `count(*)` when unaliased.
fn parse_metadata_count(sql: &str, table_refs: &[String]) -> Option<(String, String)> {
    if table_refs.len() != 1 {
        return None;
    }
    static RE: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let re = RE.get_or_init(|| {
        // ^ select count(*) [as alias] from <table> ;? $  (case-insensitive)
        regex::Regex::new(
            r#"(?i)^\s*select\s+count\s*\(\s*\*\s*\)\s*(?:as\s+([a-z_][a-z0-9_]*)\s+)?from\s+([a-z0-9_."]+)\s*;?\s*$"#,
        )
        .expect("count fast-path regex is valid")
    });
    let caps = re.captures(sql)?;
    let output_col = caps
        .get(1)
        .map(|m| m.as_str().to_string())
        .unwrap_or_else(|| "count(*)".to_string());
    let target = caps.get(2)?.as_str().replace('"', "");
    // Only fire when the FROM target is exactly the one extracted table reference.
    if target.eq_ignore_ascii_case(&table_refs[0]) {
        Some((table_refs[0].clone(), output_col))
    } else {
        None
    }
}

impl QueryExecutor {
    /// Create a new query executor.
    pub fn new(catalog_client: Arc<RestCatalogClient>, config: &Config) -> Result<Self> {
        // Create DataFusion session with a bounded, spill-capable runtime (C0-F3).
        let ctx = build_spill_session_context();

        Ok(Self {
            ctx,
            catalog_client,
            shield_client: None,
            group_resolver: None,
            registered_tables: Mutex::new(HashMap::new()),
            config: config.clone(),
        })
    }

    /// Set the Shield client for data policy evaluation.
    pub fn set_shield_client(&mut self, client: Arc<ShieldClient>) {
        self.shield_client = Some(client);
    }

    /// Set the group resolver for user group lookups.
    pub fn set_group_resolver(&mut self, resolver: Arc<GroupResolver>) {
        self.group_resolver = Some(resolver);
    }

    /// Execute a SQL query and return results as Arrow RecordBatches.
    pub async fn execute_sql(&self, sql: &str) -> Result<Vec<RecordBatch>> {
        self.execute_sql_with_token(sql, None).await
    }

    /// Execute a SQL query with explicit authentication token.
    pub async fn execute_sql_with_token(
        &self,
        sql: &str,
        token: Option<&str>,
    ) -> Result<Vec<RecordBatch>> {
        self.execute_sql_as(sql, token, None).await
    }

    /// Execute a SQL query as an authenticated caller.
    ///
    /// With an introspected `principal` (FLIGHT_AUTH_MODE=introspection),
    /// Shield evaluates that principal directly: its Catalyst id, groups,
    /// email and super-admin flag. Without one, the legacy path decodes the
    /// bearer JWT and resolves groups through the GroupResolver.
    ///
    /// The returned batches already carry Shield masks and row filters
    /// (CAT-283): callers must not post-process them by column name.
    pub async fn execute_sql_as(
        &self,
        sql: &str,
        token: Option<&str>,
        principal: Option<&Principal>,
    ) -> Result<Vec<RecordBatch>> {
        self.execute_sql_capped(sql, token, principal, None).await
    }

    /// [`Self::execute_sql_as`] with an optional row cap applied to the plan,
    /// so DataFusion stops producing rows at `row_limit` instead of
    /// materializing the full result.
    pub async fn execute_sql_capped(
        &self,
        sql: &str,
        token: Option<&str>,
        principal: Option<&Principal>,
        row_limit: Option<usize>,
    ) -> Result<Vec<RecordBatch>> {
        debug!("Executing SQL: {}", sql);

        // Extract table references from the SQL using AST parser
        let table_refs = crate::query::sql_parser::extract_table_references(sql);
        debug!("Found table references: {:?}", table_refs);
        self.refuse_session_name_references(sql, &table_refs)?;

        let (masks, row_filters) = self
            .evaluate_policies(&table_refs, token, principal)
            .await?;

        // C0-F2: metadata-only count(*) fast-path. A bare `SELECT count(*) FROM t`
        // is answered from the Iceberg snapshot's total-records summary instead of
        // a full table scan (~102s -> a single S3 metadata read). Only when no row
        // filter applies (a filter changes the count); masking never affects a
        // count column. Falls back to the scan path if the summary is unavailable.
        if row_filters.is_empty() {
            if let Some(batch) = self.metadata_count(sql, &table_refs, token).await {
                return Ok(vec![batch]);
            }
        }

        // Transform SQL to use safe table names (dots -> underscores)
        let mut transformed_sql = sql.to_string();
        for table_ref in &table_refs {
            let safe_name = table_ref.replace('.', "_");
            // Replace the table reference with the safe name in SQL
            // Handle both quoted and unquoted forms
            transformed_sql = transformed_sql.replace(&format!("\"{}\"", table_ref), &safe_name);
            transformed_sql = transformed_sql.replace(table_ref, &safe_name);
        }
        debug!("Transformed SQL: {}", transformed_sql);

        let ctx = self
            .request_context(&table_refs, token, &masks, &row_filters)
            .await?;

        // Execute the transformed query
        let df = ctx
            .sql_with_options(&transformed_sql, read_only_sql_options())
            .await
            .context("Failed to parse SQL")?;
        // Every scan must be a table Shield checked for this query.
        let allowed: HashSet<String> = table_refs.iter().map(|t| session_name(t)).collect();
        let unchecked = unchecked_scans(df.logical_plan(), &allowed)?;
        if !unchecked.is_empty() {
            warn!("Refused scan of unchecked table(s): {:?}", unchecked);
            anyhow::bail!("{}", TABLE_REFERENCE_REFUSAL);
        }
        let df = match row_limit {
            Some(n) => df.limit(0, Some(n)).context("Failed to apply row limit")?,
            None => df,
        };

        // Collect results
        let batches = df.collect().await.context("Failed to execute query")?;

        info!("Query returned {} batches", batches.len());
        Ok(batches)
    }

    /// Refuse direct references to session table names (this query's and
    /// every table already registered by any caller): they bypass Shield.
    fn refuse_session_name_references(&self, sql: &str, table_refs: &[String]) -> Result<()> {
        let mut session_names: Vec<String> = table_refs.iter().map(|t| session_name(t)).collect();
        session_names.extend(
            self.registered_tables
                .lock()
                .expect("registered_tables mutex poisoned")
                .keys()
                .map(|t| session_name(t)),
        );
        if let Some(name) = session_name_reference(sql, &session_names) {
            warn!("Refused direct reference to session table {}", name);
            anyhow::bail!("{}", TABLE_REFERENCE_REFUSAL);
        }
        Ok(())
    }

    /// Shield's masks and row filters for this caller (none when Shield is
    /// off). Denied tables error; a hash mask under the public default salt is
    /// a [`PolicyError`] (L9) raised before anything runs.
    async fn evaluate_policies(
        &self,
        table_refs: &[String],
        token: Option<&str>,
        principal: Option<&Principal>,
    ) -> Result<(Vec<MaskingDirective>, Vec<RowFilterDirective>)> {
        let Some(shield) = self.shield_client.as_ref().filter(|s| s.is_enabled()) else {
            return Ok((vec![], vec![]));
        };
        if table_refs.is_empty() {
            return Ok((vec![], vec![]));
        }
        let user = self.shield_context(principal, token).await?;
        let (results, masks, row_filters) = shield
            .evaluate_with_masking_full(
                &user.user_id,
                &user.group_ids,
                user.is_super_admin,
                table_refs,
                &user.email,
                &user.group_names,
            )
            .await?;
        let denied: Vec<&crate::policy::models::EvalResult> =
            results.iter().filter(|r| !r.allowed).collect();
        if !denied.is_empty() {
            let denied_tables: Vec<&str> = denied.iter().map(|r| r.table.as_str()).collect();
            let reasons: Vec<String> = denied
                .iter()
                .map(|r| {
                    r.denial_reason
                        .clone()
                        .unwrap_or_else(|| format!("Access denied to {}", r.table))
                })
                .collect();
            anyhow::bail!(
                "Access denied to table(s): {}. {}",
                denied_tables.join(", "),
                reasons.join("; ")
            );
        }
        check_hash_salt(&masks).map_err(|m| PolicyError(m.to_string()))?;
        Ok((masks, row_filters))
    }

    /// Shield masks on `table_id` for this caller, so metadata calls (Flight
    /// get_schema) report the same column types a query returns (CAT-283).
    pub async fn shield_masks(
        &self,
        token: Option<&str>,
        principal: Option<&Principal>,
        table_id: &str,
    ) -> Result<Vec<MaskingDirective>> {
        let refs = [table_id.to_string()];
        let (masks, _) = self.evaluate_policies(&refs, token, principal).await?;
        Ok(masks)
    }

    /// Whether a Shield row policy applies to this caller on `table_id`. Errors
    /// (fail closed) when the table is denied or Shield cannot answer.
    pub async fn has_row_policy(
        &self,
        token: Option<&str>,
        principal: Option<&Principal>,
        table_id: &str,
    ) -> Result<bool> {
        let refs = [table_id.to_string()];
        let (_, row_filters) = self.evaluate_policies(&refs, token, principal).await?;
        Ok(!row_filters.is_empty())
    }

    /// The count(*) fast-path answer, if this query qualifies and metadata has it.
    async fn metadata_count(
        &self,
        sql: &str,
        table_refs: &[String],
        token: Option<&str>,
    ) -> Option<RecordBatch> {
        let (count_table, output_col) = parse_metadata_count(sql, table_refs)?;
        match self
            .try_metadata_count(&count_table, &output_col, token)
            .await
        {
            Ok(Some(batch)) => Some(batch),
            Ok(None) => {
                debug!("count(*) fast-path unavailable for {count_table}, scanning");
                None
            }
            Err(e) => {
                warn!("count(*) fast-path failed for {count_table}: {e} — scanning");
                None
            }
        }
    }

    /// A per-request context holding only this query's tables (CAT-283).
    ///
    /// Each table is registered (or refreshed, CAT-265) in the shared
    /// registry, then its shared raw provider is registered here, wrapped in
    /// a policy view when Shield masks or row-filters it for this caller.
    /// The shared context never holds a policy view, and the request context
    /// is dropped with the query, so no caller sees another caller's view.
    async fn request_context(
        &self,
        table_refs: &[String],
        token: Option<&str>,
        masks: &[MaskingDirective],
        row_filters: &[RowFilterDirective],
    ) -> Result<SessionContext> {
        let ctx = policy_view::request_context(&self.ctx);
        for table_ref in table_refs {
            if let Err(e) = self.ensure_table_fresh(table_ref, token).await {
                warn!("Failed to register table {}: {}", table_ref, e);
                // Continue - table might not exist or query might not actually need it
                continue;
            }
            let Some(raw) = self.shared_provider(table_ref).await else {
                continue;
            };
            policy_view::register_policy_table(
                &ctx,
                &session_name(table_ref),
                table_ref,
                raw,
                masks,
                row_filters,
            )?;
        }
        Ok(ctx)
    }

    /// The unrestricted provider registered for `table_id` in the shared context.
    async fn shared_provider(&self, table_id: &str) -> Option<Arc<dyn TableProvider>> {
        let handle = self
            .registered_tables
            .lock()
            .expect("registered_tables mutex poisoned")
            .get(table_id)
            .and_then(|e| e.handle.clone());
        match handle {
            Some(h) => Some(h as Arc<dyn TableProvider>),
            // Glob fallback: registered directly as a listing table.
            None => self.ctx.table_provider(session_name(table_id)).await.ok(),
        }
    }

    /// Answer a bare `count(*)` from Iceberg metadata instead of scanning (C0-F2).
    ///
    /// Reads the current snapshot's `total-records` summary property. Returns
    /// `Ok(None)` (fall back to a full scan) if the summary cannot give the
    /// number of live rows, see [`live_records`].
    async fn try_metadata_count(
        &self,
        table_id: &str,
        output_col: &str,
        token: Option<&str>,
    ) -> Result<Option<RecordBatch>> {
        let (namespace, table_name) = RestCatalogClient::parse_table_identifier(table_id)
            .context("Invalid table identifier")?;
        let table_response = self
            .catalog_client
            .load_table_with_token(&namespace, &table_name, token)
            .await
            .context("Failed to load table from catalog")?;

        let metadata_location = &table_response.metadata_location;
        let file_io = build_file_io(&table_response.config);
        let metadata_input = file_io
            .new_input(metadata_location)
            .context("Failed to create input for metadata file")?;
        let metadata_bytes = metadata_input
            .read()
            .await
            .context("Failed to read metadata file from S3")?;
        let table_metadata: iceberg::spec::TableMetadata = serde_json::from_slice(&metadata_bytes)
            .context("Failed to parse Iceberg metadata JSON")?;

        let count: i64 = match table_metadata.current_snapshot() {
            None => 0,
            Some(snapshot) => match live_records(&snapshot.summary().additional_properties) {
                Some(n) => n,
                None => return Ok(None),
            },
        };

        let schema = Arc::new(Schema::new(vec![Field::new(
            output_col,
            DataType::Int64,
            false,
        )]));
        let batch = RecordBatch::try_new(schema, vec![Arc::new(Int64Array::from(vec![count]))])
            .context("Failed to build count(*) result batch")?;
        info!(
            "count(*) metadata fast-path for {}: {} rows (no scan)",
            table_id, count
        );
        Ok(Some(batch))
    }

    /// Register a table with DataFusion using REST Catalog metadata.
    async fn register_table(&self, table_id: &str) -> Result<()> {
        self.register_table_with_token(table_id, None).await
    }

    /// Register a table with explicit authentication token.
    ///
    /// Attempts native Iceberg manifest-based registration first for partition
    /// pruning and snapshot isolation. Falls back to Parquet glob scan on failure.
    async fn register_table_with_token(&self, table_id: &str, token: Option<&str>) -> Result<()> {
        debug!("Registering table: {}", table_id);

        // Parse table identifier
        let (namespace, table_name) = RestCatalogClient::parse_table_identifier(table_id)
            .context("Invalid table identifier")?;

        // Load table metadata from REST catalog
        let table_response = self
            .catalog_client
            .load_table_with_token(&namespace, &table_name, token)
            .await
            .context("Failed to load table from catalog")?;

        // Extract S3 credentials
        let creds = RestCatalogClient::extract_s3_credentials(&table_response.config)
            .ok_or_else(|| anyhow::anyhow!("No S3 credentials in table config"))?;

        let table_location = &table_response.metadata.location;
        let metadata_location = &table_response.metadata_location;

        // Native Iceberg registration (manifest-based reads), wrapped so later
        // refreshes can swap in a newer snapshot (CAT-265).
        let handle = match self
            .build_iceberg_provider(table_id, metadata_location, &table_response.config)
            .await
        {
            Ok(provider) => Some(Arc::new(RefreshingTable::new(provider))),
            Err(e) if glob_fallback_allowed() => {
                // Opt-in only: a glob scan ignores snapshots and delete/overwrite
                // history, so it can return duplicate or stale rows (CAT-264).
                tracing::error!(
                    "Iceberg registration failed for {}: {:#} — FLIGHT_ALLOW_GLOB_FALLBACK=true, \
                     falling back to Parquet glob scan (results may include deleted files)",
                    table_id,
                    e
                );
                self.register_parquet_table(table_id, table_location, &creds)
                    .await?;
                None
            }
            Err(e) => {
                tracing::error!(
                    "Iceberg registration failed for {}: {:#} (glob fallback disabled)",
                    table_id,
                    e
                );
                return Err(e.context(format!("Failed to register Iceberg table {table_id}")));
            }
        };

        // Queries that use a table for the first time together all get here, each
        // with its own copy. The name can be registered only once, so check and
        // register under one lock: the first copy stays, the others are dropped
        // (CAT-410).
        let mut tables = self
            .registered_tables
            .lock()
            .expect("registered_tables mutex poisoned");
        if tables.contains_key(table_id) {
            debug!("Table {} was registered by a concurrent query", table_id);
            return Ok(());
        }
        if let Some(handle) = &handle {
            self.ctx
                .register_table(&session_name(table_id), handle.clone())
                .context("Failed to register Iceberg table with DataFusion")?;
        }
        tables.insert(
            table_id.to_string(),
            TableEntry {
                metadata_location: metadata_location.to_string(),
                checked_at: Instant::now(),
                handle,
                credentials_expire_at_ms: credentials_expire_at_ms(&table_response.config),
            },
        );
        info!("Registered table: {}", table_id);

        Ok(())
    }

    /// Register `table_id` on first use; afterwards re-check the catalog at most
    /// once per refresh interval and swap in a new provider when the table's
    /// metadata-location changed (CAT-265). Concurrent queries that find the
    /// entry stale claim the check by bumping `checked_at`, so one query per
    /// interval pays for the catalog round-trip.
    async fn ensure_table_fresh(&self, table_id: &str, token: Option<&str>) -> Result<()> {
        let now = Instant::now();
        let stale_entry = {
            let mut tables = self
                .registered_tables
                .lock()
                .expect("registered_tables mutex poisoned");
            match tables.get_mut(table_id) {
                None => None,
                Some(entry) if !needs_check(entry.checked_at, now, refresh_interval()) => {
                    return Ok(());
                }
                Some(entry) => {
                    entry.checked_at = now;
                    Some(entry.clone())
                }
            }
        };
        match stale_entry {
            None => self.register_table_with_token(table_id, token).await,
            Some(entry) => {
                if let Err(e) = self.refresh_table(table_id, &entry, token).await {
                    // Keep serving the current snapshot; retry after the interval.
                    warn!(
                        "Refresh of {} failed, serving cached snapshot: {:#}",
                        table_id, e
                    );
                }
                Ok(())
            }
        }
    }

    /// Reload `table_id` from the catalog and swap in a new provider if its
    /// metadata-location moved on, or if the vended STS credentials the
    /// current provider holds are about to expire (CAT-287).
    async fn refresh_table(
        &self,
        table_id: &str,
        entry: &TableEntry,
        token: Option<&str>,
    ) -> Result<()> {
        let Some(handle) = entry.handle.as_ref() else {
            return Ok(()); // glob fallback re-lists files on every scan
        };
        let (namespace, table_name) = RestCatalogClient::parse_table_identifier(table_id)
            .context("Invalid table identifier")?;
        let table_response = self
            .catalog_client
            .load_table_with_token(&namespace, &table_name, token)
            .await
            .context("Failed to load table from catalog")?;
        let latest = table_response.metadata_location;
        let latest_expiry = credentials_expire_at_ms(&table_response.config);
        let renew = credentials_need_renewal(
            entry.credentials_expire_at_ms,
            latest_expiry,
            now_unix_ms(),
            CREDENTIAL_RENEWAL_MARGIN,
        );
        if latest == entry.metadata_location && !renew {
            return Ok(());
        }
        let provider = self
            .build_iceberg_provider(table_id, &latest, &table_response.config)
            .await?;
        handle.swap(provider);
        if let Some(current) = self
            .registered_tables
            .lock()
            .expect("registered_tables mutex poisoned")
            .get_mut(table_id)
        {
            current.metadata_location = latest.clone();
            current.credentials_expire_at_ms = latest_expiry;
        }
        info!(
            "Refreshed table {} to {} (credential renewal: {})",
            table_id, latest, renew
        );
        Ok(())
    }

    /// Build a DataFusion provider for one Iceberg snapshot via iceberg-datafusion.
    ///
    /// This reads the Iceberg metadata file and uses manifest-based file listing,
    /// enabling partition pruning and snapshot isolation. The caller registers it
    /// (wrapped in a [`RefreshingTable`]).
    async fn build_iceberg_provider(
        &self,
        table_id: &str,
        metadata_location: &str,
        catalog_config: &HashMap<String, String>,
    ) -> Result<Arc<dyn TableProvider>> {
        debug!(
            "Attempting Iceberg manifest registration for {} from {}",
            table_id, metadata_location
        );

        let table = load_iceberg_table(table_id, metadata_location, catalog_config).await?;
        let table_metadata = table.metadata();

        // Empty-table fast path: if the table has no snapshots yet, iceberg-datafusion
        // panics when asked to scan it. Register a schema-only MemTable so SELECTs and
        // COUNT(*) return empty results cleanly.
        if table_metadata.current_snapshot_id().is_none() {
            let arrow_schema = schema_to_arrow_schema(table_metadata.current_schema())
                .context("Failed to convert Iceberg schema to Arrow schema for empty table")?;
            let provider = MemTable::try_new(Arc::new(arrow_schema), vec![vec![]])
                .context("Failed to build empty MemTable for snapshot-less table")?;
            info!(
                "Empty (no-snapshot) table {} gets a schema-only provider until its first write",
                table_id
            );
            return Ok(Arc::new(provider));
        }

        // Create the DataFusion table provider from the Iceberg table.
        // (iceberg-datafusion 0.10 moved the catalog-less constructor to
        // IcebergStaticTableProvider; read path is identical.)
        let provider = IcebergStaticTableProvider::try_new_from_table(table)
            .await
            .context("Failed to create IcebergStaticTableProvider")?;

        debug!(
            "Built Iceberg provider for {} from metadata {}",
            table_id, metadata_location
        );
        Ok(Arc::new(provider))
    }

    /// Register a Parquet table from S3 (fallback when Iceberg registration fails).
    async fn register_parquet_table(
        &self,
        table_id: &str,
        table_location: &str,
        creds: &S3Credentials,
    ) -> Result<()> {
        // Build the data path (Iceberg tables store data in /data directory)
        let data_path = format!("{}/data/", table_location);

        debug!(
            "Registering Parquet table {} from {} with endpoint {}",
            table_id, data_path, creds.endpoint
        );

        // Parse the S3 URL to get bucket name
        let url = Url::parse(&data_path).context("Invalid S3 URL")?;
        let bucket = url
            .host_str()
            .ok_or_else(|| anyhow::anyhow!("No bucket in S3 URL"))?;

        // Build S3 object store with credentials
        // Note: MinIO requires path-style access (virtual_hosted_style_request = false)
        let s3_store = AmazonS3Builder::new()
            .with_bucket_name(bucket)
            .with_region(&creds.region)
            .with_access_key_id(&creds.access_key_id)
            .with_secret_access_key(&creds.secret_access_key)
            .with_endpoint(&creds.endpoint)
            .with_allow_http(true)
            .with_virtual_hosted_style_request(false) // Required for MinIO
            .build()
            .context("Failed to build S3 object store")?;

        // Register the object store with the session context
        let s3_url = Url::parse(&format!("s3://{}/", bucket)).context("Invalid bucket URL")?;
        self.ctx
            .runtime_env()
            .register_object_store(&s3_url, Arc::new(s3_store));

        info!("Registered S3 object store for bucket: {}", bucket);

        // Create listing table options for Parquet files
        let listing_options = ListingOptions::new(Arc::new(
            datafusion::datasource::file_format::parquet::ParquetFormat::default(),
        ))
        .with_file_extension(".parquet");

        // DataFusion interprets dots as schema separators, so replace with underscores
        // for internal table naming. We'll map back when querying.
        let safe_table_id = table_id.replace('.', "_");

        // Register the table
        // Note: This is a simplified approach. For production, we would:
        // 1. Use iceberg-datafusion to read the actual Iceberg manifest
        // 2. Handle schema evolution properly
        // 3. Support time travel queries
        self.ctx
            .register_listing_table(&safe_table_id, &data_path, listing_options, None, None)
            .await
            .context("Failed to register listing table")?;

        info!(
            "Registered table {} as {} from {}",
            table_id, safe_table_id, data_path
        );

        Ok(())
    }

    /// Which of `table_ids` the caller may NOT read according to Shield
    /// (CAT-253): used to filter `list_flights` and to hide tables from
    /// `get_schema` / `get_flight_info` exactly as `DoGet` would deny them.
    ///
    /// No-op (nothing denied) when Shield is disabled. With Shield on, an
    /// unidentifiable caller errors (fail closed) and an identifier Shield
    /// cannot evaluate (not `catalog.namespace.table`) counts as denied.
    pub async fn shield_denied_tables(
        &self,
        token: Option<&str>,
        principal: Option<&Principal>,
        table_ids: &[String],
    ) -> Result<HashSet<String>> {
        let Some(shield) = self.shield_client.as_ref().filter(|s| s.is_enabled()) else {
            return Ok(HashSet::new());
        };
        if table_ids.is_empty() {
            return Ok(HashSet::new());
        }
        let ctx = self.shield_context(principal, token).await?;
        let (evaluable, mut denied): (Vec<String>, HashSet<String>) = {
            let (ok, bad): (Vec<&String>, Vec<&String>) =
                table_ids.iter().partition(|t| t.split('.').count() == 3);
            (
                ok.into_iter().cloned().collect(),
                bad.into_iter().cloned().collect(),
            )
        };
        if !evaluable.is_empty() {
            let (results, _, _) = shield
                .evaluate_with_masking_full(
                    &ctx.user_id,
                    &ctx.group_ids,
                    ctx.is_super_admin,
                    &evaluable,
                    &ctx.email,
                    &ctx.group_names,
                )
                .await?;
            // A table missing from Shield's answer is not provably allowed.
            let allowed: HashSet<&str> = results
                .iter()
                .filter(|r| r.allowed)
                .map(|r| r.table.as_str())
                .collect();
            denied.extend(
                evaluable
                    .iter()
                    .filter(|t| !allowed.contains(t.as_str()))
                    .cloned(),
            );
        }
        Ok(denied)
    }

    /// The identity Shield evaluates for this request. Fails closed (CAT-205):
    /// when no identity can be resolved the query is denied, never run without
    /// policy evaluation.
    async fn shield_context(
        &self,
        principal: Option<&Principal>,
        token: Option<&str>,
    ) -> Result<ShieldUserContext> {
        let ctx = match principal {
            Some(p) => ShieldUserContext::from_principal(p),
            None => self.legacy_user_context(token).await,
        };
        if ctx.user_id.is_empty() {
            warn!("Denying query: data policies are enabled but the caller has no resolvable identity");
            anyhow::bail!("{}", NO_IDENTITY_DENIAL);
        }
        Ok(ctx)
    }

    /// Extract user context from a JWT token for policy evaluation.
    /// Pre-CAT-197 Shield context: decode the JWT, then resolve groups via the Python API.
    async fn legacy_user_context(&self, token: Option<&str>) -> ShieldUserContext {
        let (user_id, mut group_ids, mut is_super_admin) =
            Self::extract_user_context(token, &self.config);
        let mut email = String::new();
        let mut group_names: Vec<String> = Vec::new();
        if let (Some(uid), Some(resolver), Some(t)) = (&user_id, &self.group_resolver, token) {
            match resolver.resolve_groups(uid, t).await {
                Ok(ctx) => {
                    group_ids = ctx.group_ids;
                    group_names = ctx.group_names;
                    email = ctx.email;
                    is_super_admin = ctx.is_super_admin;
                    debug!("Resolved {} groups for user {}", group_names.len(), uid);
                }
                Err(e) => {
                    warn!(
                        "Failed to resolve groups for user {}: {} — proceeding with empty groups",
                        uid, e
                    );
                }
            }
        }
        ShieldUserContext {
            user_id: user_id.unwrap_or_default(),
            group_ids,
            group_names,
            email,
            is_super_admin,
        }
    }

    fn extract_user_context(
        token: Option<&str>,
        config: &Config,
    ) -> (Option<String>, Vec<String>, bool) {
        let Some(token) = token else {
            return (None, vec![], false);
        };

        let Some(ref secret) = config.auth.jwt_secret else {
            return (None, vec![], false);
        };

        // `aud`, when present, must match; a token without `aud` is accepted
        // on signature + expiry alone (CAT-202).
        use crate::flight::auth::decode_checked;
        use jsonwebtoken::DecodingKey;

        // Only `sub` is read. `user_metadata` is user-editable in GoTrue, so
        // super-admin is never taken from the token (CAT-205); it comes only
        // from the platform's group resolution.
        #[derive(serde::Deserialize)]
        struct Claims {
            sub: Option<String>,
        }

        match decode_checked::<Claims>(
            token,
            &DecodingKey::from_secret(secret.as_bytes()),
            &config.auth.jwt_audience,
        ) {
            Ok(data) => {
                // Groups and super-admin are resolved separately via
                // GroupResolver (calls the Python API).
                (data.sub, vec![], false)
            }
            Err(e) => {
                warn!("Failed to decode JWT for policy check: {}", e);
                (None, vec![], false)
            }
        }
    }

    /// Get the DataFusion session context.
    pub fn context(&self) -> &SessionContext {
        &self.ctx
    }

    /// Clear registered tables (useful for testing).
    pub fn clear_tables(&self) {
        self.registered_tables
            .lock()
            .expect("registered_tables mutex poisoned")
            .clear();
    }

    /// Reset the session by creating a fresh DataFusion `SessionContext`.
    ///
    /// This invalidates all cached table registrations, forcing tables to be
    /// re-loaded from the REST Catalog on the next query.
    pub fn reset_session(&mut self) {
        self.ctx = build_spill_session_context();
        self.registered_tables
            .lock()
            .expect("registered_tables mutex poisoned")
            .clear();
        info!("Session reset: cleared all registered tables and recreated SessionContext");
    }

    /// Invalidate a specific table from the cache.
    ///
    /// Since DataFusion doesn't support unregistering individual tables,
    /// this recreates the entire SessionContext and clears the cache.
    pub fn invalidate_table(&mut self, table_id: &str) {
        let was_registered = self
            .registered_tables
            .lock()
            .expect("registered_tables mutex poisoned")
            .remove(table_id)
            .is_some();
        if was_registered {
            self.ctx = build_spill_session_context();
            self.registered_tables
                .lock()
                .expect("registered_tables mutex poisoned")
                .clear();
            info!("Invalidated table {} and reset session", table_id);
        } else {
            debug!("Table {} not in cache, nothing to invalidate", table_id);
        }
    }

    /// Get the list of currently registered table IDs.
    pub fn registered_table_ids(&self) -> Vec<String> {
        self.registered_tables
            .lock()
            .expect("registered_tables mutex poisoned")
            .keys()
            .cloned()
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::{is_read_only_violation, read_only_sql_options};

    pub(super) fn minimal_metadata() -> iceberg::spec::TableMetadata {
        serde_json::from_value(serde_json::json!({
            "format-version": 2,
            "table-uuid": "9c12d441-03fe-4693-9a96-a0705ddf69c1",
            "location": "s3://bucket/warehouse/ns/t",
            "last-sequence-number": 0,
            "last-updated-ms": 1700000000000i64,
            "last-column-id": 1,
            "current-schema-id": 0,
            "schemas": [{"type": "struct", "schema-id": 0, "fields": [
                {"id": 1, "name": "x", "required": false, "type": "long"}]}],
            "default-spec-id": 0,
            "partition-specs": [{"spec-id": 0, "fields": []}],
            "last-partition-id": 999,
            "default-sort-order-id": 0,
            "sort-orders": [{"order-id": 0, "fields": []}],
            "properties": {},
            "snapshots": [],
            "snapshot-log": [],
            "metadata-log": []
        }))
        .expect("valid minimal metadata")
    }

    /// CAT-264: the builder contract changed in iceberg-rust 0.10 (Runtime required);
    /// this fails if registration would silently fall back again.
    #[tokio::test]
    async fn iceberg_table_builds_inside_tokio_runtime() {
        let file_io = super::build_file_io(&std::collections::HashMap::new());
        let ident = iceberg::TableIdent::new(
            iceberg::NamespaceIdent::from_strs(["ns"]).unwrap(),
            "t".to_string(),
        );
        let table = super::build_iceberg_table(
            file_io,
            minimal_metadata(),
            ident,
            "s3://bucket/warehouse/ns/t/metadata/v1.metadata.json",
        );
        assert!(table.is_ok(), "build failed: {:?}", table.err());
    }

    #[test]
    fn glob_fallback_is_off_unless_explicitly_enabled() {
        // Single test owns the env var to avoid cross-test races.
        std::env::remove_var(super::GLOB_FALLBACK_ENV);
        assert!(!super::glob_fallback_allowed());
        std::env::set_var(super::GLOB_FALLBACK_ENV, "false");
        assert!(!super::glob_fallback_allowed());
        std::env::set_var(super::GLOB_FALLBACK_ENV, "TRUE");
        assert!(super::glob_fallback_allowed());
        std::env::remove_var(super::GLOB_FALLBACK_ENV);
    }
    use datafusion::execution::context::SessionContext as ReadOnlyCtx;

    async fn plan_err(sql: &str) -> Option<String> {
        ReadOnlyCtx::new()
            .sql_with_options(sql, read_only_sql_options())
            .await
            .err()
            .map(|e| e.to_string())
    }

    #[tokio::test]
    async fn read_only_allows_queries_and_explain() {
        assert_eq!(plan_err("SELECT 1 AS x").await, None);
        assert_eq!(
            plan_err("WITH t AS (SELECT 1 AS x) SELECT x FROM t").await,
            None
        );
        assert_eq!(plan_err("EXPLAIN SELECT 1").await, None);
    }

    #[tokio::test]
    async fn read_only_refuses_ddl_dml_and_statements() {
        for sql in [
            "CREATE EXTERNAL TABLE t STORED AS CSV LOCATION '/etc/passwd'",
            "/* leading comment */ CREATE EXTERNAL TABLE t STORED AS CSV LOCATION '/etc/hosts'",
            "CREATE VIEW v AS SELECT 1",
            "COPY (SELECT 1) TO '/tmp/out.csv' STORED AS CSV",
            "SET datafusion.execution.batch_size = 1",
        ] {
            let err = plan_err(sql)
                .await
                .unwrap_or_else(|| panic!("allowed: {sql}"));
            assert!(
                is_read_only_violation(&err),
                "{sql}: unexpected error {err}"
            );
        }
    }

    #[test]
    fn session_name_references_are_found_as_whole_identifiers() {
        let names = vec!["sales_raw_orders".to_string()];
        assert!(super::session_name_reference("SELECT * FROM sales_raw_orders", &names).is_some());
        assert!(
            super::session_name_reference("select * from \"SALES_RAW_ORDERS\" o", &names).is_some()
        );
        assert!(super::session_name_reference("SELECT * FROM sales.raw.orders", &names).is_none());
        assert!(
            super::session_name_reference("SELECT sales_raw_orders_x FROM t", &names).is_none()
        );
    }

    #[tokio::test]
    async fn plan_scans_outside_the_checked_set_are_found() {
        use std::collections::HashSet;
        let ctx = ReadOnlyCtx::new_with_config(
            datafusion::prelude::SessionConfig::new().with_information_schema(true),
        );
        ctx.sql("CREATE TABLE a_b_ok AS VALUES (1)")
            .await
            .unwrap()
            .collect()
            .await
            .unwrap();
        ctx.sql("CREATE TABLE a_b_other AS VALUES (2)")
            .await
            .unwrap()
            .collect()
            .await
            .unwrap();
        let allowed: HashSet<String> = ["a_b_ok".to_string()].into();
        let scans = |sql: &'static str| {
            let ctx = ctx.clone();
            let allowed = allowed.clone();
            async move {
                let df = ctx
                    .sql_with_options(sql, read_only_sql_options())
                    .await
                    .unwrap();
                super::unchecked_scans(df.logical_plan(), &allowed).unwrap()
            }
        };
        assert!(scans("SELECT * FROM a_b_ok").await.is_empty());
        assert_eq!(scans("SELECT * FROM a_b_other").await, vec!["a_b_other"]);
        assert_eq!(
            scans("SELECT * FROM a_b_ok WHERE column1 IN (SELECT column1 FROM a_b_other)").await,
            vec!["a_b_other"]
        );
        assert!(!scans("SELECT * FROM information_schema.tables")
            .await
            .is_empty());
    }

    #[tokio::test]
    async fn read_only_refusal_leaves_shared_context_clean() {
        let ctx = ReadOnlyCtx::new();
        let _ = ctx
            .sql_with_options(
                "CREATE EXTERNAL TABLE leak STORED AS CSV LOCATION '/etc/passwd'",
                read_only_sql_options(),
            )
            .await;
        assert!(ctx.table_exist("leak").unwrap() == false);
    }

    use super::parse_metadata_count;
    use super::ShieldUserContext;
    use crate::flight::introspection::Principal;
    use crate::query::sql_parser::extract_table_references;

    #[test]
    fn shield_context_comes_from_the_introspected_principal() {
        // An API-key caller has no JWT to decode; Shield must still see a user
        // (otherwise policy evaluation would be skipped entirely).
        let p = Principal {
            sub: "catalyst-user-id".into(),
            principal_type: "service_account".into(),
            email: "svc@x.test".into(),
            is_super_admin: false,
            group_ids: vec!["g1".into()],
            group_names: vec!["analysts".into()],
            token_type: "service_key".into(),
            permissions: Default::default(),
        };
        let ctx = ShieldUserContext::from_principal(&p);
        assert_eq!(ctx.user_id, "catalyst-user-id");
        assert_eq!(ctx.group_ids, vec!["g1"]);
        assert_eq!(ctx.group_names, vec!["analysts"]);
        assert_eq!(ctx.email, "svc@x.test");
        assert!(!ctx.is_super_admin);
    }

    fn shield_executor(secret: Option<&str>) -> super::QueryExecutor {
        let mut config = crate::config::Config::default();
        config.auth.jwt_secret = secret.map(String::from);
        let catalog = std::sync::Arc::new(
            crate::catalog::RestCatalogClient::from_config_and_env(&config.catalog).unwrap(),
        );
        let mut ex = super::QueryExecutor::new(catalog, &config).unwrap();
        // Enabled, fail-closed Shield pointing nowhere: reaching it would error
        // differently from the identity denial asserted below.
        ex.set_shield_client(std::sync::Arc::new(crate::policy::ShieldClient::new(
            "http://127.0.0.1:1",
            true,
            false,
        )));
        ex
    }

    #[tokio::test]
    async fn shield_enabled_without_identity_is_denied() {
        let ex = shield_executor(None);
        for token in [None, Some("sk_live_not_a_jwt"), Some("garbage")] {
            let err = ex
                .execute_sql_as("SELECT * FROM cat.ns.t", token, None)
                .await
                .unwrap_err();
            assert_eq!(
                err.to_string(),
                super::NO_IDENTITY_DENIAL,
                "token {token:?}"
            );
        }
    }

    #[tokio::test]
    async fn shield_enabled_with_undecodable_jwt_is_denied_even_with_secret() {
        let ex = shield_executor(Some("super-secret-jwt-key-for-testing-purposes"));
        let err = ex
            .execute_sql_as("SELECT * FROM cat.ns.t", Some("not.a.jwt"), None)
            .await
            .unwrap_err();
        assert_eq!(err.to_string(), super::NO_IDENTITY_DENIAL);
    }

    /// A Shield stub that denies every table named `secret`.
    async fn mock_shield() -> String {
        use axum::{routing::post, Json, Router};
        let app = Router::new().route(
            "/evaluate",
            post(
                |Json(req): Json<crate::policy::models::EvalRequest>| async move {
                    let results = req
                        .tables
                        .iter()
                        .map(|t| crate::policy::models::EvalResult {
                            table: format!("{}.{}.{}", t.catalog, t.namespace, t.table),
                            allowed: t.table != "secret",
                            matched_policy: None,
                            denial_reason: None,
                        })
                        .collect();
                    Json(crate::policy::models::EvalResponse {
                        results,
                        masking: vec![],
                        row_filters: vec![],
                    })
                },
            ),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        format!("http://{addr}")
    }

    fn user(sub: &str) -> Principal {
        Principal {
            sub: sub.into(),
            principal_type: "user".into(),
            email: String::new(),
            is_super_admin: false,
            group_ids: vec![],
            group_names: vec![],
            token_type: "jwt".into(),
            permissions: Default::default(),
        }
    }

    #[tokio::test]
    async fn shield_denied_tables_reports_denied_and_unevaluable_ids() {
        let mut ex = shield_executor(None);
        ex.set_shield_client(std::sync::Arc::new(crate::policy::ShieldClient::new(
            &mock_shield().await,
            true,
            false,
        )));
        let ids: Vec<String> = ["c.n.public", "c.n.secret", "bare.table"]
            .map(String::from)
            .to_vec();
        let denied = ex
            .shield_denied_tables(None, Some(&user("u-1")), &ids)
            .await
            .unwrap();
        let mut denied: Vec<String> = denied.into_iter().collect();
        denied.sort();
        assert_eq!(
            denied,
            vec!["bare.table".to_string(), "c.n.secret".to_string()]
        );
    }

    #[tokio::test]
    async fn shield_denied_tables_fails_closed_without_identity() {
        let ex = shield_executor(None);
        let err = ex
            .shield_denied_tables(None, None, &["c.n.t".to_string()])
            .await
            .unwrap_err();
        assert_eq!(err.to_string(), super::NO_IDENTITY_DENIAL);
    }

    #[tokio::test]
    async fn shield_denied_tables_is_empty_when_shield_is_off() {
        let config = crate::config::Config::default();
        let catalog = std::sync::Arc::new(
            crate::catalog::RestCatalogClient::from_config_and_env(&config.catalog).unwrap(),
        );
        let ex = super::QueryExecutor::new(catalog, &config).unwrap();
        let denied = ex
            .shield_denied_tables(None, None, &["c.n.secret".to_string()])
            .await
            .unwrap();
        assert!(denied.is_empty());
    }

    #[tokio::test]
    async fn identified_principal_reaches_shield() {
        let ex = shield_executor(None);
        let p = Principal {
            sub: "u-1".into(),
            principal_type: "user".into(),
            email: String::new(),
            is_super_admin: false,
            group_ids: vec![],
            group_names: vec![],
            token_type: "jwt".into(),
            permissions: Default::default(),
        };
        let err = ex
            .execute_sql_as("SELECT * FROM cat.ns.t", None, Some(&p))
            .await
            .unwrap_err();
        // Past the identity check: the failure is Shield being unreachable.
        assert_ne!(err.to_string(), super::NO_IDENTITY_DENIAL);
        assert!(err.to_string().contains("Shield"), "{err}");
    }

    #[test]
    fn jwt_user_metadata_super_admin_claim_is_ignored() {
        use jsonwebtoken::{encode, EncodingKey, Header};
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let mut config = crate::config::Config::default();
        config.auth.jwt_secret = Some(secret.into());
        let claims = serde_json::json!({
            "sub": "u-1", "exp": chrono::Utc::now().timestamp() + 3600,
            "user_metadata": {"is_super_admin": true},
        });
        let token = encode(
            &Header::default(),
            &claims,
            &EncodingKey::from_secret(secret.as_bytes()),
        )
        .unwrap();
        let (uid, groups, is_super_admin) =
            super::QueryExecutor::extract_user_context(Some(&token), &config);
        assert_eq!(uid.as_deref(), Some("u-1"));
        assert!(groups.is_empty());
        assert!(
            !is_super_admin,
            "user_metadata must never grant super-admin"
        );
    }

    #[test]
    fn jwt_with_wrong_aud_yields_no_identity_but_absent_aud_is_accepted() {
        use jsonwebtoken::{encode, EncodingKey, Header};
        let secret = "super-secret-jwt-key-for-testing-purposes";
        let mut config = crate::config::Config::default();
        config.auth.jwt_secret = Some(secret.into());
        let mk = |aud: Option<&str>| {
            let mut claims =
                serde_json::json!({"sub": "u-1", "exp": chrono::Utc::now().timestamp() + 3600});
            if let Some(a) = aud {
                claims["aud"] = serde_json::json!(a);
            }
            encode(
                &Header::default(),
                &claims,
                &EncodingKey::from_secret(secret.as_bytes()),
            )
            .unwrap()
        };
        let aud = config.auth.jwt_audience.clone();
        let uid = |t: &str| super::QueryExecutor::extract_user_context(Some(t), &config).0;
        assert_eq!(uid(&mk(Some("someone-else"))), None);
        assert_eq!(uid(&mk(Some(&aud))).as_deref(), Some("u-1"));
        assert_eq!(uid(&mk(None)).as_deref(), Some("u-1"));
    }

    #[test]
    fn metadata_count_is_used_only_without_delete_files() {
        let live = |props: &[(&str, &str)]| {
            super::live_records(
                &props
                    .iter()
                    .map(|(k, v)| (k.to_string(), v.to_string()))
                    .collect(),
            )
        };
        assert_eq!(
            live(&[("total-records", "100"), ("total-delete-files", "0")]),
            Some(100)
        );
        // 100 rows written, some of them deleted since
        assert_eq!(
            live(&[("total-records", "100"), ("total-delete-files", "3")]),
            None
        );
        // the writer did not say
        assert_eq!(live(&[("total-records", "100")]), None);
        assert_eq!(live(&[("total-delete-files", "0")]), None);
        assert_eq!(
            live(&[("total-records", "x"), ("total-delete-files", "0")]),
            None
        );
    }

    #[test]
    fn test_metadata_count_bare_with_alias() {
        let refs = vec!["bench.bench_tpch.lineitem".to_string()];
        let got =
            parse_metadata_count("SELECT count(*) AS n FROM bench.bench_tpch.lineitem", &refs);
        assert_eq!(
            got,
            Some(("bench.bench_tpch.lineitem".to_string(), "n".to_string()))
        );
    }

    #[test]
    fn test_metadata_count_bare_no_alias_defaults_to_count_star() {
        let refs = vec!["a.b.c".to_string()];
        let got = parse_metadata_count("select COUNT( * ) from a.b.c", &refs);
        assert_eq!(got, Some(("a.b.c".to_string(), "count(*)".to_string())));
    }

    #[test]
    fn test_metadata_count_rejects_filtered_grouped_joined() {
        let refs = vec!["a.b.c".to_string()];
        // WHERE / GROUP BY / extra columns must NOT use the fast-path.
        assert_eq!(
            parse_metadata_count("SELECT count(*) FROM a.b.c WHERE x > 1", &refs),
            None
        );
        assert_eq!(
            parse_metadata_count("SELECT count(*) FROM a.b.c GROUP BY x", &refs),
            None
        );
        assert_eq!(
            parse_metadata_count("SELECT x, count(*) FROM a.b.c", &refs),
            None
        );
        assert_eq!(
            parse_metadata_count("SELECT count(x) FROM a.b.c", &refs),
            None
        );
    }

    #[test]
    fn test_metadata_count_rejects_multi_table_and_mismatch() {
        // More than one referenced table (e.g. a join) → not a bare count.
        let two = vec!["a.b.c".to_string(), "a.b.d".to_string()];
        assert_eq!(
            parse_metadata_count("SELECT count(*) FROM a.b.c", &two),
            None
        );
        // FROM target differs from the extracted ref → reject.
        let refs = vec!["a.b.c".to_string()];
        assert_eq!(
            parse_metadata_count("SELECT count(*) FROM x.y.z", &refs),
            None
        );
    }

    #[test]
    fn test_extract_table_references() {
        // Simple SELECT
        let tables = extract_table_references("SELECT * FROM baseball.mlb.batting");
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));

        // With JOIN
        let tables = extract_table_references(
            "SELECT a.* FROM baseball.mlb.batting a JOIN baseball.mlb.players b ON a.id = b.id",
        );
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));
        assert!(tables.contains(&"baseball.mlb.players".to_string()));

        // With WHERE clause
        let tables = extract_table_references("SELECT * FROM mydb.myns.mytable WHERE x > 10");
        assert!(tables.contains(&"mydb.myns.mytable".to_string()));
        assert!(!tables.contains(&"WHERE".to_string()));
    }
}

#[cfg(test)]
#[path = "executor_policy_tests.rs"]
mod policy_tests;

#[cfg(test)]
#[path = "executor_registration_tests.rs"]
mod registration_tests;
