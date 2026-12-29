"""Data query functions for reading from Iceberg tables and views."""

import logging
import math
import re
import threading
from datetime import datetime
from typing import Any, Optional

import pyarrow as pa
import pyarrow.compute as pc
from pyiceberg.expressions import (
    And,
    GreaterThan,
    GreaterThanOrEqual,
    LessThan,
    LessThanOrEqual,
    EqualTo,
)

from core.catalog import Catalog
from core.data_policies.enforcement import (
    PolicyResolver,
    TablePolicy,
    filter_columns,
    policy_for,
)
from core.duckdb_sandbox import fetch_arrow_table
from core.query_registration import register_lake_table
from core.sequential_scan import count_only_projection, sequential_batch_reader
from core.ttl_cache import TTLCache

logger = logging.getLogger(__name__)

# Hot-path metadata caches (C0-F4 / T2): the query path used to open a fresh DB
# connection per request to fetch available views and fusion identifiers, which
# saturated the DB pool under load. These TTLCaches are built lazily on first
# use so the TTL is read from live config, and reset by ``invalidate_metadata_caches``.
_views_cache: Optional[TTLCache] = None
_fusion_cache: Optional[TTLCache] = None
_metadata_cache_lock = threading.Lock()


def _metadata_cache_ttl() -> float:
    from config.settings import get_worker_config

    return get_worker_config().query_metadata_cache_ttl


def _get_views_cache() -> TTLCache:
    global _views_cache
    if _views_cache is None:
        with _metadata_cache_lock:
            if _views_cache is None:
                _views_cache = TTLCache(_metadata_cache_ttl())
    return _views_cache


def _get_fusion_cache() -> TTLCache:
    global _fusion_cache
    if _fusion_cache is None:
        with _metadata_cache_lock:
            if _fusion_cache is None:
                _fusion_cache = TTLCache(_metadata_cache_ttl())
    return _fusion_cache


def invalidate_metadata_caches() -> None:
    """Drop cached views/fusion metadata so the next query reloads from the DB.

    Call after a view or fusion table is created/updated to make the change
    visible before the TTL would otherwise expire.
    """
    if _views_cache is not None:
        _views_cache.invalidate()
    if _fusion_cache is not None:
        _fusion_cache.invalidate()


def sanitize_for_json(data: dict[str, Any]) -> dict[str, Any]:
    """Replace NaN and Inf values with None for JSON serialization."""
    def clean_value(v):
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                return None
        return v

    return {
        key: [clean_value(v) for v in values] if isinstance(values, list) else values
        for key, values in data.items()
    }


def query_table(
    catalog: Catalog,
    table_identifier: str,
    columns: Optional[list[str]] = None,
    row_filter: Optional[str] = None,
    limit: Optional[int] = None,
    snapshot_id: Optional[int] = None,
    as_of_timestamp: Optional[datetime] = None,
) -> pa.Table:
    """
    Query an Iceberg table and return results as a PyArrow Table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        columns: Optional list of columns to select (all if None)
        row_filter: Optional filter expression string
        limit: Optional limit on number of rows returned
        snapshot_id: Query at specific snapshot (time travel)
        as_of_timestamp: Query as of specific time (time travel)

    Returns:
        PyArrow Table with query results

    Note:
        Only one of snapshot_id or as_of_timestamp can be specified.
    """
    if snapshot_id and as_of_timestamp:
        raise ValueError("Cannot specify both snapshot_id and as_of_timestamp")

    table = catalog.get_table(table_identifier, use_cache=True)

    # Resolve timestamp to snapshot_id if provided
    if as_of_timestamp:
        resolved_snapshot_id = catalog.get_snapshot_at_timestamp(table_identifier, as_of_timestamp)
        if resolved_snapshot_id is None:
            raise ValueError(
                f"No snapshot found for timestamp {as_of_timestamp}. "
                "Table may not have existed at that time."
            )
        snapshot_id = resolved_snapshot_id

    selected = tuple(columns) if columns else ("*",)
    scan_kwargs: dict[str, Any] = {"selected_fields": selected}

    if row_filter is not None:
        scan_kwargs["row_filter"] = row_filter
    if limit is not None:
        scan_kwargs["limit"] = limit

    # Add snapshot_id for time travel
    if snapshot_id is not None:
        # Validate snapshot exists
        valid_ids = {s.snapshot_id for s in table.snapshots()}
        if snapshot_id not in valid_ids:
            raise ValueError(
                f"Snapshot {snapshot_id} not found. "
                f"Valid snapshots: {sorted(valid_ids)}"
            )
        scan_kwargs["snapshot_id"] = snapshot_id

    scan = table.scan(**scan_kwargs)
    return scan.to_arrow()


def _extract_timestamp_filters(sql: str, column_names: set[str]) -> Optional[Any]:
    """
    Extract timestamp/date filters from SQL WHERE clause for partition pruning.

    Supports common patterns like:
    - column >= '2024-01-01'
    - column < '2024-02-01'
    - column BETWEEN '2024-01-01' AND '2024-02-01'

    Args:
        sql: SQL query string
        column_names: Set of column names in the table

    Returns:
        PyIceberg filter expression or None
    """
    # Normalize SQL
    normalized = sql.lower()

    # Common timestamp column patterns
    timestamp_cols = {col for col in column_names if any(
        pattern in col.lower()
        for pattern in ['datetime', 'timestamp', 'date', 'time', '_at', '_on']
    )}

    if not timestamp_cols:
        return None

    filters = []

    # Pattern for date comparisons: column >= 'YYYY-MM-DD' or column >= 'YYYY-MM-DD HH:MM:SS'
    date_pattern = r"(\w+)\s*(>=|>|<=|<|=)\s*'(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}:\d{2})?)'?"

    for match in re.finditer(date_pattern, normalized):
        col_name = match.group(1)
        operator = match.group(2)
        date_str = match.group(3)

        # Check if column exists
        matching_col = None
        for tc in timestamp_cols:
            if tc.lower() == col_name:
                matching_col = tc
                break

        if not matching_col:
            continue

        try:
            # Parse date
            if ' ' in date_str:
                date_val = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
            else:
                date_val = datetime.strptime(date_str, '%Y-%m-%d')

            # Create filter expression
            if operator == '>=':
                filters.append(GreaterThanOrEqual(matching_col, date_val))
            elif operator == '>':
                filters.append(GreaterThan(matching_col, date_val))
            elif operator == '<=':
                filters.append(LessThanOrEqual(matching_col, date_val))
            elif operator == '<':
                filters.append(LessThan(matching_col, date_val))
            elif operator == '=':
                filters.append(EqualTo(matching_col, date_val))
        except ValueError:
            continue

    # Also check for BETWEEN pattern
    between_pattern = r"(\w+)\s+between\s+'(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}:\d{2})?)'\s+and\s+'(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}:\d{2})?)'"

    for match in re.finditer(between_pattern, normalized):
        col_name = match.group(1)
        start_str = match.group(2)
        end_str = match.group(3)

        matching_col = None
        for tc in timestamp_cols:
            if tc.lower() == col_name:
                matching_col = tc
                break

        if not matching_col:
            continue

        try:
            if ' ' in start_str:
                start_val = datetime.strptime(start_str, '%Y-%m-%d %H:%M:%S')
            else:
                start_val = datetime.strptime(start_str, '%Y-%m-%d')

            if ' ' in end_str:
                end_val = datetime.strptime(end_str, '%Y-%m-%d %H:%M:%S')
            else:
                end_val = datetime.strptime(end_str, '%Y-%m-%d')

            filters.append(GreaterThanOrEqual(matching_col, start_val))
            filters.append(LessThanOrEqual(matching_col, end_val))
        except ValueError:
            continue

    # Combine filters with AND
    if not filters:
        return None

    result = filters[0]
    for f in filters[1:]:
        result = And(result, f)

    return result


def _extract_columns_for_table(
    sql: str,
    table_name: str,
    table_columns: set[str],
) -> Optional[tuple[str, ...]]:
    """Extract which columns a SQL query references for a specific table.

    Uses conservative regex extraction. Returns None (meaning all columns)
    if the extraction is ambiguous or SELECT * is used.

    Args:
        sql: SQL query string
        table_name: Fully qualified table name (catalog.namespace.table)
        table_columns: Set of all column names in the table

    Returns:
        Tuple of column names to select, or None for all columns
    """
    # Normalize SQL: strip comments, collapse whitespace
    normalized = re.sub(r"'[^']*'", "''", sql)
    normalized = re.sub(r"--[^\n]*", "", normalized)
    normalized = re.sub(r"/\*.*?\*/", "", normalized, flags=re.DOTALL)
    normalized = " ".join(normalized.split())

    # If SELECT * is used anywhere, skip pruning (conservative)
    if re.search(r'\bSELECT\s+\*', normalized, re.IGNORECASE):
        return None

    # If COUNT(*) is the only thing selected, we still need at least one column
    # but we can't prune — let the engine handle it
    if re.search(r'\bSELECT\s+COUNT\s*\(\s*\*\s*\)', normalized, re.IGNORECASE):
        return None

    # Lowercase column names for case-insensitive matching
    lower_columns = {c.lower(): c for c in table_columns}

    # Extract all identifiers that could be column references
    # Match word boundaries, handling qualified refs like table.column
    referenced: set[str] = set()

    # Extract identifiers from the full SQL
    # Match standalone words and the last part of dotted references
    ident_pattern = r'\b([a-zA-Z_][a-zA-Z0-9_]*)\b'
    for match in re.finditer(ident_pattern, normalized, re.IGNORECASE):
        word = match.group(1).lower()
        if word in lower_columns:
            referenced.add(lower_columns[word])

    # Also match the last part of dotted references (table.column)
    dotted_pattern = r'\.([a-zA-Z_][a-zA-Z0-9_]*)\b'
    for match in re.finditer(dotted_pattern, normalized, re.IGNORECASE):
        word = match.group(1).lower()
        if word in lower_columns:
            referenced.add(lower_columns[word])

    if not referenced:
        return None  # No columns found — don't prune

    # Remove SQL keywords that might have matched column names
    sql_keywords = {
        'select', 'from', 'where', 'and', 'or', 'not', 'in', 'is', 'null',
        'as', 'on', 'join', 'left', 'right', 'inner', 'outer', 'full',
        'cross', 'group', 'by', 'order', 'having', 'limit', 'offset',
        'union', 'all', 'distinct', 'case', 'when', 'then', 'else', 'end',
        'asc', 'desc', 'like', 'between', 'exists', 'true', 'false',
        'create', 'table', 'view', 'insert', 'update', 'delete', 'drop',
        'with', 'count', 'sum', 'avg', 'min', 'max', 'cast', 'coalesce',
    }
    referenced = {c for c in referenced if c.lower() not in sql_keywords}

    if not referenced:
        return None

    return tuple(sorted(referenced))


def _extract_where_clause(sql: str) -> Optional[str]:
    """Extract the WHERE clause from a SQL query.

    Returns the predicate string between WHERE and the next clause keyword.

    Args:
        sql: SQL query string

    Returns:
        WHERE clause content or None if not found
    """
    # Normalize: remove string literals (replace with placeholders)
    # to avoid matching keywords inside strings
    placeholders: list[str] = []
    def _replace_string(m):
        placeholders.append(m.group(0))
        return f"__STR{len(placeholders) - 1}__"

    normalized = re.sub(r"'[^']*'", _replace_string, sql)

    # Find WHERE clause
    where_match = re.search(
        r'\bWHERE\b\s+(.+?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|\bLIMIT\b|\bHAVING\b|\bUNION\b|\bEXCEPT\b|\bINTERSECT\b|\bWINDOW\b|$)',
        normalized,
        re.IGNORECASE | re.DOTALL,
    )

    if not where_match:
        return None

    clause = where_match.group(1).strip()
    if not clause:
        return None

    # Restore string literals
    for i, placeholder in enumerate(placeholders):
        clause = clause.replace(f"__STR{i}__", placeholder)

    # Reject dangerous patterns that could indicate injection or unsupported SQL
    dangerous_patterns = [
        r'\bSELECT\b',   # Subqueries
        r'\bLIKE\b',      # LIKE not supported by PyIceberg
        r'\bDROP\b',      # DDL
        r'\bDELETE\b',    # DML
        r'\bUPDATE\b',    # DML
        r'\bINSERT\b',    # DML
        r'\bCREATE\b',    # DDL
        r'\bALTER\b',     # DDL
        r'\bEXEC\b',      # Execution
        r'\bEXECUTE\b',   # Execution
        r';',             # Statement terminator
        r'--',            # Line comment
        r'/\*',           # Block comment
    ]
    for pattern in dangerous_patterns:
        if re.search(pattern, clause, re.IGNORECASE):
            logger.debug(f"Rejected WHERE clause with unsafe pattern: {pattern}")
            return None

    return clause.strip()


def _extract_table_references(sql: str, available_tables: set[str]) -> set[str]:
    """
    Extract table references from SQL query.

    Matches table references against available tables in the catalog.
    Supports formats: catalog.namespace.table, schema.table, table

    Args:
        sql: SQL query string
        available_tables: Set of fully qualified table names (catalog.namespace.table)

    Returns:
        Set of matched table identifiers
    """
    # Normalize SQL for parsing (remove string literals and comments)
    normalized = re.sub(r"'[^']*'", "''", sql)  # Remove string literals
    normalized = re.sub(r"--[^\n]*", "", normalized)  # Remove line comments
    normalized = re.sub(r"/\*.*?\*/", "", normalized, flags=re.DOTALL)  # Remove block comments

    # Build lookup structures
    # Full name -> full name
    full_name_lookup: dict[str, str] = {t: t for t in available_tables}

    # schema.table -> full name (for cases where database is omitted)
    schema_table_lookup: dict[str, str] = {}
    # table -> full name (for unqualified references)
    table_only_lookup: dict[str, str] = {}

    for full_name in available_tables:
        parts = full_name.split(".")
        if len(parts) == 3:
            db, schema, table = parts
            schema_table_key = f"{schema}.{table}"
            # Only add if unambiguous (first match wins)
            if schema_table_key not in schema_table_lookup:
                schema_table_lookup[schema_table_key] = full_name
            if table not in table_only_lookup:
                table_only_lookup[table] = full_name

    matched_tables: set[str] = set()

    # Pattern for potential table references (identifiers with dots)
    # Matches: word.word.word, word.word, or standalone word after FROM/JOIN keywords
    identifier_pattern = r'(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*){0,2})'

    for match in re.finditer(identifier_pattern, normalized, re.IGNORECASE):
        ref = match.group(1).lower()

        # Try full match first (catalog.namespace.table)
        if ref in full_name_lookup:
            matched_tables.add(full_name_lookup[ref])
        # Try schema.table match
        elif ref in schema_table_lookup:
            matched_tables.add(schema_table_lookup[ref])
        # Try table-only match
        elif ref in table_only_lookup:
            matched_tables.add(table_only_lookup[ref])

    # Also check for table references in subqueries and CTEs
    # Pattern for identifiers that look like table references (3-part names)
    three_part_pattern = r'\b([a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*)\b'
    for match in re.finditer(three_part_pattern, normalized, re.IGNORECASE):
        ref = match.group(1).lower()
        if ref in full_name_lookup:
            matched_tables.add(full_name_lookup[ref])

    return matched_tables


def _table_scan_count(sql: str, full_table_name: str) -> int:
    """Count how many times a fully-qualified table is scanned in the SQL.

    Used to decide whether a single-pass streaming Arrow batch reader is safe
    (C2-P2-T2): a batch reader can only be consumed once, so streaming is only
    correct when the table is scanned exactly once. Matches the three-part
    identifier (``catalog.namespace.table``), allowing optional double-quotes
    and whitespace around the dots, after string literals/comments are stripped.
    Conservative by construction: any ambiguity counts as more references, which
    forces the safe full-materialization path.
    """
    normalized = re.sub(r"'[^']*'", "''", sql)
    normalized = re.sub(r"--[^\n]*", "", normalized)
    normalized = re.sub(r"/\*.*?\*/", "", normalized, flags=re.DOTALL)

    parts = full_table_name.split(".")
    pattern = r"\s*\.\s*".join(f'"?{re.escape(p)}"?' for p in parts)
    return len(re.findall(pattern, normalized, re.IGNORECASE))


def _get_available_views() -> dict[str, "ViewRecord"]:
    """Every view with its access metadata, memoized behind a short TTL
    (see :func:`_load_available_views`).

    Cached to avoid a fresh DB connection per query (C0-F4). The returned dict is
    shared — treat it as read-only, and filter it per caller with
    core.view_access.visible_views before use (L10).
    """
    return _get_views_cache().get_or_load(_load_available_views)


def _load_available_views() -> dict[str, "ViewRecord"]:
    """Load every view's current SQL plus owner, visibility and shared groups.

    Returns:
        Dict mapping lower-cased ``catalog.namespace.name`` to a ViewRecord.
        Callers must apply core.view_access.visible_views (L10).
    """
    from core.view_access import ViewRecord

    try:
        from config.settings import get_catalog_db_uri
        from core.views_repository import ViewsRepository

        connection_string = get_catalog_db_uri()
        if not connection_string:
            return {}

        repo = ViewsRepository(connection_string)
        views: dict[str, ViewRecord] = {}
        with repo._get_cursor() as cursor:
            cursor.execute("""
                SELECT v.catalog, v.namespace, v.name, vv.sql_text,
                       v.owner_id, v.visibility,
                       array_agg(vga.group_id) AS group_ids
                FROM views v
                JOIN view_versions vv ON vv.view_id = v.id
                    AND vv.version_id = v.current_version_id
                LEFT JOIN view_group_access vga ON vga.view_id = v.id
                GROUP BY v.id, v.catalog, v.namespace, v.name, vv.sql_text,
                         v.owner_id, v.visibility
            """)
            for row in cursor.fetchall():
                identifier = f"{row['catalog']}.{row['namespace']}.{row['name']}".lower()
                views[identifier] = ViewRecord(
                    sql=row["sql_text"],
                    owner_id=str(row["owner_id"]) if row["owner_id"] is not None else None,
                    visibility=str(row["visibility"]),
                    group_ids=frozenset(str(g) for g in (row["group_ids"] or []) if g is not None),
                )
        return views
    except Exception as e:
        logger.warning(f"Could not load views: {e}")
        return {}


def _caller_views(policy_resolver: Optional[PolicyResolver], lake_tables: set[str]) -> dict[str, str]:
    """The views the resolver's principal may splice in; real tables win (L10)."""
    from core.data_policies.principal import viewer_of
    from core.view_access import visible_views

    return visible_views(_get_available_views(), viewer_of(policy_resolver), lake_tables)


def _list_lake_tables(catalog: Catalog) -> set[str]:
    """Lower-cased ``catalog.namespace.table`` for every lake table."""
    tables: set[str] = set()
    for namespace in catalog.list_namespaces():
        for table_name in catalog.list_tables(namespace):
            tables.add(f"{namespace}.{table_name}".lower())
    return tables


_TABLE_REF_RE = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|TABLE|PIVOT|UNPIVOT|DESCRIBE|SUMMARIZE)\b", re.IGNORECASE
)


def _lake_tables_and_views(
    catalog: Catalog, sql: str, policy_resolver: Optional[PolicyResolver]
) -> tuple[set[str], bool, dict[str, str]]:
    """Lake tables (listed first: a view never shadows a real table, L10) and
    the views the caller may splice in.

    Table-reference detection uses a word-boundary match, so any whitespace
    (newline, tab) after FROM/JOIN counts. When the catalog cannot be listed
    no view is spliced at all: without the table list a colliding view could
    shadow a real table (fail closed).
    """
    available_tables: set[str] = set()
    if not _TABLE_REF_RE.search(sql):
        return available_tables, False, _caller_views(policy_resolver, available_tables)
    try:
        available_tables = _list_lake_tables(catalog)
    except Exception as e:
        logger.warning(f"Error enumerating catalog tables; views are not expanded: {e}")
        return set(), False, {}
    return available_tables, True, _caller_views(policy_resolver, available_tables)


def _get_fusion_identifiers() -> dict[str, str]:
    """Fusion identifiers, memoized behind a short TTL (see :func:`_load_fusion_identifiers`).

    Cached to avoid a fresh DB connection per query (C0-F4). The returned dict is
    shared — treat it as read-only.
    """
    return _get_fusion_cache().get_or_load(_load_fusion_identifiers)


def _load_fusion_identifiers() -> dict[str, str]:
    """Get fusion table identifiers and hot tier paths. Returns empty dict on error."""
    try:
        from config.settings import get_catalog_db_uri, is_feature_enabled

        if not is_feature_enabled("fusion_enabled"):
            return {}
        uri = get_catalog_db_uri()
        if not uri:
            return {}
        from core.fusion_repository import FusionRepository

        repo = FusionRepository(uri)
        return {k.lower(): v for k, v in repo.list_all_identifiers().items()}
    except Exception as e:
        logger.debug(f"Could not load fusion identifiers: {e}")
        return {}


def _align_arrow_schema(hot_table: pa.Table, target_schema: pa.Schema) -> pa.Table:
    """Align hot tier Arrow schema to match cold tier.

    Reorders columns, fills missing columns with nulls, and casts types
    to match the target (cold tier) schema.
    """
    columns = []
    for field in target_schema:
        if field.name in hot_table.column_names:
            col = hot_table.column(field.name)
            if col.type != field.type:
                try:
                    col = col.cast(field.type)
                except Exception as e:
                    logger.warning(
                        f"Failed to cast column {field.name} from {col.type} to "
                        f"{field.type}, filling with NULLs: {e}"
                    )
                    col = pa.nulls(hot_table.num_rows, type=field.type)
            columns.append(col)
        else:
            columns.append(pa.nulls(hot_table.num_rows, type=field.type))
    return pa.table(columns, schema=target_schema)


def _expand_view_references(sql: str, available_views: dict[str, str]) -> tuple[str, set[str]]:
    """
    Expand view references in SQL to their underlying SQL as CTEs.

    Args:
        sql: Original SQL query
        available_views: Dict mapping view identifier to view SQL

    Returns:
        Tuple of (expanded SQL with CTEs, set of tables referenced by views)
    """
    if not available_views:
        return sql, set()

    # Normalize SQL for parsing (remove string literals and comments)
    normalized = re.sub(r"'[^']*'", "''", sql)  # Remove string literals
    normalized = re.sub(r"--[^\n]*", "", normalized)  # Remove line comments
    normalized = re.sub(r"/\*.*?\*/", "", normalized, flags=re.DOTALL)  # Remove block comments

    # Find all potential 3-part identifiers
    three_part_pattern = r'\b([a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*)\b'

    view_refs_found: dict[str, str] = {}  # identifier -> alias-safe name
    tables_from_views: set[str] = set()

    for match in re.finditer(three_part_pattern, normalized, re.IGNORECASE):
        ref = match.group(1).lower()
        if ref in available_views:
            # Found a view reference
            view_sql = available_views[ref]
            # Create a safe CTE alias (replace dots with underscores)
            cte_alias = ref.replace(".", "_")
            view_refs_found[ref] = cte_alias

            # Extract table references from the view's SQL to ensure they're loaded
            # Recursively check for nested views too
            nested_refs = _extract_nested_table_refs(view_sql, available_views)
            tables_from_views.update(nested_refs)

    if not view_refs_found:
        return sql, set()

    # Build CTEs for each view
    cte_parts = []
    for view_id, cte_alias in view_refs_found.items():
        view_sql = available_views[view_id]
        cte_parts.append(f'"{cte_alias}" AS ({view_sql})')

    # Replace view references with CTE aliases in the original SQL
    modified_sql = sql
    for view_id, cte_alias in view_refs_found.items():
        # Replace all occurrences (case-insensitive)
        pattern = re.compile(re.escape(view_id), re.IGNORECASE)
        modified_sql = pattern.sub(f'"{cte_alias}"', modified_sql)

    # Prepend CTEs to the SQL
    cte_clause = "WITH " + ",\n     ".join(cte_parts)
    expanded_sql = f"{cte_clause}\n{modified_sql}"

    logger.info(f"Expanded {len(view_refs_found)} view(s) in query")
    return expanded_sql, tables_from_views


def _extract_nested_table_refs(view_sql: str, available_views: dict[str, str]) -> set[str]:
    """
    Extract table references from view SQL, handling nested views.

    Returns set of actual table identifiers (not views).
    """
    # Pattern for 3-part identifiers
    three_part_pattern = r'\b([a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*)\b'

    tables: set[str] = set()
    visited_views: set[str] = set()

    def extract_recursive(sql: str):
        normalized = re.sub(r"'[^']*'", "''", sql)
        normalized = re.sub(r"--[^\n]*", "", normalized)
        normalized = re.sub(r"/\*.*?\*/", "", normalized, flags=re.DOTALL)

        for match in re.finditer(three_part_pattern, normalized, re.IGNORECASE):
            ref = match.group(1).lower()
            if ref in available_views:
                # It's a view - recurse into its SQL
                if ref not in visited_views:
                    visited_views.add(ref)
                    extract_recursive(available_views[ref])
            else:
                # It's a table
                tables.add(ref)

    extract_recursive(view_sql)
    return tables


_COUNT_STAR_RE = re.compile(
    r"^\s*SELECT\s+COUNT\s*\(\s*\*\s*\)\s+FROM\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){0,2})\s*;?\s*$",
    re.IGNORECASE,
)


def _try_count_star_fast_path(
    catalog: Catalog, sql: str, policy_resolver: Optional[PolicyResolver] = None,
) -> Optional[pa.Table]:
    """Answer ``SELECT COUNT(*) FROM table`` from Iceberg manifest stats.

    PyIceberg's ``TableScan.count()`` sums ``record_count`` from manifest
    entries without reading any data files, which can turn a billion-row
    scan into a metadata-only query that returns in milliseconds. Falls
    back to ``None`` if the SQL doesn't match the simple shape — the
    caller then runs the normal DuckDB path.

    Accepts identifiers in three forms: ``table``, ``namespace.table``,
    ``catalog.namespace.table``. A WHERE/GROUP BY/JOIN/HAVING disqualifies
    the fast path since we don't evaluate predicates here.
    """
    if not sql:
        return None
    m = _COUNT_STAR_RE.match(sql)
    if not m:
        return None
    identifier = m.group(1)
    parts = identifier.split(".")

    try:
        if len(parts) == 3:
            full_name = identifier
        else:
            available = {
                f"{ns}.{t}".lower(): f"{ns}.{t}"
                for ns in catalog.list_namespaces()
                for t in catalog.list_tables(ns)
            }
            if len(parts) == 2:
                full_name = available.get(identifier.lower())
            else:
                matches = [v for k, v in available.items() if k.endswith(f".{identifier.lower()}")]
                full_name = matches[0] if len(matches) == 1 else None
        if not full_name:
            return None
    except Exception as e:
        logger.debug(f"COUNT(*) fast path failed for '{sql[:80]}': {e}")
        return None

    # CAT-216: manifest counts ignore row filters — a filtered caller takes the
    # normal path. A denial (PermissionError) propagates.
    if policy_resolver is not None:
        policies = policy_resolver(frozenset({full_name.lower()}))
        if policy_for(policies, full_name).row_filters:
            return None

    try:
        tbl = catalog.get_table(full_name, use_cache=True)
        scan = tbl.scan()
        try:
            total = scan.count()
        except Exception:
            total = sum(t.file.record_count for t in scan.plan_files())
        logger.info(f"COUNT(*) fast path: {full_name} -> {total} rows from manifests")
        return pa.table({"count_star()": pa.array([total], type=pa.int64())})
    except Exception as e:
        logger.debug(f"COUNT(*) fast path failed for '{sql[:80]}': {e}")
        return None


def _scan_fields(sql: str, full_table_name: str, schema, policy: TablePolicy) -> tuple:
    """Columns to read: the query's own (pruned) plus any the row filters need."""
    column_names = {field.name for field in schema.fields}
    selected = _extract_columns_for_table(sql, full_table_name, column_names)
    if not selected:
        # CAT-269: a bare count(*) reads one narrow column, not all.
        selected = count_only_projection(sql, schema)
    if not selected:
        return ("*",)
    needed = filter_columns(policy, column_names) - set(selected)
    selected = tuple(selected) + tuple(sorted(needed))
    logger.info(
        f"Column pruning: {len(selected)}/{len(column_names)} columns for {full_table_name}"
    )
    return selected


def _scan_row_filter(iceberg_table, sql: str, full_table_name: str, selected_fields, policy: TablePolicy):
    """Predicate pushdown from the caller's WHERE (full, else timestamp-only).

    Skipped when the table has masked columns: filtering the raw scan on a
    masked column would let a caller probe its real values (CAT-216).
    """
    if policy.masks:
        return None
    where_clause = _extract_where_clause(sql)
    if where_clause:
        try:
            # PyIceberg parses row_filter at scan construction — validates the
            # expression without planning files (to_arrow() plans them later).
            test_scan = iceberg_table.scan(row_filter=where_clause, selected_fields=selected_fields)
            _ = test_scan.row_filter
            logger.info(f"Full predicate pushdown for {full_table_name}: {where_clause[:80]}")
            return where_clause
        except Exception as e:
            logger.debug(f"Full predicate pushdown failed for {full_table_name}, falling back: {e}")
    column_names = {field.name for field in iceberg_table.schema().fields}
    return _extract_timestamp_filters(sql, column_names)


def _fusion_hot_rows(full_table_name: str, fusion_identifiers: dict, schema: pa.Schema) -> Optional[pa.Table]:
    """Hot-tier rows of a fusion table, aligned to ``schema`` (None if none)."""
    if full_table_name.lower() not in fusion_identifiers:
        return None
    try:
        from core.fusion_hot_tier import FusionHotTier

        hot_arrow = FusionHotTier(fusion_identifiers[full_table_name.lower()]).read_all_as_arrow()
        if hot_arrow.num_rows == 0:
            return None
        return _align_arrow_schema(hot_arrow, schema)
    except Exception as e:
        logger.warning(f"Hot tier merge failed for {full_table_name}: {e}")
        return None


def _load_table(
    con, catalog: Catalog, sql: str, full_table_name: str, *,
    policy: TablePolicy, stream_candidate: bool, fusion_identifiers: dict,
) -> None:
    """Scan one Iceberg table and register it on ``con`` (policy applied)."""
    db_name, schema_name, table_name = full_table_name.split(".")
    try:
        logger.info(f"Loading table: {full_table_name}")
        iceberg_table = catalog.get_table(full_table_name, use_cache=True)
        selected_fields = _scan_fields(sql, full_table_name, iceberg_table.schema(), policy)
        row_filter = _scan_row_filter(iceberg_table, sql, full_table_name, selected_fields, policy)
        if row_filter is not None:
            scan = iceberg_table.scan(row_filter=row_filter, selected_fields=selected_fields)
        else:
            scan = iceberg_table.scan(selected_fields=selected_fields)

        # Stream (single-pass batch reader) only when exactly one non-fusion
        # table is referenced exactly once (C2-P2-T2 / CAT-92); otherwise
        # materialize. CAT-269: read one file at a time.
        stream_this = (
            stream_candidate
            and full_table_name.lower() not in fusion_identifiers
            and _table_scan_count(sql, full_table_name) == 1
        )
        hot = None
        if stream_this:
            source = sequential_batch_reader(scan)
            logger.info(f"Streaming {full_table_name} into DuckDB (sequential per-file batch reader)")
        else:
            source = scan.to_arrow()
            logger.info(f"Loaded {full_table_name}: {source.num_rows:,} rows")
            hot = _fusion_hot_rows(full_table_name, fusion_identifiers, source.schema)
    except Exception as e:
        logger.error(f"Failed to load table {full_table_name}: {e}")
        raise RuntimeError(f"Failed to load table {full_table_name}: {e}")

    register_lake_table(
        con, db_name, schema_name, table_name, source,
        hot=hot, policy=policy, streaming=stream_this,
    )


def _setup_duckdb_with_tables(
    catalog: Catalog,
    sql: str,
    streaming: bool = False,
    read_only: bool = False,
    policy_resolver: Optional[PolicyResolver] = None,
) -> tuple:
    """
    Shared DuckDB setup: expand views, configure connection, load referenced tables.

    Args:
        catalog: The catalog instance
        sql: SQL query string (may be expanded with view CTEs)
        streaming: When True, large single-table scans are streamed into DuckDB
            via a PyIceberg Arrow batch reader instead of being fully
            materialized first (C2-P2-T2 / ↔CAT-92). Only safe for query paths
            that execute the relation exactly once — callers that re-scan the
            connection (pagination, column stats) must leave this False. The
            streaming path is only engaged for queries referencing exactly one
            non-fusion Iceberg table exactly once (single-pass safe); everything
            else falls back to full materialization automatically.
        read_only: When True, the SQL must be a single SELECT (CAT-214).
            Every connection is sandboxed after the tables are registered
            (core.sql_guard.lock_down): no file or network access,
            configuration locked (CAT-215).
        policy_resolver: Resolves the caller's Shield row filters/masks for the
            tables being registered; they are applied at registration so the
            caller's SQL can only reach filtered, masked rows (CAT-216).
            PermissionError from it (access denied) propagates.

    Returns:
        Tuple of (duckdb_connection, expanded_sql)
        Caller is responsible for closing the connection.
    """
    from config.settings import get_duckdb_config

    duckdb_config = get_duckdb_config()

    available_tables, tables_listed, available_views = _lake_tables_and_views(
        catalog, sql, policy_resolver
    )
    expanded_sql, tables_from_views = _expand_view_references(sql, available_views)

    if expanded_sql != sql:
        logger.debug(f"Expanded SQL:\n{expanded_sql}")
        sql = expanded_sql

    # Stored view SQL is spliced in raw, so the expanded text must be
    # (re-)checked: it is what DuckDB actually executes. Every caller gets
    # exactly one statement and no COPY/ATTACH/SET/... (CAT-215).
    from core.sql_guard import (
        require_no_settings_introspection,
        require_single_select,
        require_single_statement,
    )

    if read_only:
        require_single_select(sql)
    else:
        require_single_statement(sql)
    # No reading the spill path / allowed_directories / limits (L6).
    require_no_settings_introspection(sql)

    # memory_limit/threads plus a private spill directory: after lock_down
    # the connection can read only its own spill files (H1).
    from core.duckdb_sandbox import open_connection

    con = open_connection(duckdb_config)

    try:

        referenced_tables: set[str] = set(tables_from_views)
        if tables_listed:
            referenced_tables = _extract_table_references(sql, available_tables)
            logger.debug(f"Found {len(referenced_tables)} table references in SQL")

        # Load fusion table identifiers for hot tier merging
        fusion_identifiers = _get_fusion_identifiers()

        # Streaming is only single-pass safe when exactly one Iceberg table is
        # referenced (C2-P2-T2). Multi-table joins keep full materialization.
        stream_candidate = (
            streaming
            and duckdb_config.streaming_enabled
            and len(referenced_tables) == 1
        )

        # CAT-216: Shield row filters/masks for every table this query will
        # register (including tables reached through Catalyst views).
        policies = (
            policy_resolver(frozenset(t.lower() for t in referenced_tables))
            if policy_resolver is not None and referenced_tables
            else {}
        )

        created_databases: set[str] = set()
        created_schemas: set[str] = set()

        for full_table_name in referenced_tables:
            parts = full_table_name.split(".")
            if len(parts) != 3:
                continue

            db_name, schema_name, table_name = parts

            if db_name not in created_databases:
                con.execute(f"ATTACH ':memory:' AS \"{db_name}\"")
                created_databases.add(db_name)

            schema_key = f"{db_name}.{schema_name}"
            if schema_key not in created_schemas:
                con.execute(f"CREATE SCHEMA IF NOT EXISTS \"{db_name}\".\"{schema_name}\"")
                created_schemas.add(schema_key)

            _load_table(
                con, catalog, sql, full_table_name,
                policy=policy_for(policies, full_table_name),
                stream_candidate=stream_candidate,
                fusion_identifiers=fusion_identifiers,
            )

        # CAT-215: every connection that runs caller SQL is sandboxed once the
        # lake tables are registered — no file/network access, config locked.
        from core.sql_guard import lock_down

        lock_down(con)
        return con, sql
    except Exception:
        con.close()
        raise


def _first_row(con, sql: str) -> Optional[tuple]:
    """First row of ``sql`` with the result fully drained (or None).

    DuckDB 2.0 keeps a partially fetched execute() result open on the
    connection and then refuses register()/sql()/unregister() with
    ResourceInUseException. Every caller here wants a single aggregate row,
    so draining costs nothing and leaves the connection reusable.
    """
    rows = con.execute(sql).fetchall()
    return rows[0] if rows else None


def _result_columns(con, sql: str) -> set[str]:
    """Column names of ``sql``'s result, leaving the connection reusable.

    The result is drained after reading ``description`` for the same reason
    as _first_row (callers pass a LIMIT 0 query, so this is free).
    """
    result = con.execute(sql)
    columns = {desc[0] for desc in result.description}
    result.fetchall()
    return columns


class WriteRowLimitExceeded(ValueError):
    """A query feeding a table write returned more rows than one write may store."""

    def __init__(self, limit: int):
        super().__init__(
            f"The query returns more than {limit:,} rows, the most one write can store. "
            "Nothing was written. Split it into smaller queries (for example one per "
            "month): create the table with the first, then append the rest."
        )
        self.limit = limit


def query_sql(
    catalog: Catalog,
    sql: str,
    read_only: bool = False,
    policy_resolver: Optional[PolicyResolver] = None,
    write_row_limit: Optional[int] = None,
) -> pa.Table:
    """
    Execute a SQL query using DuckDB against the catalog.

    Supports both Iceberg tables and Catalyst views. View references are
    automatically expanded to their underlying SQL as CTEs before execution.

    Args:
        catalog: The catalog instance
        sql: SQL query string

    Returns:
        PyArrow Table with query results

    Note:
        Tables and views are referenced using standard SQL three-level notation:
        catalog.namespace.table (e.g., baseball.bronze.batting)
        catalog.namespace.view (e.g., baseball.mlb.pitchers)

        The Iceberg hierarchy maps directly to DuckDB:
        - Iceberg database -> DuckDB database (attached)
        - Iceberg schema -> DuckDB schema
        - Iceberg table -> DuckDB table
        - Full reference: catalog.namespace.table

        Views: When a view reference is detected, it is expanded to a CTE
        containing the view's SQL. Tables referenced by the view are also
        loaded automatically.

        Performance: Only tables referenced in the SQL query (including
        tables referenced by views) are loaded, not the entire catalog.

        Memory Limits: DuckDB is configured with memory limits from settings
        to prevent out-of-memory issues. See DUCKDB_MEMORY_LIMIT env var.

        read_only: the SQL, after view expansion, must be a single SELECT
        (else core.sql_guard.ReadOnlyViolation) and runs on a sandboxed
        connection with no file or network access. A query the sandbox
        blocks is not retried.

        policy_resolver: Shield row filters/masks applied at table
        registration (CAT-216); see _setup_duckdb_with_tables.

        write_row_limit: pass this whenever the result will be stored in a
        table (CAT-319). Interactive results are cut to max_result_rows; a
        write source must be complete, so it is returned whole or
        WriteRowLimitExceeded is raised. 0 means no limit.
    """
    from config.settings import get_duckdb_config

    # Fast path: answer single-table COUNT(*) (no WHERE/JOIN/GROUP BY) from
    # Iceberg manifest stats so we don't have to materialize billions of rows
    # in memory.
    fast = _try_count_star_fast_path(catalog, sql, policy_resolver)
    if fast is not None:
        return fast

    duckdb_config = get_duckdb_config()

    def _fetch(con: Any, expanded_sql: str) -> pa.Table:
        if write_row_limit is not None:
            # One row past the limit is enough to know the result is too big.
            fetch_rows = write_row_limit + 1 if write_row_limit > 0 else None
            result = fetch_arrow_table(con, expanded_sql, max_rows=fetch_rows)
            if fetch_rows is not None and result.num_rows > write_row_limit:
                raise WriteRowLimitExceeded(write_row_limit)
            return result
        result = fetch_arrow_table(con, expanded_sql)
        if (
            duckdb_config.max_result_rows > 0
            and result.num_rows > duckdb_config.max_result_rows
        ):
            return result.slice(0, duckdb_config.max_result_rows)
        return result

    # Prefer the streaming path (bounded peak memory for aggregate scans over
    # huge tables, C2-P2-T2). If a streamed single-pass batch reader ever gets
    # scanned more than once by the plan the execution raises — fall back to a
    # fresh full-materialization connection and retry once (fail-safe, correct).
    con, expanded_sql = _setup_duckdb_with_tables(
        catalog, sql, streaming=True, read_only=read_only,
        policy_resolver=policy_resolver,
    )
    try:
        try:
            return _fetch(con, expanded_sql)
        except WriteRowLimitExceeded:
            raise  # the result is too big however it is read
        except Exception as e:
            import duckdb

            if isinstance(e, duckdb.PermissionException):
                raise  # blocked by the sandbox; a retry would only reload the tables
            from core.data_policies.enforcement import PolicyApplicationError

            if isinstance(e, PolicyApplicationError):
                raise  # a broken policy fails the same way on retry
            logger.warning(
                f"Streaming query execution failed ({e}); "
                f"retrying with full materialization"
            )
            con.close()
            con, expanded_sql = _setup_duckdb_with_tables(
                catalog, sql, streaming=False, read_only=read_only,
                policy_resolver=policy_resolver,
            )
            return _fetch(con, expanded_sql)
    finally:
        con.close()


def query_sql_paginated(
    catalog: Catalog,
    sql: str,
    limit: int = 100,
    offset: int = 0,
    sort_column: Optional[str] = None,
    sort_direction: str = "asc",
    policy_resolver: Optional[PolicyResolver] = None,
) -> tuple[pa.Table, int]:
    """
    Execute a paginated SQL query using DuckDB.

    Wraps user SQL in a CTE, runs COUNT(*) for total, then fetches
    the requested page with ORDER BY + LIMIT + OFFSET.

    Args:
        catalog: The catalog instance
        sql: SQL query string
        limit: Page size (max rows to return)
        offset: Number of rows to skip
        sort_column: Optional column to sort by
        sort_direction: Sort direction ("asc" or "desc")

    Returns:
        Tuple of (result_table, total_count)
    """
    # Fast path: single-table COUNT(*) answered from Iceberg manifest stats.
    fast = _try_count_star_fast_path(catalog, sql, policy_resolver)
    if fast is not None:
        # Single-row result, total_count is 1.
        start = min(offset, fast.num_rows)
        end = min(offset + limit, fast.num_rows)
        return fast.slice(start, end - start), fast.num_rows

    con, expanded_sql = _setup_duckdb_with_tables(catalog, sql, policy_resolver=policy_resolver)

    try:
        # Get total count
        count_sql = f"SELECT COUNT(*) AS _total FROM ({expanded_sql}) AS _q"
        total_count = _first_row(con, count_sql)[0]

        # Build paginated query
        order_clause = ""
        if sort_column:
            # Validate sort_column exists in query result schema
            schema_sql = f"SELECT * FROM ({expanded_sql}) AS _q LIMIT 0"
            valid_columns = _result_columns(con, schema_sql)
            if sort_column not in valid_columns:
                raise ValueError(
                    f"Invalid sort column: '{sort_column}'. "
                    f"Available columns: {', '.join(sorted(valid_columns))}"
                )
            direction = "DESC" if sort_direction.lower() == "desc" else "ASC"
            # Escape double quotes in column name to prevent SQL injection
            safe_col = sort_column.replace('"', '""')
            order_clause = f' ORDER BY "{safe_col}" {direction}'

        paginated_sql = (
            f"SELECT * FROM ({expanded_sql}) AS _q"
            f"{order_clause} LIMIT {limit} OFFSET {offset}"
        )

        result = fetch_arrow_table(con, paginated_sql)
        return result, total_count
    finally:
        con.close()


def query_column_stats(
    catalog: Catalog,
    sql: str,
    column: str,
    policy_resolver: Optional[PolicyResolver] = None,
) -> dict[str, Any]:
    """
    Compute statistics for a single column from a SQL query result.

    Args:
        catalog: The catalog instance
        sql: SQL query string (the user's original query)
        column: Column name to compute stats for

    Returns:
        Dictionary with column statistics (type-dependent)
    """
    con, expanded_sql = _setup_duckdb_with_tables(catalog, sql, policy_resolver=policy_resolver)

    try:
        # Validate column exists in query result schema
        schema_sql = f"SELECT * FROM ({expanded_sql}) AS _q LIMIT 0"
        valid_columns = _result_columns(con, schema_sql)
        if column not in valid_columns:
            raise ValueError(
                f"Column '{column}' not found in query result. "
                f"Available columns: {', '.join(sorted(valid_columns))}"
            )

        # Escape double quotes in column name to prevent SQL injection
        safe_col = column.replace('"', '""')
        quoted_col = f'"{safe_col}"'
        base_cte = f"WITH _stats_base AS ({expanded_sql})"

        # Get column type
        type_sql = f"{base_cte} SELECT typeof({quoted_col}) FROM _stats_base LIMIT 1"
        type_result = _first_row(con, type_sql)
        if not type_result:
            return {"column": column, "data_type": "unknown", "count": 0}

        data_type = str(type_result[0])

        # Common stats: count, null count, distinct count
        common_sql = (
            f"{base_cte} SELECT "
            f"COUNT(*) AS total_count, "
            f"COUNT({quoted_col}) AS non_null_count, "
            f"COUNT(DISTINCT {quoted_col}) AS distinct_count "
            f"FROM _stats_base"
        )
        common_result = _first_row(con, common_sql)
        total_count = common_result[0]
        non_null_count = common_result[1]
        null_count = total_count - non_null_count
        distinct_count = common_result[2]

        stats: dict[str, Any] = {
            "column": column,
            "data_type": data_type,
            "count": total_count,
            "null_count": null_count,
            "distinct_count": distinct_count,
            "min": None,
            "max": None,
            "mean": None,
            "stddev": None,
            "top_values": None,
            "histogram": None,
        }

        # Check if numeric type
        numeric_types = {"BIGINT", "INTEGER", "SMALLINT", "TINYINT", "DOUBLE",
                         "FLOAT", "REAL", "DECIMAL", "HUGEINT", "UBIGINT",
                         "UINTEGER", "USMALLINT", "UTINYINT"}
        is_numeric = any(nt in data_type.upper() for nt in numeric_types)

        if is_numeric and non_null_count > 0:
            # Numeric stats: min, max, mean, stddev
            num_sql = (
                f"{base_cte} SELECT "
                f"MIN({quoted_col}), MAX({quoted_col}), "
                f"AVG({quoted_col}::DOUBLE), STDDEV({quoted_col}::DOUBLE) "
                f"FROM _stats_base"
            )
            num_result = _first_row(con, num_sql)
            min_val = num_result[0]
            max_val = num_result[1]
            stats["min"] = float(min_val) if min_val is not None else None
            stats["max"] = float(max_val) if max_val is not None else None
            stats["mean"] = float(num_result[2]) if num_result[2] is not None else None
            stats["stddev"] = float(num_result[3]) if num_result[3] is not None else None

            # Histogram (20 bins) using FLOOR-based bucketing
            if min_val is not None and max_val is not None and min_val != max_val:
                num_bins = 20
                fmin = float(min_val)
                fmax = float(max_val)
                bin_width = (fmax - fmin) / num_bins
                hist_sql = (
                    f"{base_cte} SELECT "
                    f"LEAST(FLOOR(({quoted_col}::DOUBLE - {fmin}) / {bin_width}), {num_bins - 1})::INTEGER AS bucket, "
                    f"COUNT(*) AS cnt "
                    f"FROM _stats_base "
                    f"WHERE {quoted_col} IS NOT NULL "
                    f"GROUP BY bucket ORDER BY bucket"
                )
                hist_rows = con.execute(hist_sql).fetchall()

                # Build bin edges and counts
                bins = [round(fmin + i * bin_width, 6) for i in range(num_bins + 1)]
                counts = [0] * num_bins
                for bucket, cnt in hist_rows:
                    idx = max(0, min(num_bins - 1, int(bucket)))
                    counts[idx] += cnt

                stats["histogram"] = {"bins": bins, "counts": counts}
        else:
            # Categorical: top 10 values
            if non_null_count > 0:
                top_sql = (
                    f"{base_cte} SELECT CAST({quoted_col} AS VARCHAR) AS val, COUNT(*) AS cnt "
                    f"FROM _stats_base "
                    f"WHERE {quoted_col} IS NOT NULL "
                    f"GROUP BY {quoted_col} "
                    f"ORDER BY cnt DESC LIMIT 10"
                )
                top_rows = con.execute(top_sql).fetchall()
                stats["top_values"] = [[str(row[0]), row[1]] for row in top_rows]

        # Sanitize NaN/Inf values
        for key in ("min", "max", "mean", "stddev"):
            val = stats.get(key)
            if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                stats[key] = None

        return stats
    finally:
        con.close()


def get_table_schema(
    catalog: Catalog,
    table_identifier: str,
) -> dict[str, Any]:
    """
    Get the schema of an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)

    Returns:
        Dictionary with schema information
    """
    table = catalog.get_table(table_identifier, use_cache=True)
    schema = table.schema()

    fields = []
    for field in schema.fields:
        fields.append({
            "id": field.field_id,
            "name": field.name,
            "type": str(field.field_type),
            "required": field.required,
        })

    return {
        "table": table_identifier,
        "schema_id": schema.schema_id,
        "fields": fields,
    }


def list_snapshots(
    catalog: Catalog,
    table_identifier: str,
) -> list[dict[str, Any]]:
    """
    List all snapshots (versions) of an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)

    Returns:
        List of snapshot metadata dictionaries
    """
    table = catalog.get_table(table_identifier, use_cache=True)
    snapshots = []

    for snapshot in table.snapshots():
        if snapshot.summary:
            operation = (
                str(snapshot.summary.operation.value)
                if hasattr(snapshot.summary.operation, "value")
                else str(snapshot.summary.operation)
            )
            summary = (
                dict(snapshot.summary.additional_properties)
                if hasattr(snapshot.summary, "additional_properties")
                else {}
            )
        else:
            operation = "unknown"
            summary = {}

        snapshots.append({
            "snapshot_id": snapshot.snapshot_id,
            "timestamp_ms": snapshot.timestamp_ms,
            "operation": operation,
            "summary": summary,
        })

    return snapshots


def get_table_metadata(
    catalog: Catalog,
    table_identifier: str,
) -> dict[str, Any]:
    """
    Get metadata about an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)

    Returns:
        Dictionary with table metadata
    """
    table = catalog.get_table(table_identifier, use_cache=True)
    metadata = table.metadata

    return {
        "table": table_identifier,
        "format_version": metadata.format_version,
        "location": metadata.location,
        "properties": metadata.properties,
        "current_snapshot_id": metadata.current_snapshot_id,
        "last_updated_ms": metadata.last_updated_ms,
    }


def count_rows(
    catalog: Catalog,
    table_identifier: str,
    row_filter: Optional[str] = None,
) -> int:
    """
    Count rows in a table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        row_filter: Optional filter expression

    Returns:
        Number of rows
    """
    table = catalog.get_table(table_identifier, use_cache=True)
    scan_kwargs: dict[str, Any] = {}
    if row_filter is not None:
        scan_kwargs["row_filter"] = row_filter
    scan = table.scan(**scan_kwargs)
    # Count from Iceberg manifest row-counts instead of materializing the whole
    # table into Arrow (C0-F1 OOM class). PyIceberg's DataScan.count() uses
    # per-datafile record counts and only reads data where a residual filter
    # can't be resolved from metadata — so an unfiltered count never scans data.
    return scan.count()


def get_column_statistics(
    catalog: Catalog,
    table_identifier: str,
    columns: Optional[list[str]] = None,
) -> dict[str, Any]:
    """
    Get basic statistics for table columns.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        columns: Optional list of columns (all if None)

    Returns:
        Dictionary with column statistics
    """
    table = catalog.get_table(table_identifier, use_cache=True)
    arrow_table = table.scan().to_arrow()

    if columns:
        col_list = columns
    else:
        col_list = arrow_table.column_names

    stats: dict[str, Any] = {}
    for col_name in col_list:
        if col_name not in arrow_table.column_names:
            continue

        col = arrow_table.column(col_name)
        col_type = str(col.type)

        col_stats: dict[str, Any] = {
            "type": col_type,
            "count": arrow_table.num_rows,
            "null_count": col.null_count,
        }

        # Numeric stats
        if any(t in col_type.lower() for t in ["int", "float", "double"]):
            try:
                col_stats["min"] = pc.min(col).as_py()
                col_stats["max"] = pc.max(col).as_py()
                col_stats["mean"] = pc.mean(col).as_py()
                col_stats["sum"] = pc.sum(col).as_py()
            except Exception:
                pass

        # String stats
        elif any(t in col_type.lower() for t in ["string", "utf8"]):
            try:
                unique_count = pc.count_distinct(col).as_py()
                col_stats["unique_count"] = unique_count

                if unique_count <= 100:
                    unique_vals = pc.unique(col).to_pylist()[:10]
                    col_stats["sample_values"] = unique_vals
            except Exception:
                pass

        stats[col_name] = col_stats

    return {
        "table": table_identifier,
        "row_count": arrow_table.num_rows,
        "column_stats": stats,
    }
