#!/usr/bin/env python3
"""Example Arrow Flight client for Catalyst.

Demonstrates how to connect to the Catalyst Flight server and:
- List available tables
- Query table data
- Execute SQL queries
- Use authentication

Requirements:
    pip install pyarrow

Usage:
    # Basic usage (no auth)
    python flight_client.py

    # With JWT token
    python flight_client.py --token "your-jwt-token"

    # With API key
    python flight_client.py --api-key "sk_live_your_key"

    # Custom host/port
    python flight_client.py --host 192.168.1.18 --port 8815
"""

import argparse
import json
import sys
from typing import Optional

import pyarrow as pa
import pyarrow.flight as flight


def create_client(
    host: str = "localhost",
    port: int = 8815,
    token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> flight.FlightClient:
    """Create a Flight client with optional authentication.

    Args:
        host: Flight server host
        port: Flight server port
        token: JWT token for authentication
        api_key: API key for authentication

    Returns:
        Configured FlightClient
    """
    location = flight.Location.for_grpc_tcp(host, port)

    # Set up authentication options if provided
    generic_options = []
    if token:
        generic_options.append(("authorization", f"Bearer {token}"))
    elif api_key:
        generic_options.append(("authorization", api_key))

    if generic_options:
        return flight.connect(location, generic_options=generic_options)
    return flight.connect(location)


def list_tables(client: flight.FlightClient) -> list[str]:
    """List all available tables.

    Args:
        client: Flight client

    Returns:
        List of table identifiers
    """
    tables = []
    for info in client.list_flights():
        if info.descriptor.descriptor_type == flight.DescriptorType.CMD:
            table_id = info.descriptor.command.decode("utf-8")
            tables.append(table_id)
            print(f"  {table_id} ({info.total_records:,} rows)")
    return tables


def get_table_info(client: flight.FlightClient, table_id: str) -> flight.FlightInfo:
    """Get metadata for a specific table.

    Args:
        client: Flight client
        table_id: Full table identifier (catalog.namespace.table)

    Returns:
        FlightInfo with table metadata
    """
    descriptor = flight.FlightDescriptor.for_command(table_id.encode("utf-8"))
    return client.get_flight_info(descriptor)


def read_table(
    client: flight.FlightClient,
    table_id: str,
    limit: Optional[int] = None,
    columns: Optional[list[str]] = None,
) -> pa.Table:
    """Read a table as a PyArrow Table.

    Args:
        client: Flight client
        table_id: Full table identifier
        limit: Optional row limit
        columns: Optional list of columns to select

    Returns:
        PyArrow Table with data
    """
    # Build ticket with options
    ticket_str = table_id
    params = []
    if limit:
        params.append(f"limit={limit}")
    if columns:
        params.append(f"columns={','.join(columns)}")
    if params:
        ticket_str = f"{table_id}?{'&'.join(params)}"

    ticket = flight.Ticket(ticket_str.encode("utf-8"))
    reader = client.do_get(ticket)
    return reader.read_all()


def execute_sql(client: flight.FlightClient, sql: str) -> pa.Table:
    """Execute a SQL query and return results.

    Args:
        client: Flight client
        sql: SQL query string

    Returns:
        PyArrow Table with query results
    """
    ticket = flight.Ticket(f"sql:{sql}".encode("utf-8"))
    reader = client.do_get(ticket)
    return reader.read_all()


def do_action(client: flight.FlightClient, action_type: str, body: Optional[dict] = None) -> list[dict]:
    """Execute a server action.

    Args:
        client: Flight client
        action_type: Action type (health, info, sql)
        body: Optional action body

    Returns:
        List of result dictionaries
    """
    body_bytes = json.dumps(body or {}).encode("utf-8") if body else b""
    action = flight.Action(action_type, body_bytes)

    results = []
    for result in client.do_action(action):
        try:
            results.append(json.loads(result.body.to_pybytes().decode("utf-8")))
        except (json.JSONDecodeError, UnicodeDecodeError):
            results.append({"raw": result.body.to_pybytes()})

    return results


def main():
    parser = argparse.ArgumentParser(description="Catalyst Flight Client Example")
    parser.add_argument("--host", default="localhost", help="Flight server host")
    parser.add_argument("--port", type=int, default=8815, help="Flight server port")
    parser.add_argument("--token", help="JWT token for authentication")
    parser.add_argument("--api-key", help="API key for authentication")
    parser.add_argument("--table", help="Specific table to query")
    parser.add_argument("--sql", help="SQL query to execute")
    parser.add_argument("--limit", type=int, default=10, help="Row limit for queries")

    args = parser.parse_args()

    print(f"Connecting to Flight server at {args.host}:{args.port}...")

    try:
        client = create_client(
            host=args.host,
            port=args.port,
            token=args.token,
            api_key=args.api_key,
        )

        # Health check
        print("\n--- Server Health ---")
        results = do_action(client, "health")
        print(f"Status: {results[0].get('status', 'unknown')}")

        # Server info
        print("\n--- Server Info ---")
        results = do_action(client, "info")
        for key, value in results[0].items():
            print(f"  {key}: {value}")

        # List tables
        print("\n--- Available Tables ---")
        tables = list_tables(client)

        if not tables:
            print("  No tables found")
            return

        # Query specific table or first available
        target_table = args.table or (tables[0] if tables else None)

        if target_table:
            print(f"\n--- Table Info: {target_table} ---")
            try:
                info = get_table_info(client, target_table)
                print(f"  Rows: {info.total_records:,}")
                print(f"  Schema:")
                for field in info.schema:
                    print(f"    - {field.name}: {field.type}")

                print(f"\n--- Sample Data (limit={args.limit}) ---")
                table = read_table(client, target_table, limit=args.limit)
                print(table.to_pandas().to_string())

            except flight.FlightNotFoundError:
                print(f"  Table not found: {target_table}")

        # Execute SQL if provided
        if args.sql:
            print(f"\n--- SQL Query ---")
            print(f"Query: {args.sql}")
            table = execute_sql(client, args.sql)
            print(f"Result ({table.num_rows} rows):")
            print(table.to_pandas().to_string())

    except flight.FlightUnavailableError:
        print(f"Error: Could not connect to Flight server at {args.host}:{args.port}")
        print("Make sure the Catalyst API server is running with Flight enabled.")
        sys.exit(1)
    except flight.FlightUnauthenticatedError:
        print("Error: Authentication required. Use --token or --api-key.")
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
