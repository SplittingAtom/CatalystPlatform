//! End-to-end executor tests for Shield masks and row filters (CAT-283):
//! the executor itself must return policy-applied rows, whatever the SQL.

use std::collections::HashMap;
use std::sync::Arc;
use std::time::Instant;

use arrow::array::{Array, Int64Array, StringArray};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::record_batch::RecordBatch;
use datafusion::datasource::MemTable;

use crate::flight::introspection::Principal;
use crate::policy::models::{
    EvalRequest, EvalResponse, EvalResult, MaskingDirective, RowFilterDirective,
};
use crate::query::policy_view::PolicyError;
use crate::query::refreshing_table::{RefreshingTable, TableEntry};

const TABLE: &str = "gate0.demo.customers";

/// Shield stub: allow everything, hash `email` (with `salt`), keep region US.
async fn masking_shield(salt: Option<&'static str>) -> String {
    use axum::{routing::post, Json, Router};
    let app = Router::new().route(
        "/evaluate",
        post(move |Json(req): Json<EvalRequest>| async move {
            let results = req
                .tables
                .iter()
                .map(|t| EvalResult {
                    table: format!("{}.{}.{}", t.catalog, t.namespace, t.table),
                    allowed: true,
                    matched_policy: None,
                    denial_reason: None,
                })
                .collect();
            let mut config = HashMap::new();
            if let Some(s) = salt {
                config.insert("hash_salt".to_string(), serde_json::json!(s));
            }
            let masking = vec![MaskingDirective {
                table: TABLE.into(),
                column: "email".into(),
                function: "hash".into(),
                config,
                matched_policy: "p-mask".into(),
            }];
            let row_filters = vec![RowFilterDirective {
                table: TABLE.into(),
                expression: "region = 'US'".into(),
                matched_policy: "p-rf".into(),
            }];
            Json(EvalResponse {
                results,
                masking,
                row_filters,
            })
        }),
    );
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    format!("http://{addr}")
}

fn customers() -> Arc<RefreshingTable> {
    let schema = Arc::new(Schema::new(vec![
        Field::new("id", DataType::Int64, false),
        Field::new("email", DataType::Utf8, true),
        Field::new("region", DataType::Utf8, true),
    ]));
    let batch = RecordBatch::try_new(
        schema.clone(),
        vec![
            Arc::new(Int64Array::from(vec![1, 2, 3])),
            Arc::new(StringArray::from(vec![
                "alice@x.com",
                "bob@x.com",
                "carol@x.com",
            ])),
            Arc::new(StringArray::from(vec!["US", "EU", "US"])),
        ],
    )
    .unwrap();
    Arc::new(RefreshingTable::new(Arc::new(
        MemTable::try_new(schema, vec![vec![batch]]).unwrap(),
    )))
}

/// An executor whose shared registry already holds the table (fresh, so no
/// catalog round-trip) and whose Shield returns a hash mask + row filter.
async fn executor(salt: Option<&'static str>) -> super::QueryExecutor {
    let config = crate::config::Config::default();
    let catalog =
        Arc::new(crate::catalog::RestCatalogClient::from_config_and_env(&config.catalog).unwrap());
    let mut ex = super::QueryExecutor::new(catalog, &config).unwrap();
    ex.set_shield_client(Arc::new(crate::policy::ShieldClient::new(
        &masking_shield(salt).await,
        true,
        false,
    )));
    let handle = customers();
    ex.ctx
        .register_table("gate0_demo_customers", handle.clone())
        .unwrap();
    ex.registered_tables.lock().unwrap().insert(
        TABLE.to_string(),
        TableEntry {
            metadata_location: "m1".into(),
            checked_at: Instant::now(),
            handle: Some(handle),
            credentials_expire_at_ms: None,
        },
    );
    ex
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

fn texts(batches: &[RecordBatch]) -> Vec<String> {
    let opts = arrow::util::display::FormatOptions::default();
    let mut out = Vec::new();
    for b in batches {
        for c in b.columns() {
            let f = arrow::util::display::ArrayFormatter::try_new(c.as_ref(), &opts).unwrap();
            (0..c.len()).for_each(|i| out.push(f.value(i).to_string()));
        }
    }
    out
}

#[tokio::test]
async fn alias_of_masked_column_is_masked_by_the_executor() {
    let ex = executor(Some("exec-test-salt")).await;
    for sql in [
        "SELECT email AS x FROM gate0.demo.customers",
        "SELECT upper(email) FROM gate0.demo.customers",
        "SELECT email FROM gate0.demo.customers",
        "EXPLAIN SELECT email AS x FROM gate0.demo.customers",
    ] {
        let batches = ex.execute_sql_as(sql, None, Some(&user())).await.unwrap();
        let values = texts(&batches);
        assert!(
            !values.iter().any(|v| v.contains("@x.com")),
            "{sql}: {values:?}"
        );
        assert!(
            !values.iter().any(|v| v.contains("exec-test-salt")),
            "{sql} printed the salt"
        );
    }
}

#[tokio::test]
async fn row_filter_survives_comma_joins_in_the_executor() {
    let ex = executor(Some("exec-test-salt")).await;
    let sql = "SELECT count(*) FROM (SELECT 1 AS k) a, gate0.demo.customers";
    let batches = ex.execute_sql_as(sql, None, Some(&user())).await.unwrap();
    let n = batches[0]
        .column(0)
        .as_any()
        .downcast_ref::<Int64Array>()
        .unwrap()
        .value(0);
    assert_eq!(n, 2);
}

#[tokio::test]
async fn row_filtered_count_never_takes_the_metadata_fast_path() {
    let ex = executor(Some("exec-test-salt")).await;
    let batches = ex
        .execute_sql_as(
            "SELECT count(*) FROM gate0.demo.customers",
            None,
            Some(&user()),
        )
        .await
        .unwrap();
    let n = batches[0]
        .column(0)
        .as_any()
        .downcast_ref::<Int64Array>()
        .unwrap()
        .value(0);
    assert_eq!(n, 2);
}

#[tokio::test]
async fn default_salt_hash_mask_is_a_policy_error_before_execution() {
    if std::env::var("MASKING_ALLOW_DEFAULT_SALT").is_ok()
        || std::env::var("MASKING_HASH_SALT").is_ok()
    {
        return; // environment opts out of the default-salt refusal
    }
    let ex = executor(None).await;
    let err = ex
        .execute_sql_as("SELECT id FROM gate0.demo.customers", None, Some(&user()))
        .await
        .unwrap_err();
    assert!(err.downcast_ref::<PolicyError>().is_some(), "{err:#}");
}

#[tokio::test]
async fn shared_context_keeps_the_raw_provider_and_no_policy_view() {
    let ex = executor(Some("exec-test-salt")).await;
    ex.execute_sql_as(
        "SELECT email FROM gate0.demo.customers",
        None,
        Some(&user()),
    )
    .await
    .unwrap();
    // The shared registration is still the unrestricted provider: policy views
    // live only in the per-request context.
    let shared = ex.ctx.table_provider("gate0_demo_customers").await.unwrap();
    assert!(shared.is::<RefreshingTable>());
}

#[tokio::test]
async fn shield_masks_reports_the_callers_masks_for_metadata_calls() {
    let ex = executor(Some("exec-test-salt")).await;
    let masks = ex.shield_masks(None, Some(&user()), TABLE).await.unwrap();
    assert_eq!(masks.len(), 1);
    assert_eq!(masks[0].column, "email");
    assert!(
        ex.shield_masks(None, None, TABLE).await.is_err(),
        "no identity fails closed"
    );
}
