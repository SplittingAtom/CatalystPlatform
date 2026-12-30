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

mod admission;
mod metrics;
mod catalog;
mod config;
mod flight;
mod groups;
mod http;
mod ingest;
mod lake_gate;
mod policy;
mod query;
mod query_limits;
mod query_limits_shared;
mod storage;

use catalog::RestCatalogClient;
use config::Config;
use flight::authenticator::Authenticator;
use flight::server::FlightServer;
use query::executor::QueryExecutor;

#[tokio::main]
async fn main() -> Result<()> {
    // Initialize logging
    init_logging();

    info!("Starting Catalyst Flight Server");

    if policy::masking::default_salt_in_use() {
        error!(
            "MASKING_HASH_SALT is unset or the public default: hash masks can be \
             reversed offline for low-entropy values. Set Secret catalyst-masking-salt."
        );
    }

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
        RestCatalogClient::from_config_and_env(&config.catalog)?,
    );
    let mut executor = QueryExecutor::new(catalog_client.clone(), &config)?;
    executor.set_shield_client(shield_client);
    executor.set_group_resolver(group_resolver);
    let query_executor = Arc::new(RwLock::new(executor));

    // One authenticator (and one introspection cache) shared by both servers.
    // FLIGHT_AUTH_MODE=introspection (default) or local_jwt (deprecated fallback).
    let authenticator = Authenticator::from_config(&config.auth)?;
    if let Some(a) = &authenticator {
        info!("Authentication mode: {:?}", a.mode());
    }

    // CAT-259: one admission gate (slots + queue + deadline) for both servers.
    let gate = Arc::new(admission::QueryGate::new(admission::GateConfig::from_env()));
    {
        let c = gate.config();
        info!(
            "Admission control: {} concurrent, queue {}, queue wait {:?}, deadline {:?}",
            c.max_concurrent, c.queue_max, c.queue_timeout, c.query_timeout
        );
    }
    // CAT-256: per-principal query rate limit (same defaults as /query/sql).
    let limiter = Arc::new(query_limits::QueryRateLimiter::from_env());
    // CAT-253: lake-read permission gate (FLIGHT_LAKE_READ_GBAC=off|audit|enforce).
    let lake_gate: Arc<dyn lake_gate::LakeReadGate> = {
        let g = lake_gate::PermissionLakeGate::from_env()?;
        info!("Lake-read GBAC mode: {:?}", g.mode());
        if let Some(conflict) =
            lake_gate::startup_conflict(g.mode(), authenticator.as_ref().map(|a| a.mode()))
        {
            tracing::error!("{conflict}");
        }
        Arc::new(g)
    };
    tokio::spawn(metrics::serve(gate.clone(), limiter.clone(), lake_gate.clone()));

    // CAT-165: uploads (DoPut), off unless FLIGHT_PUT_ENABLED=true.
    let put = ingest::PutService::new(ingest::PutConfig::from_env()?);
    info!("Flight uploads (DoPut) enabled: {}", put.config.enabled);

    // Create the Flight (gRPC) server with shared resources
    let flight_server = FlightServer::with_shared(
        config.clone(),
        catalog_client,
        query_executor.clone(),
        gate.clone(),
        limiter.clone(),
        lake_gate.clone(),
        authenticator.clone(),
        put,
    );
    let flight_addr = config.flight_addr();

    // Create the HTTP server with the same shared executor
    let http_router = http::create_router(
        query_executor,
        authenticator,
        gate,
        limiter,
        lake_gate,
    );
    let http_addr = config.http_addr();

    info!("Starting Flight server on {}", flight_addr);
    info!("Starting HTTP server on {}", http_addr);

    // Run both servers concurrently. SIGTERM (or ctrl-c) stops both from
    // accepting new work and lets in-flight queries finish (CAT-258); if either
    // server exits on its own, the other is shut down too so the pod restarts.
    let http_listener = tokio::net::TcpListener::bind(&http_addr).await?;
    let (stop_tx, stop_rx) = tokio::sync::watch::channel(false);
    let stop_tx = Arc::new(stop_tx);

    let signal_tx = stop_tx.clone();
    tokio::spawn(async move {
        shutdown_signal().await;
        info!("Shutdown signal received: draining in-flight requests");
        let _ = signal_tx.send(true);
    });

    let flight_tx = stop_tx.clone();
    let flight_rx = stop_rx.clone();
    let flight = async move {
        let result = flight_server
            .serve_with_shutdown(&flight_addr, wait_for_stop(flight_rx))
            .await;
        let _ = flight_tx.send(true);
        result
    };
    let http_tx = stop_tx.clone();
    let http_rx = stop_rx.clone();
    let http = async move {
        let result = axum::serve(http_listener, http_router)
            .with_graceful_shutdown(wait_for_stop(http_rx))
            .await;
        let _ = http_tx.send(true);
        result
    };

    let (flight_result, http_result) = tokio::join!(flight, http);
    if let Err(e) = &flight_result {
        error!("Flight server exited: {:?}", e);
    }
    if let Err(e) = &http_result {
        error!("HTTP server exited: {:?}", e);
    }
    flight_result?;
    http_result?;
    info!("Servers stopped cleanly");

    Ok(())
}

/// Resolves once the stop flag flips to true (or its sender is gone).
async fn wait_for_stop(mut rx: tokio::sync::watch::Receiver<bool>) {
    while !*rx.borrow() {
        if rx.changed().await.is_err() {
            return;
        }
    }
}

/// SIGTERM (Kubernetes pod termination) or ctrl-c.
async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut sig) => {
                sig.recv().await;
            }
            Err(e) => {
                error!("Cannot install SIGTERM handler: {e}");
                std::future::pending::<()>().await;
            }
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();
    tokio::select! {
        _ = ctrl_c => {},
        _ = terminate => {},
    }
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
