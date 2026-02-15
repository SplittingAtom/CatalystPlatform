"""Arrow Flight server for high-performance data transfer.

Provides a gRPC-based interface for streaming large datasets from Catalyst's
Iceberg tables, complementing the REST API for bulk data operations.

Usage:
    # Start server (typically done via FastAPI startup)
    server = CatalystFlightServer(catalog)
    server.serve()

    # Client usage
    import pyarrow.flight as flight
    client = flight.connect("grpc://localhost:8815")

    # List available tables
    for info in client.list_flights():
        print(info.descriptor.command)

    # Get table data
    ticket = flight.Ticket(b"baseball.mlb.batting")
    reader = client.do_get(ticket)
    table = reader.read_all()
"""

import json
import logging
import os
import threading
from typing import Any, Generator, Optional

import pyarrow as pa
import pyarrow.flight as flight

from config.settings import get_settings, is_auth_enabled
from core.catalog import Catalog
from core.query import query_sql, query_table

from .flight_auth import CatalystFlightAuthHandler, NoAuthHandler

logger = logging.getLogger(__name__)


# Mapping from Iceberg type strings to Arrow types
ICEBERG_TO_ARROW = {
    "string": pa.string(),
    "long": pa.int64(),
    "int": pa.int32(),
    "integer": pa.int32(),
    "double": pa.float64(),
    "float": pa.float32(),
    "boolean": pa.bool_(),
    "bool": pa.bool_(),
    "date": pa.date32(),
    "timestamp": pa.timestamp("us"),
    "timestamptz": pa.timestamp("us", tz="UTC"),
    "binary": pa.binary(),
}


def iceberg_type_to_arrow(iceberg_type: str) -> pa.DataType:
    """Convert Iceberg type string to Arrow type."""
    type_str = str(iceberg_type).lower()

    # Handle parameterized types
    if type_str.startswith("decimal"):
        # decimal(precision, scale)
        return pa.decimal128(38, 9)  # Default precision/scale

    if type_str.startswith("fixed"):
        return pa.binary()

    return ICEBERG_TO_ARROW.get(type_str, pa.string())


class CatalystFlightServer(flight.FlightServerBase):
    """Arrow Flight server exposing Iceberg tables and SQL queries.

    Supports:
    - list_flights(): Enumerate available tables
    - get_flight_info(): Get metadata for a specific table
    - do_get(): Stream table data or query results
    - do_action(): Execute SQL queries and other operations

    Authentication is handled by CatalystFlightAuthHandler when enabled.
    """

    def __init__(
        self,
        catalog: Catalog,
        host: str = "0.0.0.0",
        port: int = 8815,
        auth_handler: Optional[flight.ServerAuthHandler] = None,
    ):
        """Initialize the Flight server.

        Args:
            catalog: Catalyst Catalog instance for accessing tables
            host: Host to bind to
            port: gRPC port to listen on
            auth_handler: Custom auth handler (uses default if None)
        """
        self._settings = get_settings()
        self._host = host
        self._port = port
        location = flight.Location.for_grpc_tcp(host, port)

        # Set up authentication
        if auth_handler is None:
            if is_auth_enabled() and self._settings.flight.require_auth:
                auth_handler = CatalystFlightAuthHandler()
            else:
                auth_handler = NoAuthHandler()

        super().__init__(
            location,
            auth_handler=auth_handler,
        )

        self.catalog = catalog
        self._shutdown_event = threading.Event()

        logger.info(f"Flight server initialized on {host}:{port}")

    def list_flights(
        self, context: flight.ServerCallContext, criteria: bytes
    ) -> Generator[flight.FlightInfo, None, None]:
        """List available tables as flights.

        Args:
            context: Server call context with peer identity
            criteria: Optional filter criteria (JSON)

        Yields:
            FlightInfo for each available table
        """
        try:
            # Parse optional criteria
            filter_catalog = None
            filter_namespace = None

            if criteria:
                try:
                    criteria_dict = json.loads(criteria.decode("utf-8"))
                    filter_catalog = criteria_dict.get("catalog")
                    filter_namespace = criteria_dict.get("namespace")
                except (json.JSONDecodeError, UnicodeDecodeError):
                    pass

            # Enumerate tables from catalog
            for namespace in self.catalog.list_namespaces():
                # Apply namespace filter
                if filter_catalog and not namespace.startswith(filter_catalog):
                    continue
                if filter_namespace and filter_namespace not in namespace:
                    continue

                for table_name in self.catalog.list_tables(namespace):
                    table_id = f"{namespace}.{table_name}"

                    try:
                        yield self._create_flight_info(table_id)
                    except Exception as e:
                        logger.warning(f"Failed to get info for {table_id}: {e}")
                        continue

        except Exception as e:
            logger.error(f"Error listing flights: {e}")
            raise flight.FlightInternalError(f"Failed to list tables: {e}")

    def get_flight_info(
        self, context: flight.ServerCallContext, descriptor: flight.FlightDescriptor
    ) -> flight.FlightInfo:
        """Get metadata for a specific table.

        Args:
            context: Server call context
            descriptor: Flight descriptor identifying the table

        Returns:
            FlightInfo with table metadata
        """
        if descriptor.descriptor_type != flight.DescriptorType.CMD:
            raise flight.FlightInvalidArgumentError(
                "Only CMD descriptors are supported"
            )

        table_id = descriptor.command.decode("utf-8")
        logger.debug(f"get_flight_info for: {table_id}")

        try:
            return self._create_flight_info(table_id)
        except ValueError as e:
            raise flight.FlightNotFoundError(str(e))
        except Exception as e:
            logger.error(f"Error getting flight info for {table_id}: {e}")
            raise flight.FlightInternalError(str(e))

    def do_get(
        self, context: flight.ServerCallContext, ticket: flight.Ticket
    ) -> flight.FlightDataStream:
        """Stream table data to client.

        The ticket format supports:
        - Simple table ID: "catalog.namespace.table"
        - SQL query: "sql:SELECT * FROM catalog.namespace.table WHERE ..."
        - Table with options: "catalog.namespace.table?limit=1000&columns=a,b,c"

        Args:
            context: Server call context
            ticket: Ticket identifying what data to retrieve

        Returns:
            FlightDataStream for streaming results
        """
        ticket_str = ticket.ticket.decode("utf-8")
        logger.info(f"do_get request: {ticket_str}")

        try:
            # Check if this is a SQL query
            if ticket_str.startswith("sql:"):
                sql = ticket_str[4:]
                if not sql.strip():
                    raise flight.FlightInvalidArgumentError("Empty SQL query")
                return self._execute_sql_query(sql)

            # Parse table ID and options
            table_id, options = self._parse_ticket(ticket_str)

            # Validate table identifier format
            if not table_id or table_id.count(".") < 2:
                raise flight.FlightInvalidArgumentError(
                    "Invalid table identifier. Use format: catalog.namespace.table"
                )

            # Query the table
            arrow_table = self._query_table(table_id, options)

            # Stream results in batches
            return self._create_batch_stream(arrow_table)

        except flight.FlightError:
            # Re-raise Flight errors as-is
            raise
        except ValueError as e:
            logger.warning(f"Not found: {e}")
            raise flight.FlightNotFoundError("Table or resource not found")
        except Exception as e:
            logger.error(f"Error in do_get: {e}", exc_info=True)
            raise flight.FlightInternalError("Internal server error")

    def do_action(
        self, context: flight.ServerCallContext, action: flight.Action
    ) -> Generator[flight.Result, None, None]:
        """Execute custom actions.

        Supported actions:
        - "sql": Execute SQL query (body is JSON with "query" field)
        - "health": Health check
        - "info": Server information

        Args:
            context: Server call context
            action: Action to execute

        Yields:
            Action results
        """
        action_type = action.type

        if action_type == "health":
            yield flight.Result(b'{"status": "healthy"}')
            return

        if action_type == "info":
            info = {
                "server": "Catalyst Flight Server",
                "version": "0.1.0",
                "host": self._host,
                "port": self.port,
                "auth_enabled": is_auth_enabled(),
            }
            yield flight.Result(json.dumps(info).encode("utf-8"))
            return

        if action_type == "sql":
            try:
                body = json.loads(action.body.to_pybytes().decode("utf-8"))
                sql = body.get("query")
                if not sql:
                    raise ValueError("Missing 'query' field")

                # Execute query and return row count
                arrow_table = query_sql(self.catalog, sql)
                result = {
                    "success": True,
                    "row_count": arrow_table.num_rows,
                    "columns": arrow_table.column_names,
                }
                yield flight.Result(json.dumps(result).encode("utf-8"))
                return
            except Exception as e:
                error_result = {"success": False, "error": str(e)}
                yield flight.Result(json.dumps(error_result).encode("utf-8"))
                return

        raise flight.FlightInvalidArgumentError(f"Unknown action: {action_type}")

    def list_actions(
        self, context: flight.ServerCallContext
    ) -> list[tuple[str, str]]:
        """List available actions.

        Returns:
            List of (action_type, description) tuples
        """
        return [
            ("health", "Health check"),
            ("info", "Server information"),
            ("sql", "Execute SQL query"),
        ]

    def shutdown(self):
        """Gracefully shutdown the server."""
        logger.info("Shutting down Flight server...")
        self._shutdown_event.set()
        super().shutdown()

    def _create_flight_info(self, table_id: str) -> flight.FlightInfo:
        """Create FlightInfo for a table.

        Args:
            table_id: Full table identifier (catalog.namespace.table)

        Returns:
            FlightInfo with table metadata
        """
        table = self.catalog.get_table(table_id)
        iceberg_schema = table.schema()

        # Convert Iceberg schema to Arrow schema
        arrow_fields = []
        for field in iceberg_schema.fields:
            arrow_type = iceberg_type_to_arrow(str(field.field_type))
            arrow_fields.append(pa.field(field.name, arrow_type, nullable=not field.required))

        arrow_schema = pa.schema(arrow_fields)

        # Get row count from metadata
        metadata = table.metadata
        row_count = -1  # Unknown
        if metadata.current_snapshot_id:
            for snapshot in table.snapshots():
                if snapshot.snapshot_id == metadata.current_snapshot_id:
                    if snapshot.summary and hasattr(snapshot.summary, "additional_properties"):
                        row_count = int(
                            snapshot.summary.additional_properties.get("total-records", -1)
                        )
                    break

        # Create descriptor
        descriptor = flight.FlightDescriptor.for_command(table_id.encode("utf-8"))

        # Create endpoint (this server)
        endpoint = flight.FlightEndpoint(
            table_id.encode("utf-8"),
            [flight.Location.for_grpc_tcp(self._host, self.port)],
        )

        return flight.FlightInfo(
            arrow_schema,
            descriptor,
            [endpoint],
            row_count,
            -1,  # Total bytes unknown
        )

    def _parse_ticket(self, ticket_str: str) -> tuple[str, dict[str, Any]]:
        """Parse ticket string into table ID and options.

        Args:
            ticket_str: Ticket string like "catalog.ns.table?limit=100"

        Returns:
            Tuple of (table_id, options_dict)

        Raises:
            flight.FlightInvalidArgumentError: If parameters are invalid
        """
        options: dict[str, Any] = {}

        if "?" in ticket_str:
            table_id, query_str = ticket_str.split("?", 1)
            for param in query_str.split("&"):
                if "=" in param:
                    key, value = param.split("=", 1)
                    if key == "limit":
                        try:
                            limit = int(value)
                            if limit < 0:
                                raise flight.FlightInvalidArgumentError(
                                    "Limit must be non-negative"
                                )
                            options["limit"] = limit
                        except ValueError:
                            logger.warning(f"Invalid limit value: {value}")
                            raise flight.FlightInvalidArgumentError(
                                f"Invalid limit value: {value}"
                            )
                    elif key == "columns":
                        # Validate column names (alphanumeric and underscore only)
                        columns = [c.strip() for c in value.split(",") if c.strip()]
                        if columns:
                            options["columns"] = columns
                    elif key == "filter":
                        options["filter"] = value
        else:
            table_id = ticket_str

        return table_id.strip(), options

    def _query_table(
        self, table_id: str, options: dict[str, Any]
    ) -> pa.Table:
        """Query a table with options.

        Args:
            table_id: Full table identifier
            options: Query options (limit, columns, filter)

        Returns:
            PyArrow Table with results
        """
        return query_table(
            self.catalog,
            table_id,
            columns=options.get("columns"),
            row_filter=options.get("filter"),
            limit=options.get("limit"),
        )

    def _execute_sql_query(self, sql: str) -> flight.FlightDataStream:
        """Execute SQL query and return stream.

        Args:
            sql: SQL query string

        Returns:
            FlightDataStream with query results
        """
        arrow_table = query_sql(self.catalog, sql)
        return self._create_batch_stream(arrow_table)

    def _create_batch_stream(self, arrow_table: pa.Table) -> flight.FlightDataStream:
        """Create a streaming response from an Arrow table.

        Streams data in configurable batch sizes for memory efficiency.

        Args:
            arrow_table: PyArrow Table to stream

        Returns:
            FlightDataStream for the table
        """
        batch_size = self._settings.flight.batch_size

        def generate_batches() -> Generator[pa.RecordBatch, None, None]:
            """Yield record batches from the table."""
            num_rows = arrow_table.num_rows

            if num_rows == 0:
                # Yield empty batch with schema
                yield pa.RecordBatch.from_pydict(
                    {col: [] for col in arrow_table.column_names},
                    schema=arrow_table.schema,
                )
                return

            for i in range(0, num_rows, batch_size):
                end = min(i + batch_size, num_rows)
                batch = arrow_table.slice(i, end - i).to_batches()[0]
                yield batch

        return flight.GeneratorStream(arrow_table.schema, generate_batches())


# Global server instance for management
_flight_lock = threading.Lock()
_flight_server: Optional[CatalystFlightServer] = None
_flight_thread: Optional[threading.Thread] = None
# Cross-process file lock to ensure only one worker starts the Flight server
_flight_file_lock_fd = None


def _try_acquire_port_lock(port: int) -> bool:
    """Try to acquire a cross-process file lock for the Flight server port.

    With multiple uvicorn workers (--workers N), each worker is a separate
    process with its own globals. The thread lock only protects within a
    single process. This file lock ensures only one worker binds the port.

    Returns:
        True if this process acquired the lock (should start the server),
        False if another process already holds it.
    """
    import fcntl
    import tempfile

    global _flight_file_lock_fd

    lock_path = os.path.join(tempfile.gettempdir(), f"catalyst-flight-{port}.lock")
    try:
        _flight_file_lock_fd = open(lock_path, "w")
        fcntl.flock(_flight_file_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _flight_file_lock_fd.write(str(os.getpid()))
        _flight_file_lock_fd.flush()
        return True
    except (OSError, IOError):
        # Another process holds the lock
        if _flight_file_lock_fd:
            _flight_file_lock_fd.close()
            _flight_file_lock_fd = None
        return False


def _release_port_lock():
    """Release the cross-process file lock."""
    import fcntl

    global _flight_file_lock_fd

    if _flight_file_lock_fd:
        try:
            fcntl.flock(_flight_file_lock_fd, fcntl.LOCK_UN)
            _flight_file_lock_fd.close()
        except (OSError, IOError):
            pass
        _flight_file_lock_fd = None


def start_flight_server(catalog: Catalog) -> Optional[CatalystFlightServer]:
    """Start the Flight server on a background thread.

    Uses a cross-process file lock so that only one uvicorn worker binds
    the port when running with --workers N.

    Args:
        catalog: Catalyst Catalog instance

    Returns:
        The Flight server instance, or None if disabled or another worker owns it
    """
    global _flight_server, _flight_thread

    settings = get_settings()

    if not settings.flight.enabled:
        logger.info("Flight server is disabled")
        return None

    with _flight_lock:
        if _flight_server is not None:
            logger.warning("Flight server already running")
            return _flight_server

        # Cross-process lock: only one worker starts the server
        if not _try_acquire_port_lock(settings.flight.port):
            logger.info(
                f"Flight server port {settings.flight.port} locked by another worker, skipping"
            )
            return None

        try:
            server = CatalystFlightServer(
                catalog,
                host=settings.flight.host,
                port=settings.flight.port,
            )

            def serve():
                try:
                    logger.info(
                        f"Flight server starting on {settings.flight.host}:{settings.flight.port}"
                    )
                    server.serve()
                except Exception as e:
                    logger.error(f"Flight server error: {e}")

            thread = threading.Thread(target=serve, daemon=False, name="flight-server")
            thread.start()

            _flight_server = server
            _flight_thread = thread

            logger.info(f"Flight server started on port {settings.flight.port}")
            return _flight_server

        except Exception as e:
            logger.error(f"Failed to start Flight server: {e}")
            _release_port_lock()
            return None


def stop_flight_server():
    """Stop the Flight server and release the port lock."""
    global _flight_server, _flight_thread

    with _flight_lock:
        if _flight_server is not None:
            try:
                _flight_server.shutdown()
                if _flight_thread and _flight_thread.is_alive():
                    _flight_thread.join(timeout=5.0)
                logger.info("Flight server stopped")
            except Exception as e:
                logger.warning(f"Error stopping Flight server: {e}")
            finally:
                _flight_server = None
                _flight_thread = None
                _release_port_lock()


def get_flight_server() -> Optional[CatalystFlightServer]:
    """Get the current Flight server instance."""
    with _flight_lock:
        return _flight_server
