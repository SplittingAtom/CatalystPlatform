//! SQL parsing utilities using sqlparser-rs.
//!
//! Extracts table references from SQL queries using proper AST parsing
//! instead of ad-hoc keyword scanning.

use sqlparser::ast::{
    Expr, Query, SelectItem, SetExpr, Statement, TableFactor, TableWithJoins,
};
use sqlparser::dialect::GenericDialect;
use sqlparser::parser::Parser;
use tracing::warn;

/// Extract table references from a SQL query using AST parsing.
///
/// Returns a sorted, deduplicated list of table identifiers found in
/// FROM, JOIN, and subquery clauses. Falls back to keyword scanning
/// if parsing fails (e.g., for non-standard SQL extensions).
pub fn extract_table_references(sql: &str) -> Vec<String> {
    let dialect = GenericDialect {};
    match Parser::parse_sql(&dialect, sql) {
        Ok(statements) => {
            let mut tables = Vec::new();
            for statement in &statements {
                visit_statement(statement, &mut tables);
            }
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

/// Visit a SQL statement and collect table references.
fn visit_statement(statement: &Statement, tables: &mut Vec<String>) {
    match statement {
        Statement::Query(query) => visit_query(query, tables),
        Statement::Explain { statement, .. } => visit_statement(statement, tables),
        Statement::Insert(insert) => {
            // Table being inserted into
            let name = insert.table_name.to_string();
            if !name.is_empty() {
                tables.push(name);
            }
            if let Some(ref source) = insert.source {
                visit_query(source, tables);
            }
        }
        _ => {}
    }
}

/// Visit a query (SELECT) and collect table references.
fn visit_query(query: &Query, tables: &mut Vec<String>) {
    visit_set_expr(&query.body, tables);

    // Visit CTEs
    if let Some(ref with) = query.with {
        for cte in &with.cte_tables {
            visit_query(&cte.query, tables);
        }
    }
}

/// Visit a set expression (SELECT body, UNION, etc.).
fn visit_set_expr(set_expr: &SetExpr, tables: &mut Vec<String>) {
    match set_expr {
        SetExpr::Select(select) => {
            // Visit FROM clause
            for table_with_joins in &select.from {
                visit_table_with_joins(table_with_joins, tables);
            }
            // Visit WHERE for subqueries
            if let Some(ref selection) = select.selection {
                visit_expr(selection, tables);
            }
            // Visit SELECT items for subqueries
            for item in &select.projection {
                if let SelectItem::UnnamedExpr(expr) | SelectItem::ExprWithAlias { expr, .. } = item
                {
                    visit_expr(expr, tables);
                }
            }
        }
        SetExpr::Query(query) => visit_query(query, tables),
        SetExpr::SetOperation { left, right, .. } => {
            visit_set_expr(left, tables);
            visit_set_expr(right, tables);
        }
        _ => {}
    }
}

/// Visit a table with its joins.
fn visit_table_with_joins(twj: &TableWithJoins, tables: &mut Vec<String>) {
    visit_table_factor(&twj.relation, tables);
    for join in &twj.joins {
        visit_table_factor(&join.relation, tables);
    }
}

/// Visit a table factor (table name, subquery, etc.).
fn visit_table_factor(factor: &TableFactor, tables: &mut Vec<String>) {
    match factor {
        TableFactor::Table { name, .. } => {
            let table_name = name.to_string();
            if !table_name.is_empty() {
                tables.push(table_name);
            }
        }
        TableFactor::Derived { subquery, .. } => {
            visit_query(subquery, tables);
        }
        TableFactor::NestedJoin { table_with_joins, .. } => {
            visit_table_with_joins(table_with_joins, tables);
        }
        _ => {}
    }
}

/// Visit an expression to find subqueries.
fn visit_expr(expr: &Expr, tables: &mut Vec<String>) {
    match expr {
        Expr::Subquery(query) => visit_query(query, tables),
        Expr::InSubquery { subquery, expr, .. } => {
            visit_expr(expr, tables);
            visit_query(subquery, tables);
        }
        Expr::Exists { subquery, .. } => visit_query(subquery, tables),
        Expr::BinaryOp { left, right, .. } => {
            visit_expr(left, tables);
            visit_expr(right, tables);
        }
        Expr::UnaryOp { expr, .. } => visit_expr(expr, tables),
        Expr::Nested(inner) => visit_expr(inner, tables),
        Expr::Between { expr, low, high, .. } => {
            visit_expr(expr, tables);
            visit_expr(low, tables);
            visit_expr(high, tables);
        }
        Expr::InList { expr, list, .. } => {
            visit_expr(expr, tables);
            for item in list {
                visit_expr(item, tables);
            }
        }
        Expr::Case { operand, conditions, results, else_result, .. } => {
            if let Some(op) = operand {
                visit_expr(op, tables);
            }
            for cond in conditions {
                visit_expr(cond, tables);
            }
            for result in results {
                visit_expr(result, tables);
            }
            if let Some(el) = else_result {
                visit_expr(el, tables);
            }
        }
        Expr::Function(func) => {
            if let sqlparser::ast::FunctionArguments::List(arg_list) = &func.args {
                for arg in &arg_list.args {
                    if let sqlparser::ast::FunctionArg::Unnamed(
                        sqlparser::ast::FunctionArgExpr::Expr(e),
                    ) = arg
                    {
                        visit_expr(e, tables);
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
                .find(|c: char| {
                    c.is_whitespace() || c == ',' || c == ')' || c == ';' || c == '('
                })
                .unwrap_or(remaining_trimmed.len());

            if end_pos > 0 {
                let table_name = &remaining_trimmed[..end_pos];
                if !["WHERE", "ON", "AND", "OR", "GROUP", "ORDER", "LIMIT", "HAVING"]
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
        let tables =
            extract_table_references("SELECT a.* FROM baseball.mlb.batting AS a WHERE a.year > 2000");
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
        let tables = extract_table_references(
            "SELECT * FROM (SELECT * FROM baseball.mlb.batting) AS sub",
        );
        assert_eq!(tables, vec!["baseball.mlb.batting"]);
    }

    #[test]
    fn test_cte() {
        let tables = extract_table_references(
            "WITH cte AS (SELECT * FROM baseball.mlb.batting) SELECT * FROM cte JOIN baseball.mlb.players ON cte.id = players.id",
        );
        // CTE name 'cte' appears as a table reference from the outer query
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));
        assert!(tables.contains(&"baseball.mlb.players".to_string()));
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
        let tables = extract_table_references(
            "SELECT * FROM t1 JOIN t1 ON t1.a = t1.b",
        );
        assert_eq!(tables, vec!["t1"]);
    }

    #[test]
    fn test_where_not_included() {
        let tables =
            extract_table_references("SELECT * FROM mydb.myns.mytable WHERE x > 10");
        assert_eq!(tables, vec!["mydb.myns.mytable"]);
        assert!(!tables.contains(&"WHERE".to_string()));
    }

    #[test]
    fn test_full_join() {
        let tables = extract_table_references(
            "SELECT * FROM a FULL OUTER JOIN b ON a.id = b.id",
        );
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
