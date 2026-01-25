"""Data ingestion endpoints."""

import io
import json
from typing import Optional

import httpx
import pyarrow as pa
import pyarrow.csv as pcsv
import pyarrow.json as pjson
import pyarrow.parquet as pq
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from config.settings import is_feature_enabled
from core.catalog import Catalog
from core.ingestion import (
    arrow_to_iceberg_type,
    ingest_dataframe,
    normalize_column_name,
)
from core.query import sanitize_for_json
from models import Database, Domain, Quality, Table
from models.storage import StorageTier

router = APIRouter(prefix="/ingest", tags=["Ingestion"])

_catalog: Optional[Catalog] = None


def get_catalog() -> Catalog:
    """Get or create the catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog


def set_catalog(catalog: Catalog) -> None:
    """Set the catalog instance."""
    global _catalog
    _catalog = catalog


class APIIngestPreviewRequest(BaseModel):
    """Request to preview data from an external API endpoint."""
    url: str
    headers: Optional[dict[str, str]] = None
    json_path: Optional[str] = None
    limit: int = 100


class APIIngestRequest(BaseModel):
    """Request to ingest data from an external API endpoint."""
    url: str
    headers: Optional[dict[str, str]] = None
    json_path: Optional[str] = None
    mode: str = "append"
    create_table: bool = False


def _extract_json_path(data: dict | list, json_path: Optional[str]) -> list:
    """Extract data from a JSON response using a dot-notation path."""
    if json_path is None:
        if isinstance(data, list):
            return data
        for key in ["data", "results", "items", "records", "rows"]:
            if key in data and isinstance(data[key], list):
                return data[key]
        return [data] if isinstance(data, dict) else []

    current = data
    for key in json_path.split("."):
        if isinstance(current, dict) and key in current:
            current = current[key]
        else:
            raise ValueError(f"JSON path '{json_path}' not found in response")

    if isinstance(current, list):
        return current
    return [current] if isinstance(current, dict) else []


def _flatten_nested_values(records: list) -> list:
    """Flatten nested arrays and objects to JSON strings for table storage."""
    if not records:
        return records

    all_keys = []
    seen_keys: set = set()
    flattened = []

    for record in records:
        if not isinstance(record, dict):
            flattened.append(record)
            continue

        flat_record = {}
        for key, value in record.items():
            if isinstance(value, (list, dict)):
                flat_record[key] = json.dumps(value)
            else:
                flat_record[key] = value
            if key not in seen_keys:
                all_keys.append(key)
                seen_keys.add(key)
        flattened.append(flat_record)

    normalized = []
    for record in flattened:
        if not isinstance(record, dict):
            normalized.append(record)
            continue
        norm_record = {key: record.get(key) for key in all_keys}
        normalized.append(norm_record)

    return normalized


@router.post("/preview")
async def preview_file(
    file: UploadFile = File(...),
    file_type: str = Query(..., description="csv, json, or parquet"),
    delimiter: str = ",",
    limit: int = 100,
):
    """Preview a file before ingesting."""
    content = await file.read()

    if file_type == "csv":
        df = pcsv.read_csv(
            io.BytesIO(content),
            parse_options=pcsv.ParseOptions(delimiter=delimiter),
        )
    elif file_type == "json":
        df = pjson.read_json(io.BytesIO(content))
    elif file_type == "parquet":
        df = pq.read_table(io.BytesIO(content))
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {file_type}")

    if df.num_rows > limit:
        df = df.slice(0, limit)

    schema = [{"name": f.name, "type": str(f.type)} for f in df.schema]
    data = sanitize_for_json(df.to_pydict())

    return {
        "schema": schema,
        "data": data,
        "total_rows": df.num_rows,
        "preview_rows": min(df.num_rows, limit),
    }


@router.post("/{namespace:path}/{table_name}/csv")
async def ingest_csv(
    namespace: str,
    table_name: str,
    file: UploadFile = File(...),
    delimiter: str = ",",
    mode: str = "append",
):
    """Ingest a CSV file into an Iceberg table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    content = await file.read()
    parse_options = pcsv.ParseOptions(delimiter=delimiter)
    df = pcsv.read_csv(io.BytesIO(content), parse_options=parse_options)

    rows = ingest_dataframe(catalog, table_identifier, df, mode)
    return {"rows_ingested": rows, "table": table_identifier}


@router.post("/{namespace:path}/{table_name}/json")
async def ingest_json(
    namespace: str,
    table_name: str,
    file: UploadFile = File(...),
    mode: str = "append",
):
    """Ingest a JSON file into an Iceberg table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    content = await file.read()
    df = pjson.read_json(io.BytesIO(content))

    rows = ingest_dataframe(catalog, table_identifier, df, mode)
    return {"rows_ingested": rows, "table": table_identifier}


@router.post("/{namespace:path}/{table_name}/parquet")
async def ingest_parquet(
    namespace: str,
    table_name: str,
    file: UploadFile = File(...),
    mode: str = "append",
):
    """Ingest a Parquet file into an Iceberg table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    content = await file.read()
    df = pq.read_table(io.BytesIO(content))

    rows = ingest_dataframe(catalog, table_identifier, df, mode)
    return {"rows_ingested": rows, "table": table_identifier}


@router.post("/bulk")
async def bulk_import(
    files: list[UploadFile] = File(...),
    domain: str = Query(..., description="Domain name"),
    database: str = Query(..., description="Database name"),
    quality: str = Query("bronze", description="Quality tier"),
):
    """Bulk import multiple files as tables in a database.

    When multi-bucket storage is enabled, data is automatically routed
    to the appropriate S3 bucket based on the quality tier.
    """
    catalog = get_catalog()
    results = []
    errors = []

    domain_obj = Domain(name=domain)
    quality_enum = Quality(quality)
    database_obj = Database(name=database, quality=quality_enum)

    # Get bucket info if multi-bucket is enabled
    bucket_info = None
    if is_feature_enabled("multi_bucket_storage"):
        try:
            tier = StorageTier(quality)
            namespace = f"{domain}.{database}"
            bucket = catalog.resolve_bucket_for_tier(tier, namespace)
            if bucket:
                bucket_info = {
                    "bucket_name": bucket.bucket_name,
                    "warehouse_path": bucket.warehouse_path,
                    "resolution_method": bucket.resolution_method,
                }
        except Exception:
            pass  # Fall back to default bucket

    for file in files:
        try:
            filename = file.filename or "unknown"
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            table_name = filename.rsplit(".", 1)[0].lower().replace(" ", "_").replace("-", "_")
            table_name = "".join(c if c.isalnum() or c == "_" else "_" for c in table_name)
            if table_name[0].isdigit():
                table_name = "t_" + table_name

            content = await file.read()

            if ext == "csv":
                df = pcsv.read_csv(io.BytesIO(content))
            elif ext == "json":
                df = pjson.read_json(io.BytesIO(content))
            elif ext == "parquet":
                df = pq.read_table(io.BytesIO(content))
            else:
                errors.append({"file": filename, "error": f"Unsupported file type: {ext}"})
                continue

            # Create table definition from schema
            table = Table(name=table_name)
            column_mapping = {}
            for field in df.schema:
                original_name = field.name
                normalized = normalize_column_name(original_name)
                column_mapping[original_name] = normalized
                iceberg_type = arrow_to_iceberg_type(str(field.type))
                table.add_field(name=normalized, data_type=iceberg_type, nullable=True)

            if column_mapping:
                df = df.rename_columns([column_mapping.get(c, c) for c in df.column_names])

            table_id = catalog.create_table(domain_obj, database_obj, table)
            rows = ingest_dataframe(catalog, table_id, df, "overwrite")

            results.append({
                "file": filename,
                "table": table_id,
                "rows": rows,
                "columns": len(df.schema),
            })

        except Exception as e:
            errors.append({"file": file.filename, "error": str(e)})

    response = {
        "domain": domain,
        "database": database,
        "quality": quality,
        "imported": results,
        "errors": errors,
        "total_tables": len(results),
        "total_errors": len(errors),
    }

    if bucket_info:
        response["storage"] = bucket_info

    return response


@router.post("/bulk/merge")
async def bulk_merge_import(
    files: list[UploadFile] = File(...),
    domain: str = Query(..., description="Domain name"),
    database: str = Query(..., description="Database name"),
    table_name: str = Query(..., description="Target table name"),
    quality: str = Query("bronze", description="Quality tier"),
    mode: str = Query("overwrite", description="Write mode: append or overwrite"),
):
    """Merge multiple files into a single table.

    All files must have compatible schemas (same column names).
    Data from all files is concatenated and written to the target table.
    """
    catalog = get_catalog()

    domain_obj = Domain(name=domain)
    quality_enum = Quality(quality)
    database_obj = Database(name=database, quality=quality_enum)

    # Get bucket info if multi-bucket is enabled
    bucket_info = None
    if is_feature_enabled("multi_bucket_storage"):
        try:
            tier = StorageTier(quality)
            namespace = f"{domain}.{database}"
            bucket = catalog.resolve_bucket_for_tier(tier, namespace)
            if bucket:
                bucket_info = {
                    "bucket_name": bucket.bucket_name,
                    "warehouse_path": bucket.warehouse_path,
                    "resolution_method": bucket.resolution_method,
                }
        except Exception:
            pass  # Fall back to default bucket

    # Read and concatenate all files
    tables = []
    file_info = []
    errors = []

    for file in files:
        try:
            filename = file.filename or "unknown"
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            content = await file.read()

            if ext == "csv":
                df = pcsv.read_csv(io.BytesIO(content))
            elif ext == "json":
                df = pjson.read_json(io.BytesIO(content))
            elif ext == "parquet":
                df = pq.read_table(io.BytesIO(content))
            else:
                errors.append({"file": filename, "error": f"Unsupported file type: {ext}"})
                continue

            tables.append(df)
            file_info.append({"file": filename, "rows": df.num_rows})

        except Exception as e:
            errors.append({"file": file.filename, "error": str(e)})

    if not tables:
        raise HTTPException(status_code=400, detail="No valid files to import")

    # Concatenate all tables
    try:
        combined = pa.concat_tables(tables, promote_options="default")
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to merge files - schemas may be incompatible: {str(e)}"
        )

    # Normalize column names
    table_def = Table(name=table_name)
    column_mapping = {}
    for field in combined.schema:
        original_name = field.name
        normalized = normalize_column_name(original_name)
        column_mapping[original_name] = normalized
        iceberg_type = arrow_to_iceberg_type(str(field.type))
        table_def.add_field(name=normalized, data_type=iceberg_type, nullable=True)

    if column_mapping:
        combined = combined.rename_columns([column_mapping.get(c, c) for c in combined.column_names])

    # Create or get the table
    table_identifier = f"{domain}.{database}.{table_name}"
    table_exists = catalog.table_exists(table_identifier)

    if mode == "overwrite" and table_exists:
        # Drop existing table to allow schema changes
        catalog.drop_table(table_identifier)
        # Use create_table_from_arrow with force=True to skip stale cache check
        table_identifier = catalog.create_table_from_arrow(
            namespace=f"{domain}.{database}",
            table_name=table_name,
            arrow_schema=combined.schema,
            properties={
                "description": "",
                "domain": domain,
                "database": database,
                "quality": quality,
            },
            force=True,
        )
    elif not table_exists:
        table_identifier = catalog.create_table_from_arrow(
            namespace=f"{domain}.{database}",
            table_name=table_name,
            arrow_schema=combined.schema,
            properties={
                "description": "",
                "domain": domain,
                "database": database,
                "quality": quality,
            },
        )

    # Ingest the combined data (use append since we just created/recreated the table)
    rows = ingest_dataframe(catalog, table_identifier, combined, "append" if mode == "overwrite" else mode)

    response = {
        "domain": domain,
        "database": database,
        "table": table_identifier,
        "quality": quality,
        "total_rows": rows,
        "total_columns": len(combined.schema),
        "files_merged": len(file_info),
        "file_details": file_info,
        "errors": errors,
    }

    if bucket_info:
        response["storage"] = bucket_info

    return response


@router.post("/bulk/preview")
async def bulk_preview(files: list[UploadFile] = File(...)):
    """Preview multiple files before bulk import."""
    previews = []

    for file in files:
        try:
            filename = file.filename or "unknown"
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            table_name = filename.rsplit(".", 1)[0].lower().replace(" ", "_").replace("-", "_")
            table_name = "".join(c if c.isalnum() or c == "_" else "_" for c in table_name)
            if table_name[0].isdigit():
                table_name = "t_" + table_name

            content = await file.read()

            if ext == "csv":
                df = pcsv.read_csv(io.BytesIO(content))
            elif ext == "json":
                df = pjson.read_json(io.BytesIO(content))
            elif ext == "parquet":
                df = pq.read_table(io.BytesIO(content))
            else:
                previews.append({"file": filename, "error": f"Unsupported file type: {ext}"})
                continue

            schema = [{"name": f.name, "type": str(f.type)} for f in df.schema]
            previews.append({
                "file": filename,
                "table_name": table_name,
                "schema": schema,
                "rows": df.num_rows,
                "columns": len(schema),
            })

        except Exception as e:
            previews.append({"file": file.filename, "error": str(e)})

    return {"previews": previews}


@router.post("/api/preview")
async def preview_api_endpoint(request: APIIngestPreviewRequest):
    """Preview data from an external API endpoint before ingesting."""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(request.url, headers=request.headers or {})
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=f"API returned error: {e.response.status_code}",
        )
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Failed to connect to API: {str(e)}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="API response is not valid JSON")

    try:
        records = _extract_json_path(data, request.json_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not records:
        raise HTTPException(status_code=400, detail="No records found in API response")

    records = _flatten_nested_values(records)

    try:
        df = pa.Table.from_pylist(records)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to convert JSON to table: {str(e)}")

    total_rows = df.num_rows
    if df.num_rows > request.limit:
        df = df.slice(0, request.limit)

    schema = [{"name": f.name, "type": str(f.type)} for f in df.schema]
    data_dict = sanitize_for_json(df.to_pydict())

    return {
        "schema": schema,
        "data": data_dict,
        "total_rows": total_rows,
        "preview_rows": min(total_rows, request.limit),
    }


@router.post("/{namespace:path}/{table_name}/api")
async def ingest_from_api(
    namespace: str,
    table_name: str,
    request: APIIngestRequest,
):
    """Ingest data from an external API endpoint into an Iceberg table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.get(request.url, headers=request.headers or {})
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=f"API returned error: {e.response.status_code}",
        )
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Failed to connect to API: {str(e)}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="API response is not valid JSON")

    try:
        records = _extract_json_path(data, request.json_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not records:
        raise HTTPException(status_code=400, detail="No records found in API response")

    records = _flatten_nested_values(records)

    try:
        df = pa.Table.from_pylist(records)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to convert JSON to table: {str(e)}")

    # Create table if requested
    if request.create_table and not catalog.table_exists(table_identifier):
        ns_parts = namespace.split(".")
        if len(ns_parts) != 2:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid namespace format: {namespace}. Expected 'domain.database'",
            )
        domain_name, database_name = ns_parts

        domain = Domain(name=domain_name)
        database = Database(name=database_name, quality=Quality.BRONZE)
        table = Table(name=table_name)

        for field in df.schema:
            table.add_field(
                name=normalize_column_name(field.name),
                data_type=arrow_to_iceberg_type(str(field.type)),
                nullable=True,
            )

        catalog.create_table(domain, database, table)

        new_names = [normalize_column_name(f.name) for f in df.schema]
        df = df.rename_columns(new_names)

    rows = ingest_dataframe(catalog, table_identifier, df, request.mode)
    return {"rows_ingested": rows, "table": table_identifier}
