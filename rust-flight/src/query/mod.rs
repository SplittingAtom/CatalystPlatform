//! Query execution module using DataFusion.
//!
//! This module handles SQL query execution using Apache DataFusion,
//! with tables loaded via the Iceberg REST Catalog.

pub mod executor;
pub mod policy_view;
pub mod refreshing_table;
pub mod sql_parser;

pub use executor::QueryExecutor;
pub use sql_parser::extract_table_references;
