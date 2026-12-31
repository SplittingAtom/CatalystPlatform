//! `DoPut`: receive an upload, write it, commit it once, announce it.

use std::sync::Arc;
use std::time::Instant;

use arrow_flight::decode::{DecodedPayload, FlightDataDecoder};
use arrow_flight::error::FlightError;
use arrow_flight::{FlightData, PutResult};
use futures::stream::BoxStream;
use futures::StreamExt;
use iceberg::table::Table;
use tokio::sync::{OwnedSemaphorePermit, RwLock};
use tonic::{Code, Request, Response, Status, Streaming};
use tracing::{info, warn};
use uuid::Uuid;

use crate::catalog::RestCatalogClient;
use crate::flight::authenticator::AuthOutcome;
use crate::flight::visibility;
use crate::ingest::commit::{CallerCatalog, CommitError};
use crate::ingest::descriptor::PutDescriptor;
use crate::ingest::events::{publish_completed, CompletedUpload};
use crate::ingest::schema::{Conformer, SchemaDrift};
use crate::ingest::upload_end::UploadEnd;
use crate::ingest::writer::{UploadWriter, WriteError};
use crate::ingest::{metrics, PutConfig, PutService};
use crate::lake_gate::LakeReadGate;
use crate::query::executor::QueryExecutor;

pub type PutStream = BoxStream<'static, Result<PutResult, Status>>;

/// What `do_put` borrows from the server.
pub struct PutContext<'a> {
    pub service: &'a PutService,
    pub catalog_client: &'a Arc<RestCatalogClient>,
    pub executor: &'a RwLock<QueryExecutor>,
    pub lake_gate: &'a dyn LakeReadGate,
    pub api_url: &'a str,
}

/// Check the target, then hand the stream to a task of its own.
///
/// The task outlives the request: a client that disappears during the commit
/// must not leave the server unaware of what it committed.
pub async fn start(
    ctx: PutContext<'_>,
    caller: AuthOutcome,
    request: Request<Streaming<FlightData>>,
) -> Result<Response<PutStream>, Status> {
    let AuthOutcome { token, principal } = caller;
    // Without the marker a dropped upload cannot be recognised: refuse.
    let end = request
        .extensions()
        .get::<UploadEnd>()
        .cloned()
        .ok_or_else(|| Status::internal("Uploads are not available on this server"))?;
    let permit =
        ctx.service.slots.clone().try_acquire_owned().map_err(|_| {
            Status::resource_exhausted("Too many uploads are running; retry shortly")
        })?;

    let config = ctx.service.config.clone();
    let mut stream = request.into_inner();
    let first = tokio::time::timeout(config.idle_timeout, stream.message())
        .await
        .map_err(|_| idle_status())??
        .ok_or_else(|| Status::invalid_argument("DoPut received no data"))?;
    let target =
        PutDescriptor::parse(first.flight_descriptor.as_ref()).map_err(Status::invalid_argument)?;
    let table_id = target.table_id();

    visibility::ensure_visible(
        ctx.executor,
        ctx.lake_gate,
        principal.as_ref(),
        token.as_deref(),
        std::slice::from_ref(&table_id),
    )
    .await?;
    let row_policy = ctx
        .executor
        .read()
        .await
        .has_row_policy(token.as_deref(), principal.as_ref(), &table_id)
        .await
        .map_err(
            |e| match e.downcast_ref::<crate::query::policy_view::PolicyError>() {
                Some(p) => Status::failed_precondition(p.0.clone()),
                None => visibility::policy_status(&e),
            },
        )?;
    if row_policy {
        return Err(Status::failed_precondition(format!(
            "{table_id} has a row policy for you; uploads to it are not supported"
        )));
    }

    let catalog = CallerCatalog::new(ctx.catalog_client.clone(), target.clone(), token.clone());
    let table = catalog.load().await.map_err(|e| {
        warn!("Upload to {table_id}: cannot load the table: {e:#}");
        if e.to_string().contains(": 404 ") {
            Status::not_found(format!("Table not found: {table_id}"))
        } else {
            Status::unavailable(format!("Cannot load {table_id}"))
        }
    })?;

    let upload = Upload {
        put_id: Uuid::new_v4(),
        started: Instant::now(),
        config,
        target,
        table,
        catalog,
        token,
        api_url: ctx.api_url.to_string(),
        _permit: permit,
    };
    let task = tokio::spawn(upload.run(first, stream, end));
    let reply = async move {
        task.await.unwrap_or_else(|e| {
            warn!("Upload task failed: {e}");
            Err(Status::internal("Upload failed"))
        })
    };
    Ok(Response::new(futures::stream::once(reply).boxed()))
}

struct Upload {
    put_id: Uuid,
    started: Instant,
    config: PutConfig,
    target: PutDescriptor,
    table: Table,
    catalog: CallerCatalog,
    token: Option<String>,
    api_url: String,
    /// Holds the upload slot until the upload is over.
    _permit: OwnedSemaphorePermit,
}

impl Upload {
    async fn run(
        self,
        first: FlightData,
        rest: Streaming<FlightData>,
        end: UploadEnd,
    ) -> Result<PutResult, Status> {
        let table_id = self.target.table_id();
        let mut writer = UploadWriter::new(&self.table, self.put_id, &self.config)
            .map_err(|e| storage_status(&table_id, &e))?;

        if let Err(status) = self.receive(first, rest, &end, &mut writer).await {
            metrics::failed();
            info!(
                "Upload {} to {table_id} refused: {}",
                self.put_id,
                status.message()
            );
            writer.abort().await;
            return Err(status);
        }

        let written = writer.finish().await.map_err(|e| {
            metrics::failed();
            write_status(&table_id, e)
        })?;
        let (rows, bytes, files) = (written.rows, written.bytes, written.data_files.len());
        if rows == 0 {
            return Ok(put_result(0, 0, None));
        }

        match self
            .catalog
            .append(&self.table, written.data_files.clone(), self.put_id)
            .await
        {
            Ok(snapshot_id) => {
                metrics::committed(rows, bytes);
                let done = CompletedUpload {
                    rows,
                    files,
                    snapshot_id,
                    duration: self.started.elapsed(),
                };
                info!("Upload {} to {table_id} committed: {done:?}", self.put_id);
                // The commit route already dropped the API's cached table.
                tokio::spawn(async move {
                    publish_completed(&self.api_url, self.token.as_deref(), &self.target, &done)
                        .await
                });
                Ok(put_result(rows, files, Some(snapshot_id)))
            }
            Err(CommitError::Unknown(why)) => {
                metrics::unknown();
                warn!(
                    "Upload {} to {table_id}: commit outcome unknown ({why}); keeping {files} files",
                    self.put_id
                );
                Err(Status::unknown(format!(
                    "The catalog did not confirm the commit; it may have been applied. Before \
                     retrying, look for a snapshot of {table_id} with {}={}",
                    crate::ingest::commit::PUT_ID_PROPERTY,
                    self.put_id
                )))
            }
            Err(e) => {
                metrics::failed();
                warn!("Upload {} to {table_id} not committed: {e:?}", self.put_id);
                written.remove().await;
                Err(commit_status(e))
            }
        }
    }

    /// Read the whole stream into `writer`. `Ok` means the client finished.
    async fn receive(
        &self,
        first: FlightData,
        rest: Streaming<FlightData>,
        end: &UploadEnd,
        writer: &mut UploadWriter,
    ) -> Result<(), Status> {
        let table_id = self.target.table_id();
        let arrow_schema = Arc::new(
            iceberg::arrow::schema_to_arrow_schema(self.table.metadata().current_schema())
                .map_err(|e| storage_status(&table_id, &e))?,
        );
        let messages = futures::stream::once(async { Ok(first) })
            .chain(rest)
            .map(|message| {
                let message = message.map_err(|s| FlightError::Tonic(Box::new(s)))?;
                refuse_compressed(&message)?;
                Ok(message)
            });
        let mut decoder = FlightDataDecoder::new(messages);
        let mut conformer: Option<Conformer> = None;
        loop {
            let next = tokio::time::timeout(self.config.idle_timeout, decoder.next())
                .await
                .map_err(|_| idle_status())?;
            let Some(message) = next else { break };
            match message.map_err(decode_status)?.payload {
                DecodedPayload::None => {}
                DecodedPayload::Schema(incoming) => {
                    if conformer.is_some() {
                        return Err(Status::invalid_argument(
                            "DoPut takes one schema per upload",
                        ));
                    }
                    conformer = Some(
                        Conformer::new(&table_id, arrow_schema.clone(), &incoming)
                            .map_err(drift_status)?,
                    );
                }
                DecodedPayload::RecordBatch(batch) => {
                    let batch = conformer
                        .as_ref()
                        .ok_or_else(|| Status::invalid_argument("DoPut needs a schema first"))?
                        .conform(&batch)
                        .map_err(Status::invalid_argument)?;
                    writer
                        .write(batch)
                        .await
                        .map_err(|e| write_status(&table_id, e))?;
                }
            }
        }
        if !end.is_complete() {
            return Err(Status::cancelled(
                "The upload ended early; nothing was committed",
            ));
        }
        if conformer.is_none() {
            return Err(Status::invalid_argument("DoPut received no schema"));
        }
        Ok(())
    }
}

/// Compressed bodies are refused: a small one can expand past every limit here
/// before the limits see it.
fn refuse_compressed(message: &FlightData) -> Result<(), FlightError> {
    let Ok(ipc) = arrow_ipc::root_as_message(&message.data_header) else {
        return Ok(()); // the decoder reports malformed headers
    };
    let batch = ipc
        .header_as_record_batch()
        .or_else(|| ipc.header_as_dictionary_batch().and_then(|d| d.data()));
    if batch.is_some_and(|b| b.compression().is_some()) {
        return Err(FlightError::Tonic(Box::new(Status::invalid_argument(
            "Compressed record batches are not supported; send them uncompressed",
        ))));
    }
    Ok(())
}

fn put_result(rows: usize, files: usize, snapshot_id: Option<i64>) -> PutResult {
    let body = serde_json::json!({"rows": rows, "files": files, "snapshot_id": snapshot_id});
    PutResult {
        app_metadata: body.to_string().into_bytes().into(),
    }
}

fn idle_status() -> Status {
    Status::deadline_exceeded("The upload stalled; nothing was committed")
}

/// The column diff as JSON, in the status details and again at the end of the
/// message: pyarrow drops the details of a FAILED_PRECONDITION.
fn drift_status(drift: SchemaDrift) -> Status {
    let details = serde_json::to_string(&drift).unwrap_or_default();
    let columns = serde_json::json!({
        "new_columns": drift.new_columns,
        "missing_columns": drift.missing_columns,
        "retyped_columns": drift.retyped_columns,
    });
    let message = format!("{} schema_diff={columns}", drift.message);
    Status::with_details(Code::FailedPrecondition, message, details.into())
}

fn decode_status(e: FlightError) -> Status {
    match e {
        FlightError::Tonic(status) => *status,
        other => Status::invalid_argument(format!("Cannot read the upload: {other}")),
    }
}

fn write_status(table_id: &str, e: WriteError) -> Status {
    match e {
        WriteError::Limit(message) => Status::resource_exhausted(message),
        WriteError::Storage(e) => storage_status(table_id, &e),
    }
}

/// Storage errors can name buckets and endpoints: log them, answer generically.
fn storage_status(table_id: &str, e: &iceberg::Error) -> Status {
    warn!("Upload to {table_id}: cannot write data files: {e}");
    Status::internal("Cannot write the upload to storage; nothing was committed")
}

fn commit_status(e: CommitError) -> Status {
    match e {
        CommitError::Denied(m) => Status::permission_denied(m),
        CommitError::Conflict(m) => Status::aborted(format!(
            "Other writers got there first; retry the upload: {m}"
        )),
        CommitError::Rejected(m) => {
            Status::failed_precondition(format!("The catalog refused the commit: {m}"))
        }
        CommitError::Unknown(m) => Status::unknown(m),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_schema_diff_is_in_the_details_and_the_message() {
        let status = drift_status(SchemaDrift {
            message: "does not fit".into(),
            new_columns: vec!["extra".into()],
            missing_columns: vec![],
            retyped_columns: vec![],
        });
        assert_eq!(status.code(), Code::FailedPrecondition);
        let details: serde_json::Value = serde_json::from_slice(status.details()).unwrap();
        let (_, inline) = status.message().split_once("schema_diff=").unwrap();
        let inline: serde_json::Value = serde_json::from_str(inline).unwrap();
        assert_eq!(details["new_columns"], serde_json::json!(["extra"]));
        assert_eq!(details["new_columns"], inline["new_columns"]);
    }

    #[test]
    fn storage_errors_do_not_reach_the_client() {
        let e = iceberg::Error::new(iceberg::ErrorKind::Unexpected, "http://10.0.0.1 key AKIA");
        let status = storage_status("a.b.t", &e);
        assert!(!status.message().contains("10.0.0.1") && !status.message().contains("AKIA"));
    }
}
