//! Iceberg REST Catalog client module.
//!
//! This module provides a client for the Iceberg REST Catalog API,
//! fetching table metadata including S3 credentials from the Python API.

pub mod rest;

pub use rest::RestCatalogClient;
