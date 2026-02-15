//! Post-query column masking for Shield data policies.
//!
//! Applies masking transformations to Arrow RecordBatches based on masking
//! directives returned from Shield policy evaluation. Masking is applied after
//! query execution but before returning results to the client.

use std::collections::HashMap;
use std::sync::Arc;

use arrow::array::{Array, ArrayRef, StringBuilder, new_null_array};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::record_batch::RecordBatch;
use arrow::util::display::ArrayFormatter;
use arrow::util::display::FormatOptions;
use sha2::{Digest, Sha256};
use tracing::debug;

use super::models::MaskingDirective;

/// Apply masking directives to a list of RecordBatches.
///
/// For each batch, columns matching a masking directive are replaced with
/// masked versions. Non-matching columns are left unchanged.
///
/// Matching is done in two passes:
/// 1. Table-qualified match: `table.column` (prevents cross-table leaks on JOINs)
/// 2. Column-only fallback: `column` (for single-table queries where result
///    columns aren't table-qualified)
pub fn apply_masking_to_batches(
    batches: Vec<RecordBatch>,
    directives: &[MaskingDirective],
) -> Vec<RecordBatch> {
    if directives.is_empty() {
        return batches;
    }

    // Build two lookup maps (case-insensitive):
    //   1. "table.column" -> directive  (precise, for JOINs)
    //   2. "column" -> directive        (fallback, for single-table queries)
    let mut qualified_map: HashMap<String, &MaskingDirective> = HashMap::new();
    let mut column_only_map: HashMap<String, &MaskingDirective> = HashMap::new();

    for d in directives {
        let col_lower = d.column.to_lowercase();
        let table_lower = d.table.to_lowercase();
        qualified_map.insert(format!("{}.{}", table_lower, col_lower), d);
        // Only use column-only fallback if there's no ambiguity (first wins).
        column_only_map.entry(col_lower).or_insert(d);
    }

    batches
        .into_iter()
        .map(|batch| apply_masking_to_batch(batch, &qualified_map, &column_only_map))
        .collect()
}

/// Look up a masking directive for a column, checking table-qualified key first.
fn find_directive<'a>(
    col_lower: &str,
    qualified_map: &'a HashMap<String, &'a MaskingDirective>,
    column_only_map: &'a HashMap<String, &'a MaskingDirective>,
) -> Option<&'a MaskingDirective> {
    // Try table-qualified matches (e.g. "baseball.mlb.batting.salary").
    // Result columns may be unqualified, so fall back to column-only match.
    for (key, directive) in qualified_map {
        if key.ends_with(&format!(".{}", col_lower)) {
            return Some(directive);
        }
    }
    column_only_map.get(col_lower).copied()
}

fn apply_masking_to_batch(
    batch: RecordBatch,
    qualified_map: &HashMap<String, &MaskingDirective>,
    column_only_map: &HashMap<String, &MaskingDirective>,
) -> RecordBatch {
    let schema = batch.schema();
    let mut new_columns: Vec<ArrayRef> = Vec::with_capacity(batch.num_columns());

    for (i, field) in schema.fields().iter().enumerate() {
        let col_lower = field.name().to_lowercase();
        let column = batch.column(i);

        if let Some(directive) = find_directive(&col_lower, qualified_map, column_only_map) {
            debug!(
                "Masking column '{}' with function '{}' (policy on table '{}')",
                field.name(),
                directive.function,
                directive.table
            );
            let masked = mask_column(column, &directive.function, &directive.config);
            new_columns.push(masked);
        } else {
            new_columns.push(column.clone());
        }
    }

    // Rebuild schema: masked columns become Utf8 (except nullify which keeps original type).
    let new_fields: Vec<Arc<Field>> = schema
        .fields()
        .iter()
        .map(|field| {
            let col_lower = field.name().to_lowercase();
            if let Some(directive) = find_directive(&col_lower, qualified_map, column_only_map) {
                if directive.function == "nullify" {
                    field.clone()
                } else {
                    Arc::new(Field::new(field.name(), DataType::Utf8, true))
                }
            } else {
                field.clone()
            }
        })
        .collect();

    let new_schema = Arc::new(Schema::new(new_fields));
    match RecordBatch::try_new(new_schema, new_columns) {
        Ok(masked_batch) => masked_batch,
        Err(e) => {
            tracing::error!("Failed to create masked RecordBatch: {}", e);
            batch
        }
    }
}

fn mask_column(
    column: &ArrayRef,
    function: &str,
    config: &HashMap<String, serde_json::Value>,
) -> ArrayRef {
    match function {
        "redact" => mask_redact(column),
        "hash" => mask_hash(column, config),
        "nullify" => mask_nullify(column),
        "partial" => mask_partial(column, config),
        _ => mask_redact(column),
    }
}

/// Convert an Arrow array value at index to its string representation.
fn array_value_to_string(column: &dyn Array, index: usize) -> String {
    let options = FormatOptions::default();
    match ArrayFormatter::try_new(column, &options) {
        Ok(formatter) => format!("{}", formatter.value(index)),
        Err(_) => String::from("???"),
    }
}

fn mask_redact(column: &ArrayRef) -> ArrayRef {
    let len = column.len();
    let mut builder = StringBuilder::with_capacity(len, len * 3);
    for i in 0..len {
        if column.is_null(i) {
            builder.append_null();
        } else {
            builder.append_value("***");
        }
    }
    Arc::new(builder.finish())
}

fn mask_hash(
    column: &ArrayRef,
    config: &HashMap<String, serde_json::Value>,
) -> ArrayRef {
    let hash_length = config
        .get("hash_length")
        .and_then(|v| v.as_u64())
        .unwrap_or(16) as usize;

    // Salt: per-policy config > env var > default.
    let salt = config
        .get("hash_salt")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
        .unwrap_or_else(|| {
            std::env::var("MASKING_HASH_SALT")
                .unwrap_or_else(|_| "catalyst-default-salt".to_string())
        });

    let len = column.len();
    let mut builder = StringBuilder::with_capacity(len, len * hash_length);

    for i in 0..len {
        if column.is_null(i) {
            builder.append_null();
        } else {
            let val = array_value_to_string(column.as_ref(), i);
            let mut hasher = Sha256::new();
            hasher.update(salt.as_bytes());
            hasher.update(val.as_bytes());
            let hash = format!("{:x}", hasher.finalize());
            let truncated = &hash[..hash_length.min(hash.len())];
            builder.append_value(truncated);
        }
    }
    Arc::new(builder.finish())
}

fn mask_nullify(column: &ArrayRef) -> ArrayRef {
    // Create a properly typed null array (preserves original data type).
    new_null_array(column.data_type(), column.len())
}

fn mask_partial(
    column: &ArrayRef,
    config: &HashMap<String, serde_json::Value>,
) -> ArrayRef {
    let show_last = config
        .get("show_last")
        .and_then(|v| v.as_u64())
        .unwrap_or(4) as usize;
    let mask_char = config
        .get("mask_char")
        .and_then(|v| v.as_str())
        .unwrap_or("*");

    let len = column.len();
    let mut builder = StringBuilder::with_capacity(len, len * 16);

    for i in 0..len {
        if column.is_null(i) {
            builder.append_null();
        } else {
            let val = array_value_to_string(column.as_ref(), i);
            let chars: Vec<char> = val.chars().collect();
            if chars.len() <= show_last {
                builder.append_value(&val);
            } else {
                let masked_len = chars.len() - show_last;
                let masked = mask_char.repeat(masked_len);
                let visible: String = chars[chars.len() - show_last..].iter().collect();
                builder.append_value(&format!("{}{}", masked, visible));
            }
        }
    }
    Arc::new(builder.finish())
}
