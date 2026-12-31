//! Bounded-staleness table registration (CAT-265).
//!
//! A native Iceberg provider pins the snapshot it was built from. Registering it
//! once and never re-checking froze every table at its first-query snapshot
//! (writes never became visible; replicas disagreed). Each table is now
//! registered as a [`RefreshingTable`]: a provider that delegates to an inner
//! provider which can be swapped atomically. The executor re-checks the catalog
//! at most once per [`refresh_interval`] per table and swaps in a new provider
//! when the table's `metadata-location` changed. Plans already built keep the
//! provider they captured, so in-flight queries are unaffected.

use std::collections::HashMap;
use std::sync::{Arc, RwLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use async_trait::async_trait;
use datafusion::arrow::datatypes::SchemaRef;
use datafusion::catalog::{Session, TableProvider};
use datafusion::common::Statistics;
use datafusion::datasource::TableType;
use datafusion::error::Result as DfResult;
use datafusion::logical_expr::{Expr, TableProviderFilterPushDown};
use datafusion::physical_plan::ExecutionPlan;

/// Env override for the refresh interval, in seconds.
pub const REFRESH_ENV: &str = "FLIGHT_TABLE_REFRESH_SECONDS";
const DEFAULT_REFRESH_SECS: u64 = 10;
const MAX_REFRESH_SECS: u64 = 3600;

/// How long a table's catalog check stays valid before the next query reloads it.
/// `0` re-checks on every query. Invalid values fall back to the default.
pub fn refresh_interval() -> Duration {
    parse_refresh(std::env::var(REFRESH_ENV).ok().as_deref())
}

fn parse_refresh(raw: Option<&str>) -> Duration {
    let secs = raw
        .and_then(|v| v.trim().parse::<u64>().ok())
        .filter(|v| *v <= MAX_REFRESH_SECS)
        .unwrap_or(DEFAULT_REFRESH_SECS);
    Duration::from_secs(secs)
}

/// True when a table last checked at `checked_at` must be re-checked now.
pub fn needs_check(checked_at: Instant, now: Instant, ttl: Duration) -> bool {
    now.saturating_duration_since(checked_at) >= ttl
}

/// Catalog config key carrying when vended STS credentials expire (CAT-287).
pub const CREDENTIALS_EXPIRES_AT_KEY: &str = "s3.session-token-expires-at-ms";
/// Rebuild a provider whose vended credentials expire within this window.
/// The REST catalog never vends credentials with less than 15 min (default
/// 1 h lifetime) left, so a 10 min window renews before queries start failing.
pub const CREDENTIAL_RENEWAL_MARGIN: Duration = Duration::from_secs(600);

/// Expiry (unix ms) of the short-lived credentials in a catalog config, if any.
/// Static bucket keys carry no expiry and return `None`.
pub fn credentials_expire_at_ms(config: &HashMap<String, String>) -> Option<u64> {
    config
        .get(CREDENTIALS_EXPIRES_AT_KEY)?
        .trim()
        .parse::<u64>()
        .ok()
}

/// Wall-clock now in unix milliseconds.
pub fn now_unix_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

/// True when a provider built with credentials expiring at `current` should be
/// rebuilt from a catalog answer whose credentials expire at `latest`: the
/// current ones are inside `margin` AND the new ones last longer (so a catalog
/// still serving the same cached credentials never causes a rebuild loop).
pub fn credentials_need_renewal(
    current: Option<u64>,
    latest: Option<u64>,
    now_ms: u64,
    margin: Duration,
) -> bool {
    match (current, latest) {
        (Some(cur), Some(new)) => {
            new > cur && cur.saturating_sub(now_ms) <= margin.as_millis() as u64
        }
        // Static keys replaced by expiring ones (switch flipped): rebuild.
        (None, Some(_)) => true,
        // Expiring keys replaced by static ones (switch rolled back): rebuild.
        (Some(_), None) => true,
        (None, None) => false,
    }
}

/// Bookkeeping for one registered table.
#[derive(Debug, Clone)]
pub struct TableEntry {
    /// `metadata-location` the current provider was built from.
    pub metadata_location: String,
    /// When the catalog was last consulted for this table.
    pub checked_at: Instant,
    /// Swappable provider; `None` for the opt-in glob fallback (it re-lists
    /// files on every scan, so there is nothing to refresh).
    pub handle: Option<Arc<RefreshingTable>>,
    /// Expiry (unix ms) of the vended STS credentials the provider was built
    /// with; `None` for static bucket keys (CAT-287).
    pub credentials_expire_at_ms: Option<u64>,
}

/// A table provider whose underlying provider can be replaced atomically.
#[derive(Debug)]
pub struct RefreshingTable {
    inner: RwLock<Arc<dyn TableProvider>>,
}

impl RefreshingTable {
    pub fn new(inner: Arc<dyn TableProvider>) -> Self {
        Self {
            inner: RwLock::new(inner),
        }
    }

    /// The provider queries planned from now on will use.
    pub fn current(&self) -> Arc<dyn TableProvider> {
        self.inner
            .read()
            .expect("refreshing table lock poisoned")
            .clone()
    }

    /// Replace the provider; plans already built keep the old one.
    pub fn swap(&self, next: Arc<dyn TableProvider>) {
        *self.inner.write().expect("refreshing table lock poisoned") = next;
    }
}

#[async_trait]
impl TableProvider for RefreshingTable {
    fn schema(&self) -> SchemaRef {
        self.current().schema()
    }

    fn table_type(&self) -> TableType {
        self.current().table_type()
    }

    async fn scan(
        &self,
        state: &dyn Session,
        projection: Option<&Vec<usize>>,
        filters: &[Expr],
        limit: Option<usize>,
    ) -> DfResult<Arc<dyn ExecutionPlan>> {
        let inner = self.current();
        inner.scan(state, projection, filters, limit).await
    }

    fn supports_filters_pushdown(
        &self,
        filters: &[&Expr],
    ) -> DfResult<Vec<TableProviderFilterPushDown>> {
        self.current().supports_filters_pushdown(filters)
    }

    fn statistics(&self) -> Option<Statistics> {
        self.current().statistics()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use datafusion::arrow::array::Int64Array;
    use datafusion::arrow::datatypes::{DataType, Field, Schema};
    use datafusion::arrow::record_batch::RecordBatch;
    use datafusion::datasource::MemTable;
    use datafusion::prelude::SessionContext;

    fn mem_table(values: &[i64]) -> Arc<dyn TableProvider> {
        let schema = Arc::new(Schema::new(vec![Field::new("x", DataType::Int64, false)]));
        let batches = if values.is_empty() {
            vec![]
        } else {
            vec![RecordBatch::try_new(
                schema.clone(),
                vec![Arc::new(Int64Array::from(values.to_vec()))],
            )
            .unwrap()]
        };
        Arc::new(MemTable::try_new(schema, vec![batches]).unwrap())
    }

    async fn count(ctx: &SessionContext) -> i64 {
        let batches = ctx
            .sql("SELECT count(*) AS n FROM t")
            .await
            .unwrap()
            .collect()
            .await
            .unwrap();
        batches[0]
            .column(0)
            .as_any()
            .downcast_ref::<Int64Array>()
            .unwrap()
            .value(0)
    }

    #[test]
    fn refresh_interval_parsing() {
        assert_eq!(parse_refresh(None), Duration::from_secs(10));
        assert_eq!(parse_refresh(Some("30")), Duration::from_secs(30));
        assert_eq!(parse_refresh(Some("0")), Duration::from_secs(0));
        assert_eq!(parse_refresh(Some("abc")), Duration::from_secs(10));
        assert_eq!(parse_refresh(Some("-1")), Duration::from_secs(10));
        assert_eq!(parse_refresh(Some("999999")), Duration::from_secs(10));
    }

    #[test]
    fn needs_check_respects_ttl() {
        let t0 = Instant::now();
        let ttl = Duration::from_secs(10);
        assert!(!needs_check(t0, t0 + Duration::from_secs(9), ttl));
        assert!(needs_check(t0, t0 + Duration::from_secs(10), ttl));
        assert!(needs_check(t0, t0, Duration::ZERO));
        // A clock that appears to go backwards never forces a check storm.
        assert!(!needs_check(t0 + Duration::from_secs(5), t0, ttl));
    }

    #[test]
    fn credentials_expiry_parsing() {
        let mut cfg = HashMap::new();
        assert_eq!(credentials_expire_at_ms(&cfg), None);
        cfg.insert(
            CREDENTIALS_EXPIRES_AT_KEY.to_string(),
            "1700000000000".to_string(),
        );
        assert_eq!(credentials_expire_at_ms(&cfg), Some(1_700_000_000_000));
        cfg.insert(CREDENTIALS_EXPIRES_AT_KEY.to_string(), "soon".to_string());
        assert_eq!(credentials_expire_at_ms(&cfg), None);
    }

    #[test]
    fn credential_renewal_rules() {
        let m = Duration::from_secs(600);
        let now = 1_000_000_000u64;
        let far = now + 3_600_000;
        let near = now + 300_000;
        // Static keys stay static: never renew.
        assert!(!credentials_need_renewal(None, None, now, m));
        // Plenty of lifetime left: keep the provider.
        assert!(!credentials_need_renewal(Some(far), Some(far + 1), now, m));
        // Inside the margin and the catalog has newer credentials: rebuild.
        assert!(credentials_need_renewal(Some(near), Some(far), now, m));
        // Already expired and newer ones exist: rebuild.
        assert!(credentials_need_renewal(Some(now - 1), Some(far), now, m));
        // Inside the margin but the catalog still serves the same ones: no loop.
        assert!(!credentials_need_renewal(Some(near), Some(near), now, m));
        // Switch flipped either way: rebuild once.
        assert!(credentials_need_renewal(None, Some(far), now, m));
        assert!(credentials_need_renewal(Some(far), None, now, m));
    }

    /// Swapping the inner provider makes new queries see the new snapshot
    /// without re-registering the table (no deregister/register race).
    #[tokio::test]
    async fn swap_is_visible_to_new_queries() {
        let ctx = SessionContext::new();
        let table = Arc::new(RefreshingTable::new(mem_table(&[1, 2])));
        ctx.register_table("t", table.clone()).unwrap();
        assert_eq!(count(&ctx).await, 2);
        table.swap(mem_table(&[1, 2, 3]));
        assert_eq!(count(&ctx).await, 3);
    }

    /// An empty (no-snapshot) table picks up its first data after a swap.
    #[tokio::test]
    async fn empty_table_becomes_non_empty() {
        let ctx = SessionContext::new();
        let table = Arc::new(RefreshingTable::new(mem_table(&[])));
        ctx.register_table("t", table.clone()).unwrap();
        assert_eq!(count(&ctx).await, 0);
        table.swap(mem_table(&[7]));
        assert_eq!(count(&ctx).await, 1);
    }

    /// A plan built before the swap keeps reading the provider it captured.
    #[tokio::test]
    async fn in_flight_plan_keeps_its_snapshot() {
        let ctx = SessionContext::new();
        let table = Arc::new(RefreshingTable::new(mem_table(&[1, 2])));
        ctx.register_table("t", table.clone()).unwrap();
        let plan = ctx
            .sql("SELECT x FROM t")
            .await
            .unwrap()
            .create_physical_plan()
            .await
            .unwrap();
        table.swap(mem_table(&[1, 2, 3, 4]));
        let batches = datafusion::physical_plan::collect(plan, ctx.task_ctx())
            .await
            .unwrap();
        let rows: usize = batches.iter().map(|b| b.num_rows()).sum();
        assert_eq!(rows, 2);
    }
}
