//! Shield masks and row filters enforced at table registration (CAT-283).
//!
//! Masking used to run on the RESULT batches, matched by output column name,
//! so `SELECT email AS x` (or `upper(email)`, a CTE, a join...) returned raw
//! values; row filters were a regex SQL rewrite that missed comma joins. Both
//! are now part of the table itself: each Shield-restricted table is
//! registered, in a per-request [`SessionContext`], as a view over the shared
//! raw provider that filters rows (on raw values) and then replaces masked
//! columns with their masked values. User SQL can only ever reference the
//! view, so no alias, expression, subquery, join or EXPLAIN reaches the raw
//! column. The shared context keeps the unrestricted providers (CAT-265
//! refresh) and never sees a policy view, so nothing leaks across callers.

use std::collections::{BTreeMap, HashMap};
use std::hash::{Hash, Hasher};
use std::sync::Arc;

use anyhow::{Context, Result};
use arrow::datatypes::{DataType, Field};
use datafusion::catalog::view::ViewTable;
use datafusion::catalog::TableProvider;
use datafusion::common::tree_node::TreeNode;
use datafusion::common::{Column, DFSchema, ScalarValue};
use datafusion::datasource::provider_as_source;
use datafusion::error::{DataFusionError, Result as DfResult};
use datafusion::execution::session_state::SessionStateBuilder;
use datafusion::logical_expr::{
    lit, ColumnarValue, Expr, LogicalPlanBuilder, ScalarFunctionArgs, ScalarUDF, ScalarUDFImpl,
    Signature, Volatility,
};
use datafusion::prelude::SessionContext;

use crate::policy::masking::mask_column;
use crate::policy::models::{MaskingDirective, RowFilterDirective};

/// A data policy that cannot be applied (maps to POLICY_ERROR). Fail closed:
/// the query is refused rather than run without the policy.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PolicyError(pub String);

impl std::fmt::Display for PolicyError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for PolicyError {}

/// A fresh context for one request: the base context's config and runtime
/// (memory pool, object stores, spill dir) but an empty catalog, so only the
/// tables this request registers are visible.
pub fn request_context(base: &SessionContext) -> SessionContext {
    let state = SessionStateBuilder::new()
        .with_config(base.copied_config())
        .with_runtime_env(base.runtime_env())
        .with_default_features()
        .build();
    SessionContext::new_with_state(state)
}

/// Register `raw` under `session_name` in a per-request `ctx`, wrapped in a
/// policy view when Shield masks or row-filters `table_id` for this caller.
pub fn register_policy_table(
    ctx: &SessionContext,
    session_name: &str,
    table_id: &str,
    raw: Arc<dyn TableProvider>,
    masks: &[MaskingDirective],
    row_filters: &[RowFilterDirective],
) -> Result<()> {
    let masks: Vec<&MaskingDirective> = masks
        .iter()
        .filter(|d| d.table.eq_ignore_ascii_case(table_id))
        .collect();
    let filters: Vec<&RowFilterDirective> = row_filters
        .iter()
        .filter(|d| d.table.eq_ignore_ascii_case(table_id))
        .collect();
    let provider = if masks.is_empty() && filters.is_empty() {
        raw
    } else {
        policy_view(ctx, session_name, raw, &masks, &filters)?
    };
    ctx.register_table(session_name, provider)
        .with_context(|| format!("Failed to register table {table_id}"))?;
    Ok(())
}

/// `fields` as the policy view for `table_id` exposes them, for metadata
/// calls (Flight get_schema): masked columns become nullable Utf8, except
/// nullify which keeps its type (nullable).
pub fn masked_fields(table_id: &str, fields: &[Field], masks: &[MaskingDirective]) -> Vec<Field> {
    fields
        .iter()
        .map(|f| {
            let mask = masks.iter().find(|d| {
                d.table.eq_ignore_ascii_case(table_id) && d.column.eq_ignore_ascii_case(f.name())
            });
            match mask {
                None => f.clone(),
                Some(d) if d.function == "nullify" => f.clone().with_nullable(true),
                Some(_) => Field::new(f.name(), DataType::Utf8, true),
            }
        })
        .collect()
}

/// `SELECT <masked projection> FROM raw WHERE <row filters>` as a view.
fn policy_view(
    ctx: &SessionContext,
    session_name: &str,
    raw: Arc<dyn TableProvider>,
    masks: &[&MaskingDirective],
    filters: &[&RowFilterDirective],
) -> Result<Arc<dyn TableProvider>> {
    let builder = LogicalPlanBuilder::scan(session_name, provider_as_source(raw), None)
        .context("Failed to plan table scan")?;
    let schema = builder.schema().as_ref().clone();
    let builder = match row_filter_predicate(ctx, &schema, filters)? {
        Some(predicate) => builder
            .filter(predicate)
            .map_err(policy_err("row filter"))?,
        None => builder,
    };
    let projection = masked_projection(&schema, masks)?;
    let plan = builder
        .project(projection)
        .and_then(|b| b.build())
        .map_err(policy_err("masking"))?;
    Ok(Arc::new(ViewTable::new(plan, None)))
}

fn policy_err(what: &'static str) -> impl Fn(DataFusionError) -> anyhow::Error {
    move |e| PolicyError(format!("Data policy {what} cannot be applied: {e}")).into()
}

/// AND of every row filter, planned against the raw table's columns.
/// Expressions that read other tables are refused (same rule as the DuckDB
/// path: cross-table row filters are not supported).
fn row_filter_predicate(
    ctx: &SessionContext,
    schema: &DFSchema,
    filters: &[&RowFilterDirective],
) -> Result<Option<Expr>> {
    let mut predicate: Option<Expr> = None;
    for f in filters {
        let expr = ctx
            .parse_sql_expr(&f.expression, schema)
            .map_err(policy_err("row filter"))?;
        if reads_other_tables(&expr) {
            return Err(PolicyError(
                "Data policy row filter reads another table; not supported. Ask an admin to rewrite it."
                    .into(),
            )
            .into());
        }
        predicate = Some(match predicate {
            Some(p) => p.and(expr),
            None => expr,
        });
    }
    Ok(predicate)
}

fn reads_other_tables(expr: &Expr) -> bool {
    expr.exists(|e| {
        Ok(matches!(
            e,
            Expr::ScalarSubquery(_) | Expr::InSubquery(_) | Expr::Exists(_)
        ))
    })
    .unwrap_or(true)
}

/// Every raw column, masked ones replaced by their mask (same output name).
fn masked_projection(schema: &DFSchema, masks: &[&MaskingDirective]) -> Result<Vec<Expr>> {
    schema
        .iter()
        .map(|(qualifier, field)| {
            let column = Expr::Column(Column::from((qualifier, field)));
            match masks
                .iter()
                .find(|d| d.column.eq_ignore_ascii_case(field.name()))
            {
                Some(d) => Ok(mask_expr(d, column, field.data_type())?.alias(field.name())),
                None => Ok(column),
            }
        })
        .collect()
}

fn mask_expr(d: &MaskingDirective, column: Expr, data_type: &DataType) -> Result<Expr> {
    if d.function == "nullify" {
        // A typed NULL keeps the column's type (as before).
        let null = ScalarValue::try_from(data_type).map_err(policy_err("nullify mask"))?;
        return Ok(lit(null));
    }
    Ok(ScalarUDF::new_from_impl(MaskUdf::new(d)).call(vec![column]))
}

/// Scalar UDF applying one Shield mask (hash / partial / redact) with the
/// exact same code the post-query path used, so hashes stay identical to
/// core/data_policies/enforcement.py. Its config (which may hold a per-policy
/// salt) is never part of its name, Debug or Display, so EXPLAIN cannot print it.
struct MaskUdf {
    name: String,
    function: String,
    config: HashMap<String, serde_json::Value>,
    fingerprint: String,
    signature: Signature,
}

impl MaskUdf {
    fn new(d: &MaskingDirective) -> Self {
        let function = match d.function.as_str() {
            "hash" | "partial" | "redact" => d.function.clone(),
            _ => "redact".to_string(), // unknown functions redact (as before)
        };
        let sorted: BTreeMap<&String, &serde_json::Value> = d.config.iter().collect();
        Self {
            name: format!("catalyst_mask_{function}"),
            function,
            config: d.config.clone(),
            fingerprint: serde_json::to_string(&sorted).unwrap_or_default(),
            signature: Signature::any(1, Volatility::Immutable),
        }
    }
}

impl std::fmt::Debug for MaskUdf {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("MaskUdf")
            .field("name", &self.name)
            .finish_non_exhaustive()
    }
}

impl PartialEq for MaskUdf {
    fn eq(&self, other: &Self) -> bool {
        self.name == other.name && self.fingerprint == other.fingerprint
    }
}

impl Eq for MaskUdf {}

impl Hash for MaskUdf {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.name.hash(state);
        self.fingerprint.hash(state);
    }
}

impl ScalarUDFImpl for MaskUdf {
    fn name(&self) -> &str {
        &self.name
    }

    fn signature(&self) -> &Signature {
        &self.signature
    }

    fn return_type(&self, _arg_types: &[DataType]) -> DfResult<DataType> {
        Ok(DataType::Utf8)
    }

    fn invoke_with_args(&self, args: ScalarFunctionArgs) -> DfResult<ColumnarValue> {
        let rows = args.number_rows;
        let arg = args.args.into_iter().next().ok_or_else(|| {
            DataFusionError::Internal(format!("{} takes one argument", self.name))
        })?;
        let array = arg.into_array(rows)?;
        Ok(ColumnarValue::Array(mask_column(
            &array,
            &self.function,
            &self.config,
        )))
    }
}

#[cfg(test)]
#[path = "policy_view_tests.rs"]
mod tests;
