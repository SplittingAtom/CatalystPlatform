//! SQL parsing utilities using sqlparser-rs.
//!
//! Extracts table references from SQL queries using proper AST parsing
//! instead of ad-hoc keyword scanning.

use sqlparser::ast::{
    Expr, Ident, ObjectName, Query, SelectItem, SetExpr, Statement, TableFactor, TableWithJoins,
};
use sqlparser::dialect::GenericDialect;
use sqlparser::parser::Parser;
use tracing::warn;

/// Extract table references from a SQL query using AST parsing.
///
/// Returns a sorted, deduplicated list of table identifiers found in
/// FROM, JOIN, and subquery clauses. The name of a CTE is not a table; the
/// tables its query reads are in the list (CAT-320). Falls back to keyword scanning
/// if parsing fails (e.g., for non-standard SQL extensions).
pub fn extract_table_references(sql: &str) -> Vec<String> {
    let dialect = GenericDialect {};
    match Parser::parse_sql(&dialect, sql) {
        Ok(statements) => {
            let mut out = References::default();
            for statement in &statements {
                visit_statement(statement, &mut out);
            }
            let mut tables = out.tables;
            tables.sort();
            tables.dedup();
            tables
        }
        Err(e) => {
            warn!("sqlparser failed, falling back to keyword scan: {}", e);
            extract_table_references_fallback(sql)
        }
    }
}

/// What a walk over the AST collects, and the CTE names in scope where it is.
#[derive(Default)]
struct References {
    tables: Vec<String>,
    ctes: Vec<String>,
}

impl References {
    /// Whether `name` is a CTE in scope. Only a bare name can be one: a
    /// qualified name is always a table.
    fn is_cte(&self, name: &ObjectName) -> bool {
        match name.0.as_slice() {
            [part] => part
                .as_ident()
                .is_some_and(|ident| self.ctes.contains(&normalized(ident))),
            _ => false,
        }
    }
}

/// An identifier as DataFusion compares it: lower case unless it is quoted.
fn normalized(ident: &Ident) -> String {
    match ident.quote_style {
        Some(_) => ident.value.clone(),
        None => ident.value.to_lowercase(),
    }
}

/// Visit a SQL statement and collect table references.
fn visit_statement(statement: &Statement, out: &mut References) {
    match statement {
        Statement::Query(query) => visit_query(query, out),
        Statement::Explain { statement, .. } => visit_statement(statement, out),
        Statement::Insert(insert) => {
            // Table being inserted into
            let name = insert.table.to_string();
            if !name.is_empty() {
                out.tables.push(name);
            }
            if let Some(ref source) = insert.source {
                visit_query(source, out);
            }
        }
        _ => {}
    }
}

/// Visit a query (SELECT) and collect table references.
///
/// The names of its CTEs are in scope for the query itself and, as in
/// DataFusion, for the CTEs that come later. A name used outside its scope is
/// a table reference like any other.
fn visit_query(query: &Query, out: &mut References) {
    let outer = out.ctes.len();
    if let Some(ref with) = query.with {
        for cte in &with.cte_tables {
            let name = normalized(&cte.alias.name);
            if with.recursive {
                out.ctes.push(name);
                visit_query(&cte.query, out);
            } else {
                visit_query(&cte.query, out);
                out.ctes.push(name);
            }
        }
    }
    visit_set_expr(&query.body, out);
    out.ctes.truncate(outer);
}

/// Visit a set expression (SELECT body, UNION, etc.).
fn visit_set_expr(set_expr: &SetExpr, out: &mut References) {
    match set_expr {
        SetExpr::Select(select) => {
            // Visit FROM clause
            for table_with_joins in &select.from {
                visit_table_with_joins(table_with_joins, out);
            }
            // Visit WHERE for subqueries
            if let Some(ref selection) = select.selection {
                visit_expr(selection, out);
            }
            // Visit SELECT items for subqueries
            for item in &select.projection {
                if let SelectItem::UnnamedExpr(expr) | SelectItem::ExprWithAlias { expr, .. } = item
                {
                    visit_expr(expr, out);
                }
            }
        }
        SetExpr::Query(query) => visit_query(query, out),
        SetExpr::SetOperation { left, right, .. } => {
            visit_set_expr(left, out);
            visit_set_expr(right, out);
        }
        _ => {}
    }
}

/// Visit a table with its joins.
fn visit_table_with_joins(twj: &TableWithJoins, out: &mut References) {
    visit_table_factor(&twj.relation, out);
    for join in &twj.joins {
        visit_table_factor(&join.relation, out);
    }
}

/// Visit a table factor (table name, subquery, etc.).
fn visit_table_factor(factor: &TableFactor, out: &mut References) {
    match factor {
        TableFactor::Table { name, .. } => {
            if out.is_cte(name) {
                return;
            }
            let table_name = name.to_string();
            if !table_name.is_empty() {
                out.tables.push(table_name);
            }
        }
        TableFactor::Derived { subquery, .. } => {
            visit_query(subquery, out);
        }
        TableFactor::NestedJoin {
            table_with_joins, ..
        } => {
            visit_table_with_joins(table_with_joins, out);
        }
        _ => {}
    }
}

/// Visit an expression to find subqueries.
fn visit_expr(expr: &Expr, out: &mut References) {
    match expr {
        Expr::Subquery(query) => visit_query(query, out),
        Expr::InSubquery { subquery, expr, .. } => {
            visit_expr(expr, out);
            visit_query(subquery, out);
        }
        Expr::Exists { subquery, .. } => visit_query(subquery, out),
        Expr::BinaryOp { left, right, .. } => {
            visit_expr(left, out);
            visit_expr(right, out);
        }
        Expr::UnaryOp { expr, .. } => visit_expr(expr, out),
        Expr::Nested(inner) => visit_expr(inner, out),
        Expr::Between {
            expr, low, high, ..
        } => {
            visit_expr(expr, out);
            visit_expr(low, out);
            visit_expr(high, out);
        }
        Expr::InList { expr, list, .. } => {
            visit_expr(expr, out);
            for item in list {
                visit_expr(item, out);
            }
        }
        Expr::Case {
            operand,
            conditions,
            else_result,
            ..
        } => {
            if let Some(op) = operand {
                visit_expr(op, out);
            }
            for when in conditions {
                visit_expr(&when.condition, out);
                visit_expr(&when.result, out);
            }
            if let Some(el) = else_result {
                visit_expr(el, out);
            }
        }
        Expr::Function(func) => {
            if let sqlparser::ast::FunctionArguments::List(arg_list) = &func.args {
                for arg in &arg_list.args {
                    if let sqlparser::ast::FunctionArg::Unnamed(
                        sqlparser::ast::FunctionArgExpr::Expr(e),
                    ) = arg
                    {
                        visit_expr(e, out);
                    }
                }
            }
        }
        _ => {}
    }
}

/// Fallback: keyword-based table extraction for unparseable SQL.
fn extract_table_references_fallback(sql: &str) -> Vec<String> {
    let mut tables = Vec::new();
    let sql_upper = sql.to_uppercase();

    let keywords = ["FROM ", "JOIN "];

    for keyword in keywords {
        let mut search_from = 0;
        while let Some(pos) = sql_upper[search_from..].find(keyword) {
            let abs_pos = search_from + pos + keyword.len();
            let remaining = &sql[abs_pos..];
            let remaining_trimmed = remaining.trim_start();

            if remaining_trimmed.starts_with('(') {
                search_from = abs_pos;
                continue;
            }

            let end_pos = remaining_trimmed
                .find(|c: char| c.is_whitespace() || c == ',' || c == ')' || c == ';' || c == '(')
                .unwrap_or(remaining_trimmed.len());

            if end_pos > 0 {
                let table_name = &remaining_trimmed[..end_pos];
                if ![
                    "WHERE", "ON", "AND", "OR", "GROUP", "ORDER", "LIMIT", "HAVING",
                ]
                .contains(&table_name.to_uppercase().as_str())
                {
                    tables.push(table_name.to_string());
                }
            }

            search_from = abs_pos;
        }
    }

    tables.sort();
    tables.dedup();
    tables
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_simple_select() {
        let tables = extract_table_references("SELECT * FROM baseball.mlb.batting");
        assert_eq!(tables, vec!["baseball.mlb.batting"]);
    }

    #[test]
    fn test_select_with_alias() {
        let tables = extract_table_references(
            "SELECT a.* FROM baseball.mlb.batting AS a WHERE a.year > 2000",
        );
        assert_eq!(tables, vec!["baseball.mlb.batting"]);
    }

    #[test]
    fn test_join() {
        let tables = extract_table_references(
            "SELECT a.*, b.name FROM baseball.mlb.batting a JOIN baseball.mlb.players b ON a.id = b.id",
        );
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));
        assert!(tables.contains(&"baseball.mlb.players".to_string()));
        assert_eq!(tables.len(), 2);
    }

    #[test]
    fn test_multiple_join_types() {
        let tables = extract_table_references(
            "SELECT * FROM t1 INNER JOIN t2 ON t1.id = t2.id LEFT JOIN t3 ON t2.id = t3.id RIGHT JOIN t4 ON t3.id = t4.id",
        );
        assert_eq!(tables, vec!["t1", "t2", "t3", "t4"]);
    }

    #[test]
    fn test_subquery() {
        let tables = extract_table_references(
            "SELECT * FROM baseball.mlb.batting WHERE id IN (SELECT id FROM baseball.mlb.players)",
        );
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));
        assert!(tables.contains(&"baseball.mlb.players".to_string()));
    }

    #[test]
    fn test_union() {
        let tables = extract_table_references(
            "SELECT name FROM baseball.mlb.batting UNION ALL SELECT name FROM baseball.mlb.pitching",
        );
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));
        assert!(tables.contains(&"baseball.mlb.pitching".to_string()));
    }

    #[test]
    fn test_derived_table() {
        let tables =
            extract_table_references("SELECT * FROM (SELECT * FROM baseball.mlb.batting) AS sub");
        assert_eq!(tables, vec!["baseball.mlb.batting"]);
    }

    #[test]
    fn test_cte() {
        let tables = extract_table_references(
            "WITH cte AS (SELECT * FROM baseball.mlb.batting) SELECT * FROM cte JOIN baseball.mlb.players ON cte.id = players.id",
        );
        assert_eq!(tables, vec!["baseball.mlb.batting", "baseball.mlb.players"]);
    }

    #[test]
    fn a_cte_name_is_a_table_outside_its_scope() {
        for (sql, expected) in [
            // One CTE reads an earlier one; case and quotes as in DataFusion.
            (
                "WITH a AS (SELECT * FROM c.n.t), b AS (SELECT * FROM A) SELECT * FROM b, a x",
                vec!["c.n.t"],
            ),
            (
                "WITH a AS (SELECT * FROM c.n.t) SELECT * FROM \"A\"",
                vec!["\"A\"", "c.n.t"],
            ),
            // A later CTE, the CTE itself, and one of an inner query.
            (
                "WITH a AS (SELECT * FROM b), b AS (SELECT 1) SELECT * FROM a",
                vec!["b"],
            ),
            ("WITH a AS (SELECT * FROM a) SELECT * FROM a", vec!["a"]),
            (
                "SELECT * FROM (WITH a AS (SELECT * FROM c.n.t) SELECT * FROM a) s JOIN a ON true",
                vec!["a", "c.n.t"],
            ),
            (
                "WITH RECURSIVE a AS (SELECT 1 UNION ALL SELECT * FROM a) SELECT * FROM a",
                vec![],
            ),
            // In scope inside subqueries; a qualified name is never a CTE.
            (
                "WITH a AS (SELECT * FROM c.n.t) SELECT * FROM c.n.u WHERE x IN (SELECT x FROM a)",
                vec!["c.n.t", "c.n.u"],
            ),
            ("WITH t AS (SELECT 1) SELECT * FROM c.n.t", vec!["c.n.t"]),
        ] {
            assert_eq!(extract_table_references(sql), expected, "{sql}");
        }
    }

    #[test]
    fn test_explain_query() {
        let tables = extract_table_references(
            "EXPLAIN SELECT * FROM baseball.mlb.batting WHERE year > 2000",
        );
        assert_eq!(tables, vec!["baseball.mlb.batting"]);
    }

    #[test]
    fn test_no_tables() {
        let tables = extract_table_references("SELECT 1 + 1");
        assert!(tables.is_empty());
    }

    #[test]
    fn test_deduplication() {
        let tables = extract_table_references("SELECT * FROM t1 JOIN t1 ON t1.a = t1.b");
        assert_eq!(tables, vec!["t1"]);
    }

    #[test]
    fn test_where_not_included() {
        let tables = extract_table_references("SELECT * FROM mydb.myns.mytable WHERE x > 10");
        assert_eq!(tables, vec!["mydb.myns.mytable"]);
        assert!(!tables.contains(&"WHERE".to_string()));
    }

    #[test]
    fn test_full_join() {
        let tables = extract_table_references("SELECT * FROM a FULL OUTER JOIN b ON a.id = b.id");
        assert!(tables.contains(&"a".to_string()));
        assert!(tables.contains(&"b".to_string()));
    }

    #[test]
    fn test_cross_join() {
        let tables = extract_table_references("SELECT * FROM a CROSS JOIN b");
        assert!(tables.contains(&"a".to_string()));
        assert!(tables.contains(&"b".to_string()));
    }
}
