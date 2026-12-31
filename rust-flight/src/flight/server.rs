//! Arrow Flight server implementation.
//!
//! This module implements the Arrow Flight service that streams query results
//! to clients using Apache Arrow's columnar format.

use crate::admission::{GateConfig, GateError, QueryGate};
use anyhow::{Context, Result};
use arrow_flight::flight_service_server::{FlightService, FlightServiceServer};
use arrow_flight::{
    Action, ActionType, Criteria, Empty, FlightData, FlightDescriptor, FlightEndpoint, FlightInfo,
    HandshakeRequest, HandshakeResponse, PollInfo, PutResult, SchemaResult, Ticket,
};
use futures::stream::BoxStream;
use futures::StreamExt;
use std::pin::Pin;
use std::sync::Arc;
use tokio::sync::RwLock;
use tonic::transport::Server;
use tonic::{Request, Response, Status, Streaming};
use tracing::{debug, error, info};

use crate::catalog::RestCatalogClient;
use crate::config::Config;
use crate::flight::authenticator::{
    unauthenticated_outcome, AuthFailure, AuthOutcome, Authenticator,
};
use crate::flight::introspection::Credential;
use crate::flight::visibility;
use crate::ingest::upload_end::TrackUploadEnd;
use crate::ingest::{PutConfig, PutService};
use crate::lake_gate::{self, LakeReadGate, ReadScope};
use crate::query::executor::QueryExecutor;
use crate::query_limits::{QueryRateLimiter, ADMISSION_HEADER, RATE_LIMITED_DETAIL};

/// Arrow Flight server for the Catalyst AI Datalake.
pub struct FlightServer {
    config: Config,
    catalog_client: Arc<RestCatalogClient>,
    query_executor: Arc<RwLock<QueryExecutor>>,
    gate: Arc<QueryGate>,
    limiter: Arc<QueryRateLimiter>,
    lake_gate: Arc<dyn LakeReadGate>,
    authenticator: Option<Arc<Authenticator>>,
    put: PutService,
}

impl FlightServer {
    /// Create a new Flight server instance.
    pub fn new(config: Config) -> Result<Self> {
        // Create catalog client
        let catalog_client = Arc::new(
            RestCatalogClient::from_config_and_env(&config.catalog)
                .context("Failed to create catalog client")?,
        );

        // Create query executor
        let query_executor = Arc::new(RwLock::new(
            QueryExecutor::new(catalog_client.clone(), &config)
                .context("Failed to create query executor")?,
        ));

        // Create JWT validator if auth is enabled
        let authenticator = Authenticator::from_config(&config.auth)?;

        Ok(Self {
            config,
            catalog_client,
            query_executor,
            gate: Arc::new(QueryGate::new(GateConfig::from_env())),
            limiter: Arc::new(QueryRateLimiter::from_env()),
            lake_gate: lake_gate::default_gate(),
            authenticator,
            put: PutService::new(PutConfig::default()),
        })
    }

    /// Create a Flight server with pre-created shared resources.
    #[allow(clippy::too_many_arguments)]
    pub fn with_shared(
        config: Config,
        catalog_client: Arc<RestCatalogClient>,
        query_executor: Arc<RwLock<QueryExecutor>>,
        gate: Arc<QueryGate>,
        limiter: Arc<QueryRateLimiter>,
        lake_gate: Arc<dyn LakeReadGate>,
        authenticator: Option<Arc<Authenticator>>,
        put: PutService,
    ) -> Self {
        Self {
            config,
            catalog_client,
            query_executor,
            gate,
            limiter,
            lake_gate,
            authenticator,
            put,
        }
    }

    /// Start the Flight server.
    /// Serve until `shutdown` resolves, then stop accepting and drain in-flight
    /// streams (CAT-258: scale-down / rollouts must not abort running queries).
    pub async fn serve_with_shutdown<F>(self, addr: &str, shutdown: F) -> Result<()>
    where
        F: std::future::Future<Output = ()> + Send,
    {
        let addr = addr.parse().context("Invalid server address")?;

        info!("Starting Flight server on {}", addr);

        let service = FlightServiceImpl {
            catalog_client: self.catalog_client,
            query_executor: self.query_executor,
            gate: self.gate,
            limiter: self.limiter,
            lake_gate: self.lake_gate,
            authenticator: self.authenticator,
            put: self.put,
            config: self.config,
        };
        // tonic's default limit for a received message is 4 MB; record batches
        // are larger. TrackUploadEnd lets do_put refuse a dropped upload.
        let max_message_size = service.config.flight.max_message_size;
        let service = TrackUploadEnd(
            FlightServiceServer::new(service).max_decoding_message_size(max_message_size),
        );

        Server::builder()
            .add_service(service)
            .serve_with_shutdown(addr, shutdown)
            .await
            .context("Flight server failed")?;

        Ok(())
    }
}

/// Map an admission/deadline failure to a gRPC status (CAT-259).
fn gate_status(e: GateError) -> Status {
    match e {
        GateError::Busy => Status::resource_exhausted(e.to_string()),
        GateError::Timeout(_) => {
            tracing::warn!("Flight query cancelled at server deadline");
            Status::deadline_exceeded(e.to_string())
        }
    }
}

/// gRPC status for a rate-limited query (RESOURCE_EXHAUSTED + retry-after).
fn rate_limited_status(e: crate::query_limits::RateLimited) -> Status {
    let mut status = Status::resource_exhausted(format!(
        "{} [RATE_LIMITED] retry in {}s",
        RATE_LIMITED_DETAIL, e.retry_after_secs
    ));
    if let Ok(v) = e.retry_after_secs.to_string().parse() {
        status.metadata_mut().insert("retry-after", v);
    }
    status
}

/// Flight service implementation.
struct FlightServiceImpl {
    catalog_client: Arc<RestCatalogClient>,
    query_executor: Arc<RwLock<QueryExecutor>>,
    gate: Arc<QueryGate>,
    limiter: Arc<QueryRateLimiter>,
    lake_gate: Arc<dyn LakeReadGate>,
    authenticator: Option<Arc<Authenticator>>,
    put: PutService,
    config: Config,
}

impl FlightServiceImpl {
    /// The credential a request carries (`authorization` Bearer or `x-api-key` metadata).
    fn request_credential<T>(request: &Request<T>) -> Option<Credential> {
        let metadata = request.metadata();
        let authorization = metadata.get("authorization").and_then(|v| v.to_str().ok());
        let api_key = metadata.get("x-api-key").and_then(|v| v.to_str().ok());
        Credential::from_headers(authorization, api_key)
    }

    /// Authenticate a request (no-op pass-through when auth is disabled). Fails closed.
    async fn authenticate<T>(&self, request: &Request<T>) -> Result<AuthOutcome, Status> {
        let credential = Self::request_credential(request);
        let Some(authenticator) = &self.authenticator else {
            return Ok(unauthenticated_outcome(credential));
        };
        // gRPC (:8816) has no proxy in front, so a client-sent x-forwarded-for
        // is untrusted: attribute rate limits to the real transport peer.
        let ip = request.remote_addr().map(|a| a.ip());
        authenticator
            .authenticate(credential, ip)
            .await
            .map_err(auth_status)
    }

    /// Per-principal query rate limit (CAT-256). Skipped when there is no
    /// introspected principal (auth disabled / deprecated local_jwt mode).
    async fn enforce_rate_limit<T>(
        &self,
        request: &Request<T>,
        principal: Option<&crate::flight::introspection::Principal>,
    ) -> Result<(), Status> {
        let Some(principal) = principal else {
            return Ok(());
        };
        let admitted = request
            .metadata()
            .get(ADMISSION_HEADER)
            .and_then(|v| v.to_str().ok());
        self.limiter
            .check(&principal.sub, admitted)
            .await
            .map_err(rate_limited_status)
    }

    /// Maximum query length in bytes (100KB), consistent with HTTP endpoint.
    const MAX_QUERY_LENGTH: usize = 100_000;

    /// Parse SQL query from a ticket.
    fn parse_sql_ticket(ticket: &Ticket) -> Result<String, Status> {
        let ticket_str = std::str::from_utf8(&ticket.ticket)
            .map_err(|_| Status::invalid_argument("Invalid ticket encoding"))?;

        // Check query length (consistent with HTTP endpoint limit).
        if ticket_str.len() > Self::MAX_QUERY_LENGTH {
            return Err(Status::invalid_argument(format!(
                "Query exceeds maximum length ({} bytes)",
                Self::MAX_QUERY_LENGTH
            )));
        }

        // Support both "sql:SELECT ..." and plain SQL
        let sql = if let Some(sql) = ticket_str.strip_prefix("sql:") {
            sql.to_string()
        } else {
            ticket_str.to_string()
        };

        if sql.trim().is_empty() {
            return Err(Status::invalid_argument("Empty SQL query"));
        }

        debug!("Parsed SQL from ticket: {}", sql);
        Ok(sql)
    }
}

#[tonic::async_trait]
impl FlightService for FlightServiceImpl {
    type HandshakeStream = BoxStream<'static, Result<HandshakeResponse, Status>>;
    type ListFlightsStream = BoxStream<'static, Result<FlightInfo, Status>>;
    type DoGetStream = BoxStream<'static, Result<FlightData, Status>>;
    type DoPutStream = BoxStream<'static, Result<PutResult, Status>>;
    type DoExchangeStream = BoxStream<'static, Result<FlightData, Status>>;
    type DoActionStream = BoxStream<'static, Result<arrow_flight::Result, Status>>;
    type ListActionsStream = BoxStream<'static, Result<ActionType, Status>>;

    /// Handshake for authentication.
    async fn handshake(
        &self,
        request: Request<Streaming<HandshakeRequest>>,
    ) -> Result<Response<Self::HandshakeStream>, Status> {
        debug!("Handshake request received");

        // For JWT auth, the handshake is typically a no-op
        // Authentication happens via the Authorization header on each request
        let stream = futures::stream::once(async {
            Ok(HandshakeResponse {
                protocol_version: 0,
                payload: vec![].into(),
            })
        });

        Ok(Response::new(Box::pin(stream)))
    }

    /// List available flights (tables).
    async fn list_flights(
        &self,
        request: Request<Criteria>,
    ) -> Result<Response<Self::ListFlightsStream>, Status> {
        let AuthOutcome { token, principal } = self.authenticate(&request).await?;

        debug!("Listing flights");
        // The listing itself is a catalog read: gate it before touching the catalog.
        self.lake_gate
            .check(principal.as_ref(), ReadScope::Listing)
            .await
            .map_err(|e| Status::permission_denied(e.to_string()))?;

        let catalog_client = self.catalog_client.clone();
        let executor = self.query_executor.clone();
        let lake_gate = self.lake_gate.clone();

        let stream = async_stream::try_stream! {
            // List all namespaces and their tables (pass token for auth)
            let token_ref = token.as_deref();
            let namespaces = catalog_client
                .list_namespaces_with_token(token_ref)
                .await
                .map_err(|e| Status::internal(format!("Failed to list namespaces: {}", e)))?;

            for ns_parts in namespaces {
                let namespace = ns_parts.join(".");

                let tables = catalog_client
                    .list_tables_with_token(&namespace, token_ref)
                    .await
                    .map_err(|e| Status::internal(format!("Failed to list tables in {}: {}", namespace, e)))?;

                // Only tables this caller could also query (Shield + lake gate).
                let table_ids: Vec<String> =
                    tables.iter().map(|t| format!("{}.{}", namespace, t)).collect();
                let visible = visibility::filter_visible(
                    &executor, lake_gate.as_ref(), principal.as_ref(), token_ref, table_ids,
                )
                .await?;

                for table_id in visible {
                    let flight_info = FlightInfo::new()
                        .with_descriptor(FlightDescriptor::new_path(vec![table_id.clone()]))
                        .with_endpoint(FlightEndpoint::new().with_ticket(Ticket::new(table_id.into_bytes())));

                    yield flight_info;
                }
            }
        };

        Ok(Response::new(Box::pin(stream)))
    }

    /// Get flight info for a specific table or query.
    async fn get_flight_info(
        &self,
        request: Request<FlightDescriptor>,
    ) -> Result<Response<FlightInfo>, Status> {
        let AuthOutcome { token, principal } = self.authenticate(&request).await?;

        let descriptor = request.into_inner();
        debug!("Getting flight info for: {:?}", descriptor);
        visibility::ensure_visible(
            &self.query_executor,
            self.lake_gate.as_ref(),
            principal.as_ref(),
            token.as_deref(),
            &visibility::descriptor_table_ids(&descriptor),
        )
        .await?;

        let flight_info = FlightInfo::new()
            .with_descriptor(descriptor.clone())
            .with_endpoint(FlightEndpoint::new().with_ticket(Ticket::new(descriptor.cmd.clone())));

        Ok(Response::new(flight_info))
    }

    /// Execute a query and stream results.
    ///
    /// This is the primary endpoint for query execution.
    /// The ticket contains the SQL query (optionally prefixed with "sql:").
    async fn do_get(
        &self,
        request: Request<Ticket>,
    ) -> Result<Response<Self::DoGetStream>, Status> {
        let AuthOutcome { token, principal } = self.authenticate(&request).await?;

        let sql = Self::parse_sql_ticket(request.get_ref())?;
        self.lake_gate
            .check(
                principal.as_ref(),
                ReadScope::Tables(&crate::query::sql_parser::extract_table_references(&sql)),
            )
            .await
            .map_err(|e| Status::permission_denied(e.to_string()))?;
        self.enforce_rate_limit(&request, principal.as_ref())
            .await?;

        info!("Executing query: {}", sql);

        let executor = self.query_executor.clone();
        let gate = self.gate.clone();
        let _batch_size = self.config.flight.batch_size;

        // Execute the query and stream results. The admission is held for the
        // stream's whole life and released when it ends or the client drops it.
        let stream = async_stream::try_stream! {
            let _admission = gate.admit().await.map_err(gate_status)?;
            let executor_guard = executor.read().await;

            // Execute the query (pass token for catalog API authentication)
            // Shield masks and row filters are part of the plan (CAT-283).
            let batches = gate
                .with_deadline(executor_guard.execute_sql_as(&sql, token.as_deref(), principal.as_ref()))
                .await
                .map_err(gate_status)?
                .map_err(query_status)?;

            // Encode schema + dictionaries + batches to wire FlightData.
            // (arrow-flight 54+ removed flight_data_from_arrow_batch; the
            // batches_to_flight_data helper emits the schema message first,
            // then dictionaries, then data — same wire order as before.)
            if let Some(first_batch) = batches.first() {
                let schema = first_batch.schema();
                let flight_frames = arrow_flight::utils::batches_to_flight_data(
                    schema.as_ref(),
                    batches,
                )
                .map_err(|e| {
                    error!("Failed to encode Flight data: {}", e);
                    Status::internal(format!("Failed to encode Flight data: {}", e))
                })?;
                for frame in flight_frames {
                    yield frame;
                }
            }
        };

        Ok(Response::new(Box::pin(stream)))
    }

    /// Append uploaded record batches to an Iceberg table (CAT-165).
    async fn do_put(
        &self,
        request: Request<Streaming<FlightData>>,
    ) -> Result<Response<Self::DoPutStream>, Status> {
        if !self.put.config.enabled {
            return Err(Status::unimplemented("DoPut is turned off on this server"));
        }
        let caller = self.authenticate(&request).await?;
        crate::ingest::may_write(self.authenticator.is_some(), caller.principal.as_ref())
            .map_err(Status::permission_denied)?;
        self.enforce_rate_limit(&request, caller.principal.as_ref())
            .await?;
        super::put::start(
            super::put::PutContext {
                service: &self.put,
                catalog_client: &self.catalog_client,
                executor: &self.query_executor,
                lake_gate: self.lake_gate.as_ref(),
                api_url: &self.config.groups.python_api_url,
            },
            caller,
            request,
        )
        .await
    }

    /// Exchange (bidirectional) - not implemented.
    async fn do_exchange(
        &self,
        _request: Request<Streaming<FlightData>>,
    ) -> Result<Response<Self::DoExchangeStream>, Status> {
        Err(Status::unimplemented("DoExchange not supported"))
    }

    /// Execute an action.
    async fn do_action(
        &self,
        request: Request<Action>,
    ) -> Result<Response<Self::DoActionStream>, Status> {
        self.authenticate(&request).await?;

        let action = request.into_inner();
        debug!("Action requested: {}", action.r#type);

        match action.r#type.as_str() {
            "healthcheck" => {
                let result = arrow_flight::Result {
                    body: b"OK".to_vec().into(),
                };
                let stream = futures::stream::once(async { Ok(result) });
                Ok(Response::new(Box::pin(stream)))
            }
            "list_catalogs" => {
                // Return catalog info
                let catalogs = serde_json::json!({
                    "catalogs": ["catalyst"]
                });
                let result = arrow_flight::Result {
                    body: catalogs.to_string().into_bytes().into(),
                };
                let stream = futures::stream::once(async { Ok(result) });
                Ok(Response::new(Box::pin(stream)))
            }
            _ => Err(Status::unimplemented(format!(
                "Unknown action: {}",
                action.r#type
            ))),
        }
    }

    /// List available actions.
    async fn list_actions(
        &self,
        request: Request<Empty>,
    ) -> Result<Response<Self::ListActionsStream>, Status> {
        self.authenticate(&request).await?;

        let actions = vec![
            ActionType {
                r#type: "healthcheck".to_string(),
                description: "Check server health".to_string(),
            },
            ActionType {
                r#type: "list_catalogs".to_string(),
                description: "List available catalogs".to_string(),
            },
        ];

        let stream = futures::stream::iter(actions.into_iter().map(Ok));
        Ok(Response::new(Box::pin(stream)))
    }

    /// Get schema for a flight (table).
    ///
    /// Loads table metadata from the REST Catalog and converts the Iceberg
    /// schema to an Arrow schema, returning it as a `SchemaResult`.
    async fn get_schema(
        &self,
        request: Request<FlightDescriptor>,
    ) -> Result<Response<SchemaResult>, Status> {
        let AuthOutcome { token, principal } = self.authenticate(&request).await?;

        let descriptor = request.into_inner();

        // Extract table identifier from path or command
        let table_id = if !descriptor.path.is_empty() {
            descriptor.path.join(".")
        } else {
            String::from_utf8(descriptor.cmd.to_vec())
                .map_err(|_| Status::invalid_argument("Invalid descriptor encoding"))?
        };

        if table_id.trim().is_empty() {
            return Err(Status::invalid_argument(
                "Table identifier required in descriptor path or command",
            ));
        }

        debug!("GetSchema for table: {}", table_id);
        visibility::ensure_visible(
            &self.query_executor,
            self.lake_gate.as_ref(),
            principal.as_ref(),
            token.as_deref(),
            std::slice::from_ref(&table_id),
        )
        .await?;

        // Parse table identifier into namespace + table
        let (namespace, table_name) =
            crate::catalog::RestCatalogClient::parse_table_identifier(&table_id).map_err(|e| {
                Status::invalid_argument(format!("Invalid table identifier: {}", e))
            })?;

        // Load table metadata from REST catalog
        let table_response = self
            .catalog_client
            .load_table_with_token(&namespace, &table_name, token.as_deref())
            .await
            .map_err(|e| Status::not_found(format!("Failed to load table {}: {}", table_id, e)))?;

        // Find current schema
        let current_schema_id = table_response.metadata.current_schema_id;
        let schema_def = table_response
            .metadata
            .schemas
            .iter()
            .find(|s| s.schema_id == current_schema_id)
            .or_else(|| table_response.metadata.schemas.last())
            .ok_or_else(|| Status::internal("Table has no schema"))?;

        // Convert Iceberg schema fields to Arrow fields
        let arrow_fields: Vec<arrow_schema::Field> = schema_def
            .fields
            .iter()
            .map(|f| {
                let arrow_type = iceberg_type_to_arrow(&f.field_type);
                arrow_schema::Field::new(&f.name, arrow_type, !f.required)
            })
            .collect();

        // Masked columns are typed as the policy view returns them (CAT-283).
        let masks = self
            .query_executor
            .read()
            .await
            .shield_masks(token.as_deref(), principal.as_ref(), &table_id)
            .await
            .map_err(
                |e| match e.downcast_ref::<crate::query::policy_view::PolicyError>() {
                    Some(p) => Status::failed_precondition(p.0.clone()),
                    None => visibility::policy_status(&e),
                },
            )?;
        let arrow_fields =
            crate::query::policy_view::masked_fields(&table_id, &arrow_fields, &masks);
        let arrow_schema = arrow_schema::Schema::new(arrow_fields);

        // Encode schema as IPC bytes
        let options = arrow_ipc::writer::IpcWriteOptions::default();
        let schema_as_ipc = arrow_flight::SchemaAsIpc::new(&arrow_schema, &options);
        let flight_data: FlightData = schema_as_ipc.into();
        let schema_result = SchemaResult {
            schema: flight_data.data_header,
        };

        info!(
            "GetSchema for {} returned {} fields",
            table_id,
            schema_def.fields.len()
        );

        Ok(Response::new(schema_result))
    }

    /// Poll for flight info (for long-running queries).
    async fn poll_flight_info(
        &self,
        _request: Request<FlightDescriptor>,
    ) -> Result<Response<PollInfo>, Status> {
        Err(Status::unimplemented("PollFlightInfo not supported"))
    }
}

/// Convert an Iceberg type (from JSON metadata) to an Arrow DataType.
/// Map an authentication failure to a gRPC status with a generic message.
/// gRPC status for a failed query: a data policy that cannot be applied
/// (e.g. hash mask under the default salt, L9) is FAILED_PRECONDITION.
fn query_status(e: anyhow::Error) -> Status {
    if let Some(p) = e.downcast_ref::<crate::query::policy_view::PolicyError>() {
        return Status::failed_precondition(p.0.clone());
    }
    error!("Query execution failed: {}", e);
    Status::internal(format!("Query execution failed: {}", e))
}

fn auth_status(failure: AuthFailure) -> Status {
    match failure {
        AuthFailure::Unavailable => Status::unavailable(failure.message()),
        AuthFailure::Missing | AuthFailure::Invalid => Status::unauthenticated(failure.message()),
    }
}

fn iceberg_type_to_arrow(field_type: &serde_json::Value) -> arrow_schema::DataType {
    use arrow_schema::DataType;

    match field_type {
        serde_json::Value::String(s) => match s.as_str() {
            "boolean" => DataType::Boolean,
            "int" | "integer" => DataType::Int32,
            "long" => DataType::Int64,
            "float" => DataType::Float32,
            "double" => DataType::Float64,
            "date" => DataType::Date32,
            "time" => DataType::Time64(arrow_schema::TimeUnit::Microsecond),
            "timestamp" | "timestamptz" => {
                DataType::Timestamp(arrow_schema::TimeUnit::Microsecond, None)
            }
            "string" => DataType::Utf8,
            "uuid" => DataType::Utf8,
            "binary" | "fixed" => DataType::Binary,
            other if other.starts_with("decimal(") => {
                // Parse decimal(precision, scale)
                let inner = other.trim_start_matches("decimal(").trim_end_matches(')');
                let parts: Vec<&str> = inner.split(',').collect();
                if parts.len() == 2 {
                    let precision = parts[0].trim().parse().unwrap_or(38);
                    let scale = parts[1].trim().parse().unwrap_or(0);
                    DataType::Decimal128(precision, scale)
                } else {
                    DataType::Decimal128(38, 0)
                }
            }
            other if other.starts_with("fixed[") => DataType::Binary,
            _ => DataType::Utf8, // Fallback for unknown types
        },
        serde_json::Value::Object(obj) => {
            let type_name = obj.get("type").and_then(|v| v.as_str()).unwrap_or("");
            match type_name {
                "list" => {
                    let element_type = obj
                        .get("element")
                        .map(iceberg_type_to_arrow)
                        .unwrap_or(DataType::Utf8);
                    let element_field = arrow_schema::Field::new("element", element_type, true);
                    DataType::List(Arc::new(element_field))
                }
                "map" => {
                    let key_type = obj
                        .get("key")
                        .map(iceberg_type_to_arrow)
                        .unwrap_or(DataType::Utf8);
                    let value_type = obj
                        .get("value")
                        .map(iceberg_type_to_arrow)
                        .unwrap_or(DataType::Utf8);
                    let entries = arrow_schema::Field::new(
                        "entries",
                        DataType::Struct(
                            vec![
                                arrow_schema::Field::new("key", key_type, false),
                                arrow_schema::Field::new("value", value_type, true),
                            ]
                            .into(),
                        ),
                        false,
                    );
                    DataType::Map(Arc::new(entries), false)
                }
                "struct" => {
                    let fields = obj
                        .get("fields")
                        .and_then(|v| v.as_array())
                        .map(|arr| {
                            arr.iter()
                                .filter_map(|f| {
                                    let name = f.get("name")?.as_str()?;
                                    let ft = f.get("type")?;
                                    let required = f
                                        .get("required")
                                        .and_then(|v| v.as_bool())
                                        .unwrap_or(false);
                                    Some(arrow_schema::Field::new(
                                        name,
                                        iceberg_type_to_arrow(ft),
                                        !required,
                                    ))
                                })
                                .collect::<Vec<_>>()
                        })
                        .unwrap_or_default();
                    DataType::Struct(fields.into())
                }
                _ => DataType::Utf8,
            }
        }
        _ => arrow_schema::DataType::Utf8,
    }
}

#[cfg(test)]
mod rate_limit_tests {
    use super::rate_limited_status;
    use crate::query_limits::RateLimited;

    #[test]
    fn rate_limit_maps_to_resource_exhausted_with_retry_after() {
        let status = rate_limited_status(RateLimited {
            retry_after_secs: 42,
        });
        assert_eq!(status.code(), tonic::Code::ResourceExhausted);
        assert!(status.message().contains("RATE_LIMITED"));
        assert_eq!(status.metadata().get("retry-after").unwrap(), "42");
    }
}
