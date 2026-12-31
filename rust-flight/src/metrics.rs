//! Prometheus metrics on a separate, cluster-internal port (CAT-259).
//!
//! The public ingress forwards every path on the flight host to the HTTP port,
//! so metrics live on their own listener (`FLIGHT_METRICS_PORT`, default 9817)
//! that only Prometheus reaches via the pod IP.

use std::sync::Arc;

use axum::{routing::get, Router};
use tracing::{error, info};

use crate::admission::QueryGate;
use crate::lake_gate::LakeReadGate;
use crate::query_limits::QueryRateLimiter;
use crate::storage::read_cache;

const METRICS_PORT_ENV: &str = "FLIGHT_METRICS_PORT";
const DEFAULT_METRICS_PORT: u16 = 9817;

async fn render(
    gate: Arc<QueryGate>,
    limiter: Arc<QueryRateLimiter>,
    lake_gate: Arc<dyn LakeReadGate>,
) -> String {
    let mut out = gate.render_prometheus();
    out.push_str(&limiter.render_prometheus());
    out.push_str(&lake_gate.render_prometheus());
    out.push_str(&crate::ingest::metrics::render_prometheus());
    out.push_str(&crate::policy::masking::render_default_salt_metric(
        crate::policy::masking::default_salt_in_use(),
    ));
    let rc = read_cache::global_stats().await;
    out.push_str(&format!(
        "# HELP flight_read_cache_hits_total Iceberg read cache hits.\n\
         # TYPE flight_read_cache_hits_total counter\nflight_read_cache_hits_total {}\n\
         # HELP flight_read_cache_misses_total Iceberg read cache misses.\n\
         # TYPE flight_read_cache_misses_total counter\nflight_read_cache_misses_total {}\n\
         # HELP flight_read_cache_bytes Bytes held by the Iceberg read cache.\n\
         # TYPE flight_read_cache_bytes gauge\nflight_read_cache_bytes {}\n\
         # HELP flight_read_cache_budget_bytes Configured read cache budget.\n\
         # TYPE flight_read_cache_budget_bytes gauge\nflight_read_cache_budget_bytes {}\n",
        rc.hits, rc.misses, rc.weighted_bytes, rc.budget_bytes
    ));
    out
}

/// Serve `GET /metrics` until the process exits.
pub async fn serve(
    gate: Arc<QueryGate>,
    limiter: Arc<QueryRateLimiter>,
    lake_gate: Arc<dyn LakeReadGate>,
) {
    let port = std::env::var(METRICS_PORT_ENV)
        .ok()
        .and_then(|v| v.parse::<u16>().ok())
        .unwrap_or(DEFAULT_METRICS_PORT);
    let app = Router::new().route(
        "/metrics",
        get(move || render(gate.clone(), limiter.clone(), lake_gate.clone())),
    );
    let addr = format!("0.0.0.0:{port}");
    match tokio::net::TcpListener::bind(&addr).await {
        Ok(listener) => {
            info!("Metrics on {addr}/metrics");
            if let Err(e) = axum::serve(listener, app).await {
                error!("Metrics server exited: {e}");
            }
        }
        Err(e) => error!("Cannot bind metrics listener {addr}: {e}"),
    }
}
