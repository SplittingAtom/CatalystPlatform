//! Catalyst Flight Server - High-performance Arrow Flight server with DataFusion.
//!
//! This server provides a high-performance data plane for the Catalyst Data Platform,
//! using Arrow Flight for streaming data transfer and DataFusion for query execution.
//!
//! Architecture:
//! - Connects to Python API via Iceberg REST Catalog protocol
//! - Loads table metadata including S3 credentials
//! - Executes SQL queries using DataFusion
//! - Streams results as Arrow RecordBatches via Flight
//!
//! Usage:
//! ```bash
//! ICEBERG_REST_URI=http://localhost:8000/v1/catalyst \
//! SUPABASE_JWT_SECRET=your-secret \
//! catalyst-flight
//! ```

use anyhow::Result;
use tracing::{info, Level};
use tracing_subscriber::{fmt, prelude::*, EnvFilter};

mod catalog;
mod config;
mod flight;
mod query;
mod storage;

use config::Config;
use flight::server::FlightServer;

#[tokio::main]
async fn main() -> Result<()> {
    // Initialize logging
    init_logging();

    info!("Starting Catalyst Flight Server");

    // Load configuration
    let config = Config::from_env()?;
    info!(
        "Configuration loaded: host={}, port={}, catalog={}",
        config.flight.host, config.flight.port, config.catalog.rest_uri
    );

    // Create and start the Flight server
    let server = FlightServer::new(config.clone())?;
    let addr = config.flight_addr();

    info!("Starting Flight server on {}", addr);
    server.serve(&addr).await?;

    Ok(())
}

/// Initialize tracing/logging subsystem.
fn init_logging() {
    let filter = EnvFilter::try_from_default_env()
        .unwrap_or_else(|_| EnvFilter::new("info,catalyst_flight_rust=debug"));

    tracing_subscriber::registry()
        .with(filter)
        .with(fmt::layer().with_target(true).with_thread_ids(true))
        .init();
}
