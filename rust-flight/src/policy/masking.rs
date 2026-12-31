//! Column mask functions for Shield data policies.
//!
//! [`mask_column`] is the single implementation of each mask (hash / partial /
//! redact / nullify); hashes match core/data_policies/enforcement.py for the
//! same salt. Enforcement happens inside the query plan
//! (`query::policy_view`, CAT-283), never by matching RESULT column names: an
//! alias (`SELECT email AS x`) defeated that. The old name-matching batch
//! helper survives only as a test harness for the mask functions.

use std::collections::HashMap;
use std::sync::Arc;

use arrow::array::{new_null_array, Array, ArrayRef, StringBuilder};
#[cfg(test)]
use arrow::datatypes::{DataType, Field, Schema};
#[cfg(test)]
use arrow::record_batch::RecordBatch;
use arrow::util::display::ArrayFormatter;
use arrow::util::display::FormatOptions;
use sha2::{Digest, Sha256};

use super::models::MaskingDirective;

#[cfg(test)]
/// TEST HARNESS ONLY: apply masks to batches by result column name.
/// Never an enforcement mechanism (aliases defeat it, CAT-283).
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

#[cfg(test)]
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

#[cfg(test)]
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
                    // Preserve original data type but mark as nullable (all values are null).
                    Arc::new(Field::new(field.name(), field.data_type().clone(), true))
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
            // SECURITY: Never return unmasked data on masking failure.
            // Build an all-redacted batch instead.
            tracing::error!(
                "Failed to create masked RecordBatch: {} — returning fully redacted batch",
                e
            );
            let redacted_cols: Vec<ArrayRef> = schema
                .fields()
                .iter()
                .map(|_| {
                    mask_redact(
                        &(Arc::new(arrow::array::StringArray::from(vec![""; batch.num_rows()]))
                            as ArrayRef),
                    )
                })
                .collect();
            let redacted_fields: Vec<Arc<Field>> = schema
                .fields()
                .iter()
                .map(|f| Arc::new(Field::new(f.name(), DataType::Utf8, true)))
                .collect();
            let redacted_schema = Arc::new(Schema::new(redacted_fields));
            RecordBatch::try_new(redacted_schema, redacted_cols)
                .unwrap_or_else(|_| RecordBatch::new_empty(batch.schema()))
        }
    }
}

pub(crate) fn mask_column(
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
        Err(e) => {
            tracing::warn!(
                "Failed to format array value at index {} (type {:?}): {}",
                index,
                column.data_type(),
                e
            );
            String::from("<conversion error>")
        }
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

/// The public default salt (must match core/data_policies/enforcement.py).
pub const DEFAULT_SALT: &str = "catalyst-default-salt";

/// True when hash masks would use the public default salt (unset/blank/default),
/// which lets low-entropy values be recovered offline (security review M3).
pub fn is_default_salt(env_value: Option<&str>) -> bool {
    match env_value.map(str::trim) {
        None | Some("") => true,
        Some(v) => v == DEFAULT_SALT,
    }
}

/// Whether the process environment leaves the default salt in place.
pub fn default_salt_in_use() -> bool {
    is_default_salt(std::env::var("MASKING_HASH_SALT").ok().as_deref())
}

/// Development-only opt-in to hash masks under the public default salt.
pub const ALLOW_DEFAULT_SALT_ENV: &str = "MASKING_ALLOW_DEFAULT_SALT";

/// Admin-facing refusal text (mirrors core/masking_salt_check.py).
pub const DEFAULT_SALT_REFUSAL: &str = "Hash masking is disabled: MASKING_HASH_SALT is unset or the public default, \
so masked values could be recovered offline. Ask an administrator to set Secret catalyst-masking-salt.";

/// Fail closed (L9): refuse a result whose masking includes a hash mask that
/// would use the public default salt (no per-policy salt, env salt unset or
/// default) unless the operator opted in. Pure so it is testable without
/// touching the process environment.
pub fn check_hash_salt_with(
    directives: &[MaskingDirective],
    env_salt: Option<&str>,
    allow_default: bool,
) -> Result<(), &'static str> {
    if allow_default || !is_default_salt(env_salt) {
        return Ok(());
    }
    let uses_default = directives.iter().any(|d| {
        d.function == "hash"
            && d.config
                .get("hash_salt")
                .and_then(|v| v.as_str())
                .map(str::trim)
                .map_or(true, |s| s.is_empty() || s == DEFAULT_SALT)
    });
    if uses_default {
        Err(DEFAULT_SALT_REFUSAL)
    } else {
        Ok(())
    }
}

/// [`check_hash_salt_with`] against the process environment.
pub fn check_hash_salt(directives: &[MaskingDirective]) -> Result<(), &'static str> {
    let allow = std::env::var(ALLOW_DEFAULT_SALT_ENV)
        .map(|v| matches!(v.trim().to_lowercase().as_str(), "1" | "true" | "yes"))
        .unwrap_or(false);
    check_hash_salt_with(
        directives,
        std::env::var("MASKING_HASH_SALT").ok().as_deref(),
        allow,
    )
}

pub fn render_default_salt_metric(in_use: bool) -> String {
    format!(
        "# HELP catalyst_masking_default_salt_in_use 1 when hash masks use the public default salt.\n\
         # TYPE catalyst_masking_default_salt_in_use gauge\ncatalyst_masking_default_salt_in_use {}\n",
        u8::from(in_use)
    )
}

fn mask_hash(column: &ArrayRef, config: &HashMap<String, serde_json::Value>) -> ArrayRef {
    // Clamp hash_length to 1..64 (SHA-256 produces 64 hex chars).
    let hash_length = config
        .get("hash_length")
        .and_then(|v| v.as_u64())
        .unwrap_or(16)
        .clamp(1, 64) as usize;

    // Salt: per-policy config > env var > default.
    let salt = config
        .get("hash_salt")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
        .unwrap_or_else(|| {
            std::env::var("MASKING_HASH_SALT")
                .ok()
                .filter(|s| !s.trim().is_empty())
                .unwrap_or_else(|| DEFAULT_SALT.to_string())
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

fn mask_partial(column: &ArrayRef, config: &HashMap<String, serde_json::Value>) -> ArrayRef {
    // Clamp show_last to 0..100 to prevent abuse.
    let show_last = config
        .get("show_last")
        .and_then(|v| v.as_u64())
        .unwrap_or(4)
        .clamp(0, 100) as usize;
    // Use only the first character of mask_char (default: '*').
    let mask_char_str = config
        .get("mask_char")
        .and_then(|v| v.as_str())
        .unwrap_or("*");
    let mask_char = mask_char_str.chars().next().unwrap_or('*');

    let len = column.len();
    let mut builder = StringBuilder::with_capacity(len, len * 16);

    for i in 0..len {
        if column.is_null(i) {
            builder.append_null();
        } else {
            let val = array_value_to_string(column.as_ref(), i);
            let char_count = val.chars().count();
            if char_count <= show_last {
                builder.append_value(&val);
            } else {
                let masked_len = char_count - show_last;
                let masked: String = std::iter::repeat(mask_char).take(masked_len).collect();
                let visible: String = val.chars().skip(masked_len).collect();
                builder.append_value(&format!("{}{}", masked, visible));
            }
        }
    }
    Arc::new(builder.finish())
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow::array::{Float64Array, Int64Array, StringArray};
    use arrow::datatypes::{DataType, Field, Schema};
    use arrow::record_batch::RecordBatch;
    use std::collections::HashMap;
    use std::sync::Arc;

    // -----------------------------------------------------------------------
    // Helpers
    // -----------------------------------------------------------------------

    fn directive(table: &str, column: &str, function: &str) -> MaskingDirective {
        MaskingDirective {
            table: table.to_string(),
            column: column.to_string(),
            function: function.to_string(),
            config: HashMap::new(),
            matched_policy: "p-1".to_string(),
        }
    }

    fn directive_with_config(
        table: &str,
        column: &str,
        function: &str,
        config: HashMap<String, serde_json::Value>,
    ) -> MaskingDirective {
        MaskingDirective {
            table: table.to_string(),
            column: column.to_string(),
            function: function.to_string(),
            config,
            matched_policy: "p-1".to_string(),
        }
    }

    fn make_batch(names: Vec<&str>, emails: Vec<&str>, ages: Vec<i64>) -> RecordBatch {
        let schema = Arc::new(Schema::new(vec![
            Field::new("name", DataType::Utf8, false),
            Field::new("email", DataType::Utf8, false),
            Field::new("age", DataType::Int64, false),
        ]));
        RecordBatch::try_new(
            schema,
            vec![
                Arc::new(StringArray::from(names)),
                Arc::new(StringArray::from(emails)),
                Arc::new(Int64Array::from(ages)),
            ],
        )
        .unwrap()
    }

    fn string_values(batch: &RecordBatch, col: &str) -> Vec<Option<String>> {
        let idx = batch.schema().index_of(col).unwrap();
        let col = batch.column(idx);
        (0..col.len())
            .map(|i| {
                if col.is_null(i) {
                    None
                } else {
                    Some(array_value_to_string(col.as_ref(), i))
                }
            })
            .collect()
    }

    // -----------------------------------------------------------------------
    // apply_masking_to_batches — empty / no-op
    // -----------------------------------------------------------------------

    #[test]
    fn empty_directives_returns_batches_unchanged() {
        let batch = make_batch(vec!["Alice"], vec!["a@x.com"], vec![30]);
        let result = apply_masking_to_batches(vec![batch.clone()], &[]);
        assert_eq!(result.len(), 1);
        assert_eq!(result[0].num_rows(), 1);
        let names = string_values(&result[0], "name");
        assert_eq!(names, vec![Some("Alice".to_string())]);
    }

    #[test]
    fn empty_batches_returns_empty() {
        let directives = vec![directive("c.n.t", "email", "redact")];
        let result = apply_masking_to_batches(vec![], &directives);
        assert!(result.is_empty());
    }

    // -----------------------------------------------------------------------
    // mask_redact
    // -----------------------------------------------------------------------

    #[test]
    fn redact_replaces_values_with_stars() {
        let batch = make_batch(
            vec!["Alice", "Bob"],
            vec!["a@x.com", "b@x.com"],
            vec![30, 25],
        );
        let directives = vec![directive("c.n.t", "email", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(
            emails,
            vec![Some("***".to_string()), Some("***".to_string())]
        );
    }

    #[test]
    fn redact_preserves_nulls() {
        let schema = Arc::new(Schema::new(vec![Field::new("email", DataType::Utf8, true)]));
        let batch = RecordBatch::try_new(
            schema,
            vec![Arc::new(StringArray::from(vec![
                Some("a@x.com"),
                None,
                Some("c@x.com"),
            ]))],
        )
        .unwrap();
        let directives = vec![directive("c.n.t", "email", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(
            emails,
            vec![Some("***".to_string()), None, Some("***".to_string())]
        );
    }

    #[test]
    fn redact_does_not_affect_unmatched_columns() {
        let batch = make_batch(vec!["Alice"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "email", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let names = string_values(&result[0], "name");
        assert_eq!(names, vec![Some("Alice".to_string())]);
    }

    // -----------------------------------------------------------------------
    // mask_hash
    // -----------------------------------------------------------------------

    #[test]
    fn default_salt_detection() {
        assert!(is_default_salt(None));
        assert!(is_default_salt(Some("")));
        assert!(is_default_salt(Some("  ")));
        assert!(is_default_salt(Some(DEFAULT_SALT)));
        assert!(!is_default_salt(Some("a-real-secret-salt")));
    }

    fn hash_directive(config: &[(&str, &str)]) -> MaskingDirective {
        let mut d = directive("c.n.t", "email", "hash");
        for (k, v) in config {
            d.config.insert(
                (*k).to_string(),
                serde_json::Value::String((*v).to_string()),
            );
        }
        d
    }

    #[test]
    fn hash_with_default_salt_is_refused() {
        let ds = [hash_directive(&[])];
        assert_eq!(
            check_hash_salt_with(&ds, None, false),
            Err(DEFAULT_SALT_REFUSAL)
        );
        assert_eq!(
            check_hash_salt_with(&ds, Some(""), false),
            Err(DEFAULT_SALT_REFUSAL)
        );
        assert_eq!(
            check_hash_salt_with(&ds, Some(DEFAULT_SALT), false),
            Err(DEFAULT_SALT_REFUSAL)
        );
        let explicit_default = [hash_directive(&[("hash_salt", DEFAULT_SALT)])];
        assert!(check_hash_salt_with(&explicit_default, None, false).is_err());
    }

    #[test]
    fn hash_with_real_salt_or_opt_in_is_allowed() {
        let ds = [hash_directive(&[])];
        assert!(check_hash_salt_with(&ds, Some("a-real-secret-salt"), false).is_ok());
        assert!(check_hash_salt_with(&ds, None, true).is_ok());
        let per_policy = [hash_directive(&[("hash_salt", "per-policy")])];
        assert!(check_hash_salt_with(&per_policy, None, false).is_ok());
    }

    #[test]
    fn non_hash_masks_never_need_a_salt() {
        let ds = [
            directive("c.n.t", "email", "redact"),
            directive("c.n.t", "x", "partial"),
        ];
        assert!(check_hash_salt_with(&ds, None, false).is_ok());
        assert!(check_hash_salt_with(&[], None, false).is_ok());
    }

    #[test]
    fn default_salt_metric_text() {
        let on = render_default_salt_metric(true);
        assert!(on.contains("catalyst_masking_default_salt_in_use 1"));
        assert!(on.contains("# TYPE catalyst_masking_default_salt_in_use gauge"));
        assert!(
            render_default_salt_metric(false).contains("catalyst_masking_default_salt_in_use 0")
        );
    }

    #[test]
    fn hash_produces_hex_string_of_default_length() {
        let batch = make_batch(vec!["Alice"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "email", "hash")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(emails[0].as_ref().unwrap().len(), 16);
    }

    #[test]
    fn hash_is_deterministic() {
        let batch1 = make_batch(vec!["A"], vec!["same@x.com"], vec![1]);
        let batch2 = make_batch(vec!["B"], vec!["same@x.com"], vec![2]);
        let directives = vec![directive("c.n.t", "email", "hash")];

        let r1 = apply_masking_to_batches(vec![batch1], &directives);
        let r2 = apply_masking_to_batches(vec![batch2], &directives);

        assert_eq!(
            string_values(&r1[0], "email")[0],
            string_values(&r2[0], "email")[0]
        );
    }

    #[test]
    fn hash_different_inputs_different_output() {
        let batch = make_batch(vec!["A", "B"], vec!["a@x.com", "b@x.com"], vec![1, 2]);
        let directives = vec![directive("c.n.t", "email", "hash")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_ne!(emails[0], emails[1]);
    }

    #[test]
    fn hash_custom_length() {
        let batch = make_batch(vec!["A"], vec!["a@x.com"], vec![1]);
        let mut config = HashMap::new();
        config.insert("hash_length".to_string(), serde_json::json!(8));
        let directives = vec![directive_with_config("c.n.t", "email", "hash", config)];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(emails[0].as_ref().unwrap().len(), 8);
    }

    #[test]
    fn hash_preserves_nulls() {
        let schema = Arc::new(Schema::new(vec![Field::new("email", DataType::Utf8, true)]));
        let batch = RecordBatch::try_new(
            schema,
            vec![Arc::new(StringArray::from(vec![Some("a@x.com"), None]))],
        )
        .unwrap();
        let directives = vec![directive("c.n.t", "email", "hash")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert!(emails[0].is_some());
        assert!(emails[1].is_none());
    }

    // -----------------------------------------------------------------------
    // mask_nullify
    // -----------------------------------------------------------------------

    #[test]
    fn nullify_replaces_all_with_null() {
        let batch = make_batch(
            vec!["Alice", "Bob"],
            vec!["a@x.com", "b@x.com"],
            vec![30, 25],
        );
        let directives = vec![directive("c.n.t", "email", "nullify")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let col_idx = result[0].schema().index_of("email").unwrap();
        let col = result[0].column(col_idx);
        assert_eq!(col.null_count(), 2);
    }

    #[test]
    fn nullify_preserves_original_data_type() {
        let batch = make_batch(vec!["A"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "age", "nullify")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let schema = result[0].schema();
        let field = schema.field_with_name("age").unwrap();
        assert_eq!(field.data_type(), &DataType::Int64);
    }

    // -----------------------------------------------------------------------
    // mask_partial
    // -----------------------------------------------------------------------

    #[test]
    fn partial_masks_with_defaults() {
        let batch = make_batch(vec!["A"], vec!["alice@example.com"], vec![1]);
        let directives = vec![directive("c.n.t", "email", "partial")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        let val = emails[0].as_ref().unwrap();
        // Default show_last=4, so last 4 chars visible
        assert!(val.ends_with(".com"));
        assert!(val.starts_with("*"));
    }

    #[test]
    fn partial_custom_show_last_and_mask_char() {
        let batch = make_batch(vec!["A"], vec!["1234567890"], vec![1]);
        let mut config = HashMap::new();
        config.insert("show_last".to_string(), serde_json::json!(3));
        config.insert("mask_char".to_string(), serde_json::json!("#"));
        let directives = vec![directive_with_config("c.n.t", "email", "partial", config)];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(emails[0].as_ref().unwrap(), "#######890");
    }

    #[test]
    fn partial_short_string_unchanged() {
        let batch = make_batch(vec!["A"], vec!["abc"], vec![1]);
        let directives = vec![directive("c.n.t", "email", "partial")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(emails[0].as_ref().unwrap(), "abc");
    }

    #[test]
    fn partial_preserves_nulls() {
        let schema = Arc::new(Schema::new(vec![Field::new("email", DataType::Utf8, true)]));
        let batch = RecordBatch::try_new(
            schema,
            vec![Arc::new(StringArray::from(vec![Some("hello"), None]))],
        )
        .unwrap();
        let directives = vec![directive("c.n.t", "email", "partial")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert!(emails[0].is_some());
        assert!(emails[1].is_none());
    }

    // -----------------------------------------------------------------------
    // Unknown function falls back to redact
    // -----------------------------------------------------------------------

    #[test]
    fn unknown_function_falls_back_to_redact() {
        let batch = make_batch(vec!["A"], vec!["secret"], vec![1]);
        let directives = vec![directive("c.n.t", "email", "unknown_fn")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(emails[0].as_ref().unwrap(), "***");
    }

    // -----------------------------------------------------------------------
    // Column matching (case-insensitive, table-qualified)
    // -----------------------------------------------------------------------

    #[test]
    fn case_insensitive_column_matching() {
        let batch = make_batch(vec!["Alice"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "EMAIL", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(emails[0].as_ref().unwrap(), "***");
    }

    #[test]
    fn unmatched_directive_column_leaves_data_unchanged() {
        let batch = make_batch(vec!["Alice"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "ssn", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let names = string_values(&result[0], "name");
        let emails = string_values(&result[0], "email");
        assert_eq!(names[0].as_ref().unwrap(), "Alice");
        assert_eq!(emails[0].as_ref().unwrap(), "a@x.com");
    }

    // -----------------------------------------------------------------------
    // Multiple batches
    // -----------------------------------------------------------------------

    #[test]
    fn masks_multiple_batches() {
        let batch1 = make_batch(vec!["Alice"], vec!["a@x.com"], vec![30]);
        let batch2 = make_batch(vec!["Bob"], vec!["b@x.com"], vec![25]);
        let directives = vec![directive("c.n.t", "email", "redact")];

        let result = apply_masking_to_batches(vec![batch1, batch2], &directives);

        assert_eq!(result.len(), 2);
        assert_eq!(
            string_values(&result[0], "email")[0].as_ref().unwrap(),
            "***"
        );
        assert_eq!(
            string_values(&result[1], "email")[0].as_ref().unwrap(),
            "***"
        );
    }

    // -----------------------------------------------------------------------
    // Multiple columns masked
    // -----------------------------------------------------------------------

    #[test]
    fn multiple_columns_masked_simultaneously() {
        let batch = make_batch(vec!["Alice"], vec!["a@x.com"], vec![30]);
        let directives = vec![
            directive("c.n.t", "name", "redact"),
            directive("c.n.t", "email", "hash"),
        ];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let names = string_values(&result[0], "name");
        let emails = string_values(&result[0], "email");
        assert_eq!(names[0].as_ref().unwrap(), "***");
        assert_eq!(emails[0].as_ref().unwrap().len(), 16);
    }

    // -----------------------------------------------------------------------
    // Schema changes: masked columns become Utf8, nullify keeps type
    // -----------------------------------------------------------------------

    #[test]
    fn redact_changes_column_type_to_utf8() {
        let batch = make_batch(vec!["A"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "age", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let schema = result[0].schema();
        let field = schema.field_with_name("age").unwrap();
        assert_eq!(field.data_type(), &DataType::Utf8);
    }

    #[test]
    fn hash_changes_column_type_to_utf8() {
        let batch = make_batch(vec!["A"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "age", "hash")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let schema = result[0].schema();
        let field = schema.field_with_name("age").unwrap();
        assert_eq!(field.data_type(), &DataType::Utf8);
    }

    #[test]
    fn nullify_keeps_original_column_type() {
        let batch = make_batch(vec!["A"], vec!["a@x.com"], vec![30]);
        let directives = vec![directive("c.n.t", "age", "nullify")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let schema = result[0].schema();
        let field = schema.field_with_name("age").unwrap();
        assert_eq!(field.data_type(), &DataType::Int64);
    }

    // -----------------------------------------------------------------------
    // Non-string column types (Int64, Float64)
    // -----------------------------------------------------------------------

    #[test]
    fn masks_integer_column_with_redact() {
        let batch = make_batch(vec!["A"], vec!["a@x.com"], vec![42]);
        let directives = vec![directive("c.n.t", "age", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let ages = string_values(&result[0], "age");
        assert_eq!(ages[0].as_ref().unwrap(), "***");
    }

    #[test]
    fn masks_float_column_with_hash() {
        let schema = Arc::new(Schema::new(vec![Field::new(
            "score",
            DataType::Float64,
            false,
        )]));
        let batch =
            RecordBatch::try_new(schema, vec![Arc::new(Float64Array::from(vec![3.14]))]).unwrap();
        let directives = vec![directive("c.n.t", "score", "hash")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let scores = string_values(&result[0], "score");
        assert_eq!(scores[0].as_ref().unwrap().len(), 16);
    }

    // -----------------------------------------------------------------------
    // Column-only fallback matching
    // -----------------------------------------------------------------------

    #[test]
    fn column_only_fallback_when_no_qualified_match() {
        // Directive for table "other.ns.tbl" but column "email" — should still
        // match via column-only fallback since result columns aren't qualified.
        let batch = make_batch(vec!["A"], vec!["secret"], vec![1]);
        let directives = vec![directive("other.ns.tbl", "email", "redact")];
        let result = apply_masking_to_batches(vec![batch], &directives);

        let emails = string_values(&result[0], "email");
        assert_eq!(emails[0].as_ref().unwrap(), "***");
    }
}
