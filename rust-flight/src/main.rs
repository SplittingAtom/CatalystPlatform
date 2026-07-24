//! Catalyst Flight Server - High-performance Arrow Flight server with DataFusion.
//!
//! This server provides a high-performance data plane for the Catalyst AI Datalake,
//! using Arrow Flight for streaming data transfer and DataFusion for query execution.
//! It exposes two interfaces:
//! - gRPC Arrow Flight on port 8816 (for ADBC/Flight clients)
//! - HTTP REST API on port 8817 (for browser-based SQL queries)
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
use std::sync::Arc;
use tokio::sync::RwLock;
use tracing::{error, info};
use tracing_subscriber::{fmt, prelude::*, EnvFilter};

mod catalog;
mod config;
mod flight;
mod groups;
mod http;
mod policy;
mod query;
mod storage;

use catalog::RestCatalogClient;
use config::Config;
use flight::auth::JwtValidator;
use flight::server::FlightServer;
use query::executor::QueryExecutor;

#[tokio::main]
async fn main() -> Result<()> {
    // Initialize logging
    init_logging();

    info!("Starting Catalyst Flight Server");

    // Load configuration
    let config = Config::from_env()?;
    info!(
        "Configuration loaded: flight={}:{}, http={}:{}, catalog={}",
        config.flight.host, config.flight.port,
        config.http.host, config.http.port,
        config.catalog.rest_uri
    );

    // Create Shield (data policies) client
    let shield_client = Arc::new(
        policy::ShieldClient::new(&config.shield.url, config.shield.enabled, config.shield.fail_open),
    );
    if config.shield.enabled {
        info!("Shield data policies enabled: {}", config.shield.url);
    } else {
        info!("Shield data policies disabled");
    }

    // Create group resolver for Shield policy evaluation
    let group_resolver = Arc::new(
        groups::GroupResolver::new(&config.groups)?,
    );
    info!(
        "Group resolver configured: api={}, cache_ttl={}s",
        config.groups.python_api_url, config.groups.cache_ttl_seconds
    );

    // Create shared catalog client and query executor (used by both servers)
    let catalog_client = Arc::new(
        RestCatalogClient::new(&config.catalog)?,
    );
    let mut executor = QueryExecutor::new(catalog_client.clone(), &config)?;
    executor.set_shield_client(shield_client);
    executor.set_group_resolver(group_resolver);
    let query_executor = Arc::new(RwLock::new(executor));

    // Create JWT validators if auth is enabled (one per server, since JwtValidator is not Clone)
    let (flight_jwt, http_jwt) = if config.auth.enabled {
        let secret = config
            .auth
            .jwt_secret
            .as_ref()
            .ok_or_else(|| anyhow::anyhow!("JWT secret required when auth is enabled"))?;
        (
            Some(JwtValidator::new(secret, &config.auth.jwt_audience)?),
            Some(JwtValidator::new(secret, &config.auth.jwt_audience)?),
        )
    } else {
        (None, None)
    };

    // Create the Flight (gRPC) server with shared resources
    let flight_server = FlightServer::with_shared(
        config.clone(),
        catalog_client,
        query_executor.clone(),
        flight_jwt,
    );
    let flight_addr = config.flight_addr();

    // Create the HTTP server with the same shared executor
    let http_router = http::create_router(
        query_executor,
        http_jwt,
    );
    let http_addr = config.http_addr();

    info!("Starting Flight server on {}", flight_addr);
    info!("Starting HTTP server on {}", http_addr);

    // Run both servers concurrently
    let http_listener = tokio::net::TcpListener::bind(&http_addr).await?;

    tokio::select! {
        result = flight_server.serve(&flight_addr) => {
            error!("Flight server exited: {:?}", result);
            result?;
        }
        result = axum::serve(http_listener, http_router) => {
            error!("HTTP server exited: {:?}", result);
            result?;
        }
    }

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
