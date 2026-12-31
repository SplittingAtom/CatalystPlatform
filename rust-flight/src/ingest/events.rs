//! Announce a committed upload: `ingestion.completed` on `events:ingestion`.
//!
//! Published through the API with the caller's credential, with the same fields
//! as `core/event_publishers.py: publish_ingestion_event`. Best effort, like
//! every other publisher: a lost event never fails an upload.

use std::time::Duration;

use serde_json::json;

use super::descriptor::PutDescriptor;

#[derive(Debug, Clone)]
pub struct CompletedUpload {
    pub rows: usize,
    pub files: usize,
    pub snapshot_id: i64,
    pub duration: Duration,
}

fn payload(target: &PutDescriptor, done: &CompletedUpload) -> serde_json::Value {
    let (catalog, namespace) = target
        .namespace
        .split_once('.')
        .unwrap_or((&target.namespace, ""));
    json!({
        "stream": "events:ingestion",
        "event_type": "ingestion.completed",
        "source": "flight-rust",
        "subject_type": "table",
        "subject_identifier": target.table_id(),
        "subject_catalog": catalog,
        "subject_namespace": namespace,
        "data": {
            "table_identifier": target.table_id(),
            "source_type": "flight",
            "mode": "append",
            "rows": done.rows,
            "files": done.files,
            "snapshot_id": done.snapshot_id,
            "duration_ms": done.duration.as_millis() as u64,
        },
    })
}

/// Up to three tries; a refusal (4xx) is final.
pub async fn publish_completed(
    api_url: &str,
    token: Option<&str>,
    target: &PutDescriptor,
    done: &CompletedUpload,
) {
    let url = format!("{}/event-hub/publish", api_url.trim_end_matches('/'));
    let body = payload(target, done);
    let client = reqwest::Client::new();
    let mut last = String::new();
    for wait_ms in [0, 250, 1000] {
        tokio::time::sleep(Duration::from_millis(wait_ms)).await;
        let mut request = client
            .post(&url)
            .timeout(Duration::from_secs(5))
            .json(&body);
        if let Some(token) = token {
            request = request.header("Authorization", format!("Bearer {token}"));
        }
        match request.send().await {
            Ok(r) if r.status().is_success() => return,
            Ok(r) => {
                last = format!("HTTP {}", r.status());
                if r.status().is_client_error() {
                    break;
                }
            }
            Err(_) => last = "no answer".to_string(),
        }
    }
    tracing::warn!(
        "ingestion.completed for {} was not published: {last}",
        target.table_id()
    );
}
