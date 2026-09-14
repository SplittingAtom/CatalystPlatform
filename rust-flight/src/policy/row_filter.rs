//! Row-level filtering: inject WHERE clauses into SQL before execution.

use regex::Regex;
use tracing::error;

use super::models::RowFilterDirective;

/// Replace table references in SQL with filtered subqueries.
///
/// For each directive, occurrences of the three-part table identifier after
/// FROM or JOIN keywords are wrapped:
///
///     catalog.namespace.table  -->  (SELECT * FROM catalog.namespace.table WHERE expr) AS __rf_N
pub fn apply_row_filters(sql: &str, directives: &[RowFilterDirective]) -> String {
    if directives.is_empty() {
        return sql.to_string();
    }

    let mut result = sql.to_string();

    for (i, directive) in directives.iter().enumerate() {
        let alias = format!("__rf_{}", i);
        let subquery = format!(
            "(SELECT * FROM {} WHERE {}) AS {}",
            directive.table, directive.expression, alias
        );

        // Build a regex that matches the table identifier after FROM/JOIN
        // keywords. The regex crate has no look-ahead, so the trailing
        // delimiter is captured and re-emitted (the original `(?=...)` form
        // failed to compile, silently skipping the filter — fail-open).
        let escaped_table = regex::escape(&directive.table);
        let pattern = format!(
            r"(?i)(\bFROM\s+|\bJOIN\s+)({})($|[\s,)])",
            escaped_table
        );

        match Regex::new(&pattern) {
            Ok(re) => {
                let replacement = format!("${{1}}{}${{3}}", subquery);
                result = re.replace_all(&result, replacement.as_str()).to_string();
            }
            Err(e) => {
                // Must never happen (pattern is built from an escaped
                // identifier); surface loudly rather than dropping a
                // security filter on the floor.
                error!(
                    "row-filter regex failed to compile for table {}: {} — filter NOT applied",
                    directive.table, e
                );
            }
        }
    }

    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_empty_directives() {
        let sql = "SELECT * FROM c.n.t";
        assert_eq!(apply_row_filters(sql, &[]), sql);
    }

    #[test]
    fn test_single_table() {
        let directives = vec![RowFilterDirective {
            table: "c.n.t".to_string(),
            expression: "active = true".to_string(),
            matched_policy: "p-1".to_string(),
        }];
        let result = apply_row_filters("SELECT * FROM c.n.t", &directives);
        assert!(result.contains("(SELECT * FROM c.n.t WHERE active = true)"));
        assert!(result.contains("AS __rf_0"));
    }

    #[test]
    fn test_join_query() {
        let directives = vec![RowFilterDirective {
            table: "c.n.orders".to_string(),
            expression: "status = 'shipped'".to_string(),
            matched_policy: "p-1".to_string(),
        }];
        let sql = "SELECT * FROM c.n.users JOIN c.n.orders ON c.n.users.id = c.n.orders.user_id";
        let result = apply_row_filters(sql, &directives);
        assert!(result.contains("(SELECT * FROM c.n.orders WHERE status = 'shipped')"));
        assert!(result.contains("FROM c.n.users "));
    }
}
