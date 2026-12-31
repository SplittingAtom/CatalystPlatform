//! Bypass regressions for Shield masks and row filters on the DataFusion path
//! (CAT-283). A `MemTable` stands in for the shared Iceberg provider.

use std::collections::HashMap;
use std::sync::Arc;

use arrow::array::{Array, Int64Array, StringArray};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::record_batch::RecordBatch;
use datafusion::catalog::TableProvider;
use datafusion::datasource::MemTable;
use datafusion::prelude::SessionContext;
use sha2::{Digest, Sha256};

use super::*;
use crate::policy::models::{MaskingDirective, RowFilterDirective};
use crate::query::executor::read_only_sql_options;

const T: &str = "gate0.demo.customers";
const T_NAME: &str = "gate0_demo_customers";
const O: &str = "gate0.demo.orders";
const O_NAME: &str = "gate0_demo_orders";
const SALT: &str = "unit-test-salt";

fn customers() -> Arc<dyn TableProvider> {
    let schema = Arc::new(Schema::new(vec![
        Field::new("id", DataType::Int64, false),
        Field::new("email", DataType::Utf8, true),
        Field::new("region", DataType::Utf8, true),
        Field::new("salary", DataType::Int64, true),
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
            Arc::new(Int64Array::from(vec![100, 200, 300])),
        ],
    )
    .unwrap();
    Arc::new(MemTable::try_new(schema, vec![vec![batch]]).unwrap())
}

fn orders() -> Arc<dyn TableProvider> {
    let schema = Arc::new(Schema::new(vec![
        Field::new("order_id", DataType::Int64, false),
        Field::new("customer_id", DataType::Int64, false),
    ]));
    let batch = RecordBatch::try_new(
        schema.clone(),
        vec![
            Arc::new(Int64Array::from(vec![10, 20, 30])),
            Arc::new(Int64Array::from(vec![1, 2, 3])),
        ],
    )
    .unwrap();
    Arc::new(MemTable::try_new(schema, vec![vec![batch]]).unwrap())
}

fn mask(column: &str, function: &str) -> MaskingDirective {
    let mut config = HashMap::new();
    if function == "hash" {
        config.insert("hash_salt".to_string(), serde_json::json!(SALT));
    }
    MaskingDirective {
        table: T.to_string(),
        column: column.to_string(),
        function: function.to_string(),
        config,
        matched_policy: "p-1".to_string(),
    }
}

fn filter(expression: &str) -> RowFilterDirective {
    RowFilterDirective {
        table: T.to_string(),
        expression: expression.to_string(),
        matched_policy: "p-2".to_string(),
    }
}

/// Same formula as core/data_policies/enforcement.py: sha256(salt || text)[:16].
fn expected_hash(value: &str) -> String {
    let mut h = Sha256::new();
    h.update(SALT.as_bytes());
    h.update(value.as_bytes());
    format!("{:x}", h.finalize())[..16].to_string()
}

fn ctx_with(masks: &[MaskingDirective], filters: &[RowFilterDirective]) -> SessionContext {
    let base = SessionContext::new();
    let ctx = request_context(&base);
    register_policy_table(&ctx, T_NAME, T, customers(), masks, filters).unwrap();
    register_policy_table(&ctx, O_NAME, O, orders(), masks, filters).unwrap();
    ctx
}

fn email_masked() -> SessionContext {
    ctx_with(&[mask("email", "hash")], &[])
}

async fn run(ctx: &SessionContext, sql: &str) -> Vec<RecordBatch> {
    ctx.sql_with_options(sql, read_only_sql_options())
        .await
        .unwrap_or_else(|e| panic!("plan {sql}: {e}"))
        .collect()
        .await
        .unwrap_or_else(|e| panic!("run {sql}: {e}"))
}

/// Every value of every column, rendered as text.
async fn all_text(ctx: &SessionContext, sql: &str) -> Vec<String> {
    let batches = run(ctx, sql).await;
    let opts = arrow::util::display::FormatOptions::default();
    let mut out = Vec::new();
    for b in &batches {
        for c in b.columns() {
            let f = arrow::util::display::ArrayFormatter::try_new(c.as_ref(), &opts).unwrap();
            (0..c.len()).for_each(|i| out.push(f.value(i).to_string()));
        }
    }
    out
}

async fn count(ctx: &SessionContext, sql: &str) -> i64 {
    let batches = run(ctx, sql).await;
    batches[0]
        .column(0)
        .as_any()
        .downcast_ref::<Int64Array>()
        .unwrap()
        .value(0)
}

fn leaks_raw_email(values: &[String]) -> bool {
    values.iter().any(|v| v.contains("@x.com"))
}

async fn assert_no_raw_email(ctx: &SessionContext, sql: &str) {
    let values = all_text(ctx, sql).await;
    assert!(
        !leaks_raw_email(&values),
        "{sql} leaked raw emails: {values:?}"
    );
}

#[tokio::test]
async fn plain_select_is_hashed_with_python_compatible_hash() {
    let values = all_text(
        &email_masked(),
        &format!("SELECT email FROM {T_NAME} ORDER BY id"),
    )
    .await;
    assert_eq!(
        values,
        vec![
            expected_hash("alice@x.com"),
            expected_hash("bob@x.com"),
            expected_hash("carol@x.com")
        ]
    );
}

#[tokio::test]
async fn alias_does_not_unmask() {
    let ctx = email_masked();
    let values = all_text(
        &ctx,
        &format!("SELECT email AS x FROM {T_NAME} ORDER BY id"),
    )
    .await;
    assert_eq!(values[0], expected_hash("alice@x.com"));
}

#[tokio::test]
async fn expressions_subqueries_ctes_and_joins_do_not_unmask() {
    let ctx = email_masked();
    for sql in [
        format!("SELECT upper(email) FROM {T_NAME}"),
        format!("SELECT concat(email, '') AS e FROM {T_NAME}"),
        format!("SELECT CAST(email AS VARCHAR) FROM {T_NAME}"),
        format!("SELECT x FROM (SELECT email AS x FROM {T_NAME}) s"),
        format!("WITH c AS (SELECT email AS e FROM {T_NAME}) SELECT e FROM c"),
        format!("SELECT c.email AS m FROM {O_NAME} o JOIN {T_NAME} c ON o.customer_id = c.id"),
        format!("SELECT c.email FROM {O_NAME} o, {T_NAME} c WHERE o.customer_id = c.id"),
        format!("SELECT email, count(*) FROM {T_NAME} GROUP BY email ORDER BY email"),
        format!("SELECT first_value(email) OVER (ORDER BY id) AS w FROM {T_NAME}"),
        format!("SELECT email FROM {T_NAME} UNION SELECT 'z'"),
        format!("SELECT max(email) AS m, min(email) FROM {T_NAME}"),
        format!("SELECT string_agg(email, ',') FROM {T_NAME}"),
        format!("SELECT * FROM {T_NAME} c"),
        format!("SELECT (SELECT max(email) FROM {T_NAME}) AS s"),
    ] {
        assert_no_raw_email(&ctx, &sql).await;
    }
}

#[tokio::test]
async fn predicates_see_masked_values_not_raw() {
    let ctx = email_masked();
    let probe = format!("SELECT count(*) FROM {T_NAME} WHERE email = 'alice@x.com'");
    assert_eq!(count(&ctx, &probe).await, 0);
    let like = format!("SELECT count(*) FROM {T_NAME} WHERE email LIKE 'a%@x.com'");
    assert_eq!(count(&ctx, &like).await, 0);
}

#[tokio::test]
async fn explain_never_shows_the_salt_or_raw_values() {
    let ctx = email_masked();
    for sql in [
        format!("EXPLAIN SELECT email AS x FROM {T_NAME}"),
        format!("EXPLAIN VERBOSE SELECT email AS x FROM {T_NAME} WHERE email = 'q'"),
        format!("EXPLAIN ANALYZE SELECT email AS x FROM {T_NAME}"),
    ] {
        let text = all_text(&ctx, &sql).await.join("\n");
        assert!(!text.contains(SALT), "{sql} printed the salt");
        assert!(!leaks_raw_email(&[text]), "{sql} printed raw values");
    }
}

#[tokio::test]
async fn nullify_keeps_type_and_redact_partial_are_strings() {
    let ctx = ctx_with(
        &[
            mask("salary", "nullify"),
            mask("email", "partial"),
            mask("region", "redact"),
        ],
        &[],
    );
    let batches = run(
        &ctx,
        &format!("SELECT salary, email, region FROM {T_NAME} ORDER BY id"),
    )
    .await;
    let schema = batches[0].schema();
    assert_eq!(schema.field(0).data_type(), &DataType::Int64);
    assert_eq!(batches[0].column(0).null_count(), 3);
    let email = batches[0]
        .column(1)
        .as_any()
        .downcast_ref::<StringArray>()
        .unwrap();
    assert_eq!(email.value(0), "*******.com");
    let region = batches[0]
        .column(2)
        .as_any()
        .downcast_ref::<StringArray>()
        .unwrap();
    assert_eq!(region.value(0), "***");
}

#[tokio::test]
async fn mask_matching_is_case_insensitive_on_table_and_column() {
    let mut d = mask("EMAIL", "hash");
    d.table = T.to_uppercase();
    let ctx = ctx_with(&[d], &[]);
    assert_no_raw_email(&ctx, &format!("SELECT email AS x FROM {T_NAME}")).await;
}

#[tokio::test]
async fn row_filter_applies_to_every_reference() {
    let ctx = ctx_with(&[], &[filter("region = 'US'")]);
    for sql in [
        format!("SELECT count(*) FROM {T_NAME}"),
        format!("SELECT count(*) FROM {O_NAME} o, {T_NAME} c WHERE o.customer_id = c.id"),
        format!("SELECT count(*) FROM {O_NAME} o JOIN {T_NAME} c ON o.customer_id = c.id"),
        format!("SELECT count(*) FROM (SELECT * FROM {T_NAME}) s"),
        format!("WITH c AS (SELECT id FROM {T_NAME}) SELECT count(*) FROM c"),
        format!("SELECT count(*) FROM {T_NAME} WHERE region = 'EU' OR 1 = 1"),
    ] {
        assert_eq!(count(&ctx, &sql).await, 2, "{sql}");
    }
}

#[tokio::test]
async fn row_filter_runs_on_raw_values_before_masking() {
    let ctx = ctx_with(&[mask("email", "hash")], &[filter("email LIKE 'a%'")]);
    let values = all_text(&ctx, &format!("SELECT email FROM {T_NAME}")).await;
    assert_eq!(values, vec![expected_hash("alice@x.com")]);
}

#[tokio::test]
async fn several_row_filters_are_anded() {
    let ctx = ctx_with(&[], &[filter("region = 'US'"), filter("salary > 100")]);
    assert_eq!(
        count(&ctx, &format!("SELECT count(*) FROM {T_NAME}")).await,
        1
    );
}

#[tokio::test]
async fn unplannable_row_filter_fails_closed_with_policy_error() {
    let base = SessionContext::new();
    let ctx = request_context(&base);
    register_policy_table(&ctx, O_NAME, O, orders(), &[], &[]).unwrap();
    for bad in [
        "no_such_column = 1",
        "id IN (SELECT id FROM other.ns.t)",
        "id IN (SELECT customer_id FROM gate0_demo_orders)",
        "EXISTS (SELECT 1 FROM gate0_demo_orders)",
        "region = ",
        "region = 'US') OR (1 = 1",
    ] {
        let err =
            register_policy_table(&ctx, T_NAME, T, customers(), &[], &[filter(bad)]).unwrap_err();
        assert!(
            err.downcast_ref::<PolicyError>().is_some(),
            "{bad}: {err:#}"
        );
    }
}

#[tokio::test]
async fn per_request_contexts_do_not_share_policies() {
    let base = SessionContext::new();
    let shared = customers();
    let masked = request_context(&base);
    register_policy_table(
        &masked,
        T_NAME,
        T,
        shared.clone(),
        &[mask("email", "hash")],
        &[],
    )
    .unwrap();
    let open = request_context(&base);
    register_policy_table(&open, T_NAME, T, shared, &[], &[]).unwrap();
    let sql = format!("SELECT email FROM {T_NAME}");
    assert_no_raw_email(&masked, &sql).await;
    assert!(leaks_raw_email(&all_text(&open, &sql).await));
    assert!(base.table_exist(T_NAME).unwrap() == false);
}

#[tokio::test]
async fn information_schema_reports_masked_types() {
    let ctx = ctx_with(&[mask("salary", "hash")], &[]);
    let provider = ctx.table_provider(T_NAME).await.unwrap();
    let schema = provider.schema();
    assert_eq!(
        schema.field_with_name("salary").unwrap().data_type(),
        &DataType::Utf8
    );
}

#[tokio::test]
async fn unrestricted_tables_are_registered_as_is() {
    let ctx = ctx_with(&[], &[]);
    let values = all_text(&ctx, &format!("SELECT email FROM {T_NAME} ORDER BY id")).await;
    assert_eq!(values[0], "alice@x.com");
}

#[test]
fn metadata_schema_matches_the_policy_view_schema() {
    let fields = vec![
        Field::new("id", DataType::Int64, false),
        Field::new("email", DataType::Utf8, false),
        Field::new("salary", DataType::Int64, false),
        Field::new("region", DataType::Utf8, false),
    ];
    let mut other_table = mask("region", "redact");
    other_table.table = O.to_string();
    let masks = [
        mask("EMAIL", "hash"),
        mask("salary", "nullify"),
        other_table,
    ];
    let out = masked_fields(T, &fields, &masks);
    assert_eq!(out[0], fields[0]);
    assert_eq!(out[1], Field::new("email", DataType::Utf8, true));
    assert_eq!(out[2], Field::new("salary", DataType::Int64, true));
    assert_eq!(out[3], fields[3]);
}
