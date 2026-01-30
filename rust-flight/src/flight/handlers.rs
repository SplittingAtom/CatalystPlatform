//! Request handlers for the Flight server.
//!
//! This module contains helper functions for handling Flight requests.

use anyhow::Result;
use arrow::record_batch::RecordBatch;
use std::sync::Arc;

use crate::catalog::RestCatalogClient;
use crate::query::executor::QueryExecutor;

/// Handler for query-related requests.
pub struct QueryHandler {
    catalog_client: Arc<RestCatalogClient>,
    executor: Arc<QueryExecutor>,
}

impl QueryHandler {
    /// Create a new query handler.
    pub fn new(
        catalog_client: Arc<RestCatalogClient>,
        executor: Arc<QueryExecutor>,
    ) -> Self {
        Self {
            catalog_client,
            executor,
        }
    }

    /// Parse table references from a SQL query.
    ///
    /// This is a simplified parser that extracts table names from FROM clauses.
    /// A full implementation would use a proper SQL parser like sqlparser-rs.
    pub fn extract_table_references(sql: &str) -> Vec<String> {
        let mut tables = Vec::new();
        let sql_upper = sql.to_uppercase();

        // Simple regex-free extraction
        // Look for patterns like "FROM table" or "JOIN table"
        let keywords = ["FROM", "JOIN", "INNER JOIN", "LEFT JOIN", "RIGHT JOIN", "FULL JOIN"];

        for keyword in keywords {
            let mut remaining = sql_upper.as_str();
            while let Some(pos) = remaining.find(keyword) {
                let after_keyword = &remaining[pos + keyword.len()..];
                let after_keyword = after_keyword.trim_start();

                // Extract the table name (until whitespace or special char)
                let table_end = after_keyword
                    .find(|c: char| c.is_whitespace() || c == ',' || c == ')' || c == ';')
                    .unwrap_or(after_keyword.len());

                if table_end > 0 {
                    let table_name = &after_keyword[..table_end];
                    // Get the original case from the source SQL
                    let original_pos = sql.len() - remaining.len() + pos + keyword.len();
                    let original_table = sql[original_pos..]
                        .trim_start()
                        .split(|c: char| c.is_whitespace() || c == ',' || c == ')' || c == ';')
                        .next()
                        .unwrap_or(table_name);

                    if !original_table.is_empty() && !original_table.starts_with('(') {
                        tables.push(original_table.to_string());
                    }
                }

                remaining = &remaining[pos + 1..];
            }
        }

        // Remove duplicates
        tables.sort();
        tables.dedup();
        tables
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_extract_table_references() {
        let sql = "SELECT * FROM baseball.mlb.batting WHERE year > 2000";
        let tables = QueryHandler::extract_table_references(sql);
        assert!(tables.contains(&"baseball.mlb.batting".to_string()));

        let sql = "SELECT a.*, b.name FROM catalog.ns.table1 a JOIN catalog.ns.table2 b ON a.id = b.id";
        let tables = QueryHandler::extract_table_references(sql);
        assert!(tables.contains(&"catalog.ns.table1".to_string()));
        assert!(tables.contains(&"catalog.ns.table2".to_string()));
    }

    #[test]
    fn test_extract_multiple_joins() {
        let sql = "SELECT * FROM t1 INNER JOIN t2 ON t1.id = t2.id LEFT JOIN t3 ON t2.id = t3.id";
        let tables = QueryHandler::extract_table_references(sql);
        assert!(tables.contains(&"t1".to_string()));
        assert!(tables.contains(&"t2".to_string()));
        assert!(tables.contains(&"t3".to_string()));
    }
}
