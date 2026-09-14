//! Arrow Flight server implementation.
//!
//! This module implements the Arrow Flight service that streams query results
//! to clients using Apache Arrow's columnar format.

use anyhow::{Context, Result};
use arrow_flight::flight_service_server::{FlightService, FlightServiceServer};
use arrow_flight::{
    Action, ActionType, Criteria, Empty, FlightData, FlightDescriptor, FlightEndpoint,
    FlightInfo, HandshakeRequest, HandshakeResponse, PollInfo, PutResult, SchemaResult,
    Ticket,
};
use futures::stream::BoxStream;
use futures::StreamExt;
use std::pin::Pin;
use std::sync::Arc;
use tokio::sync::RwLock;
use tonic::transport::Server;
use tonic::{Request, Response, Status, Streaming};
use tracing::{debug, error, info, warn};

use crate::catalog::RestCatalogClient;
use crate::config::Config;
use crate::flight::auth::JwtValidator;
use crate::query::executor::QueryExecutor;

/// Arrow Flight server for the Catalyst AI Datalake.
pub struct FlightServer {
    config: Config,
    catalog_client: Arc<RestCatalogClient>,
    query_executor: Arc<RwLock<QueryExecutor>>,
    jwt_validator: Option<JwtValidator>,
}

impl FlightServer {
    /// Create a new Flight server instance.
    pub fn new(config: Config) -> Result<Self> {
        // Create catalog client
        let catalog_client = Arc::new(
            RestCatalogClient::new(&config.catalog)
                .context("Failed to create catalog client")?,
        );

        // Create query executor
        let query_executor = Arc::new(RwLock::new(
            QueryExecutor::new(catalog_client.clone(), &config)
                .context("Failed to create query executor")?,
        ));

        // Create JWT validator if auth is enabled
        let jwt_validator = if config.auth.enabled {
            let secret = config
                .auth
                .jwt_secret
                .as_ref()
                .ok_or_else(|| anyhow::anyhow!("JWT secret required when auth is enabled"))?;
            Some(JwtValidator::new(secret, &config.auth.jwt_audience)?)
        } else {
            warn!("Authentication is DISABLED - all requests will be accepted");
            None
        };

        Ok(Self {
            config,
            catalog_client,
            query_executor,
            jwt_validator,
        })
    }

    /// Create a Flight server with pre-created shared resources.
    pub fn with_shared(
        config: Config,
        catalog_client: Arc<RestCatalogClient>,
        query_executor: Arc<RwLock<QueryExecutor>>,
        jwt_validator: Option<JwtValidator>,
    ) -> Self {
        Self {
            config,
            catalog_client,
            query_executor,
            jwt_validator,
        }
    }

    /// Start the Flight server.
    pub async fn serve(self, addr: &str) -> Result<()> {
        let addr = addr.parse().context("Invalid server address")?;

        info!("Starting Flight server on {}", addr);

        let service = FlightServiceImpl {
            catalog_client: self.catalog_client,
            query_executor: self.query_executor,
            jwt_validator: self.jwt_validator,
            config: self.config,
        };

        Server::builder()
            .add_service(FlightServiceServer::new(service))
            .serve(addr)
            .await
            .context("Flight server failed")?;

        Ok(())
    }
}

/// Flight service implementation.
struct FlightServiceImpl {
    catalog_client: Arc<RestCatalogClient>,
    query_executor: Arc<RwLock<QueryExecutor>>,
    jwt_validator: Option<JwtValidator>,
    config: Config,
}

impl FlightServiceImpl {
    /// Extract the bearer token from a request's authorization header.
    fn extract_token<T>(&self, request: &Request<T>) -> Option<String> {
        let auth_header = request.metadata().get("authorization")?;
        let auth_str = auth_header.to_str().ok()?;
        auth_str.strip_prefix("Bearer ").map(String::from)
    }

    /// Validate the request if authentication is enabled.
    fn validate_auth(&self, request: &Request<impl std::fmt::Debug>) -> Result<(), Status> {
        let Some(validator) = &self.jwt_validator else {
            // Auth disabled
            return Ok(());
        };

        // Get the authorization header
        let auth_header = request
            .metadata()
            .get("authorization")
            .ok_or_else(|| Status::unauthenticated("Missing authorization header"))?;

        let auth_str = auth_header
            .to_str()
            .map_err(|_| Status::unauthenticated("Invalid authorization header"))?;

        // Extract Bearer token
        let token = auth_str
            .strip_prefix("Bearer ")
            .ok_or_else(|| Status::unauthenticated("Invalid authorization format"))?;

        // Validate the token
        validator
            .validate(token)
            .map_err(|e| Status::unauthenticated(format!("Token validation failed: {}", e)))?;

        Ok(())
    }

    /// Validate auth and return the token if valid.
    fn validate_auth_and_get_token<T: std::fmt::Debug>(&self, request: &Request<T>) -> Result<Option<String>, Status> {
        self.validate_auth(request)?;
        Ok(self.extract_token(request))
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
                "Query exceeds maximum length ({} bytes)", Self::MAX_QUERY_LENGTH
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
        let token = self.validate_auth_and_get_token(&request)?;

        debug!("Listing flights");

        let catalog_client = self.catalog_client.clone();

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

                for table in tables {
                    let table_id = format!("{}.{}", namespace, table);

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
        self.validate_auth(&request)?;

        let descriptor = request.into_inner();
        debug!("Getting flight info for: {:?}", descriptor);

        let flight_info = FlightInfo::new()
            .with_descriptor(descriptor.clone())
            .with_endpoint(
                FlightEndpoint::new()
                    .with_ticket(Ticket::new(descriptor.cmd.clone())),
            );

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
        // Extract token before validating (validate_auth_and_get_token also validates)
        let token = self.validate_auth_and_get_token(&request)?;

        let ticket = request.into_inner();
        let sql = Self::parse_sql_ticket(&ticket)?;

        info!("Executing query: {}", sql);

        let executor = self.query_executor.clone();
        let _batch_size = self.config.flight.batch_size;

        // Execute the query and stream results
        let stream = async_stream::try_stream! {
            let executor_guard = executor.read().await;

            // Execute the query (pass token for catalog API authentication)
            let (batches, masking_directives) = executor_guard
                .execute_sql_with_token(&sql, token.as_deref())
                .await
                .map_err(|e| {
                    error!("Query execution failed: {}", e);
                    Status::internal(format!("Query execution failed: {}", e))
                })?;

            // Apply column masking to result batches.
            let batches = crate::policy::masking::apply_masking_to_batches(
                batches, &masking_directives,
            );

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

    /// Put (upload) data - not implemented for read-only server.
    async fn do_put(
        &self,
        _request: Request<Streaming<FlightData>>,
    ) -> Result<Response<Self::DoPutStream>, Status> {
        Err(Status::unimplemented("DoPut not supported - server is read-only"))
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
        self.validate_auth(&request)?;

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
        self.validate_auth(&request)?;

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
        let token = self.validate_auth_and_get_token(&request)?;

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

        // Parse table identifier into namespace + table
        let (namespace, table_name) =
            crate::catalog::RestCatalogClient::parse_table_identifier(&table_id)
                .map_err(|e| Status::invalid_argument(format!("Invalid table identifier: {}", e)))?;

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
                let inner = other
                    .trim_start_matches("decimal(")
                    .trim_end_matches(')');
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
                    let element_field =
                        arrow_schema::Field::new("element", element_type, true);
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
                                    let required =
                                        f.get("required").and_then(|v| v.as_bool()).unwrap_or(false);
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
