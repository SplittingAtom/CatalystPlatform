//! First use of a table by several queries at once (CAT-410).

use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    routing::get,
    Router,
};
use tokio::sync::Barrier;

const QUERIES: usize = 8;
const REFUSED: &str = "refused-caller";

#[derive(Clone)]
struct Catalog {
    addr: String,
    /// Holds every catalog answer until all queries have asked, so each of them
    /// has already found the table unregistered.
    all_asked: Arc<Barrier>,
    tokens: Arc<Mutex<Vec<String>>>,
}

fn metadata() -> serde_json::Value {
    let mut m = serde_json::to_value(super::tests::minimal_metadata()).unwrap();
    m["current-snapshot-id"] = serde_json::Value::Null;
    m
}

async fn load_table(State(c): State<Catalog>, headers: HeaderMap) -> impl IntoResponse {
    let token = headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .unwrap_or_default()
        .trim_start_matches("Bearer ")
        .to_string();
    c.tokens.lock().unwrap().push(token.clone());
    let _ = tokio::time::timeout(Duration::from_secs(10), c.all_asked.wait()).await;
    if token == REFUSED {
        return StatusCode::FORBIDDEN.into_response();
    }
    axum::Json(serde_json::json!({
        "metadata-location": "s3://bucket/warehouse/ns/t/metadata/v1.metadata.json",
        "metadata": metadata(),
        "config": {
            "s3.endpoint": c.addr,
            "s3.region": "us-east-1",
            "s3.access-key-id": "test",
            "s3.secret-access-key": "test",
        }
    }))
    .into_response()
}

/// One server playing both the REST catalog and S3.
async fn executor() -> (Arc<super::QueryExecutor>, Catalog) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let catalog = Catalog {
        addr: format!("http://{}", listener.local_addr().unwrap()),
        all_asked: Arc::new(Barrier::new(QUERIES)),
        tokens: Arc::default(),
    };
    let app = Router::new()
        .route(
            "/v1/catalyst/namespaces/{ns}/tables/{table}",
            get(load_table),
        )
        .route(
            "/bucket/{*key}",
            get(|| async { serde_json::to_vec(&metadata()).unwrap() }),
        )
        .with_state(catalog.clone());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });

    let mut config = crate::config::Config::default();
    config.catalog.rest_uri = format!("{}/v1/catalyst", catalog.addr);
    config.catalog.prefix = "catalyst".into();
    // Not `from_config_and_env`: a service token in the environment would
    // replace the callers' own.
    let client = Arc::new(crate::catalog::RestCatalogClient::new(&config.catalog).unwrap());
    (
        Arc::new(super::QueryExecutor::new(client, &config).unwrap()),
        catalog,
    )
}

async fn query_all(
    ex: &Arc<super::QueryExecutor>,
    tokens: &[String],
) -> Vec<(String, Result<(), String>)> {
    let running: Vec<_> = tokens
        .iter()
        .cloned()
        .map(|token| {
            let ex = ex.clone();
            tokio::spawn(async move {
                let r = ex
                    .execute_sql_with_token("SELECT x FROM cat.ns.t WHERE x > 0", Some(&token))
                    .await;
                (token, r.map(|_| ()).map_err(|e| format!("{e:#}")))
            })
        })
        .collect();
    let mut results = Vec::new();
    for r in running {
        results.push(r.await.unwrap());
    }
    results
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn concurrent_first_queries_all_find_the_table() {
    let (ex, catalog) = executor().await;
    let tokens: Vec<String> = (0..QUERIES).map(|i| format!("caller-{i}")).collect();

    for (token, result) in query_all(&ex, &tokens).await {
        assert_eq!(result, Ok(()), "{token}");
    }

    let mut asked = catalog.tokens.lock().unwrap().clone();
    asked.sort();
    assert_eq!(
        asked, tokens,
        "each caller loads with its own credential, once"
    );
    assert_eq!(ex.registered_table_ids(), ["cat.ns.t"]);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_refused_caller_does_not_fail_the_others() {
    let (ex, _catalog) = executor().await;
    let mut tokens: Vec<String> = (1..QUERIES).map(|i| format!("caller-{i}")).collect();
    tokens.insert(0, REFUSED.into());

    for (token, result) in query_all(&ex, &tokens).await {
        if token != REFUSED {
            assert_eq!(result, Ok(()), "{token}");
        }
    }
}
