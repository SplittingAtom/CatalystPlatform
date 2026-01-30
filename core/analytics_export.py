"""Analytics export module for CSV and Excel exports.

This module handles exporting query results to CSV and Excel formats.
"""

import csv
import io
import logging
from datetime import datetime
from typing import Any, Optional

logger = logging.getLogger(__name__)


def export_to_csv(
    data: dict[str, list[Any]],
    schema: list[dict[str, str]],
    include_header: bool = True,
) -> bytes:
    """Convert columnar data to CSV format.

    Args:
        data: Column-oriented data dict {column_name: [values]}
        schema: Schema with column names and types
        include_header: Whether to include header row

    Returns:
        CSV file content as bytes
    """
    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)

    # Get column names from schema
    columns = [col["name"] for col in schema]

    # Write header
    if include_header:
        writer.writerow(columns)

    # Determine row count from first column
    row_count = 0
    if columns and columns[0] in data:
        row_count = len(data[columns[0]])

    # Write rows
    for i in range(row_count):
        row = []
        for col in columns:
            values = data.get(col, [])
            value = values[i] if i < len(values) else None
            # Handle None and special values
            if value is None:
                row.append("")
            elif isinstance(value, (list, dict)):
                import json
                row.append(json.dumps(value))
            elif isinstance(value, datetime):
                row.append(value.isoformat())
            else:
                row.append(str(value))
        writer.writerow(row)

    return output.getvalue().encode("utf-8")


def export_to_excel(
    data: dict[str, list[Any]],
    schema: list[dict[str, str]],
    sheet_name: str = "Data",
    include_header: bool = True,
    metadata: Optional[dict[str, Any]] = None,
) -> bytes:
    """Convert columnar data to Excel format.

    Args:
        data: Column-oriented data dict {column_name: [values]}
        schema: Schema with column names and types
        sheet_name: Name of the worksheet
        include_header: Whether to include header row
        metadata: Optional metadata to include in a separate sheet

    Returns:
        Excel file content as bytes

    Raises:
        ImportError: If openpyxl is not installed
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise ImportError(
            "openpyxl is required for Excel export. Install with: pip install openpyxl"
        )

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    # Get column names from schema
    columns = [col["name"] for col in schema]
    column_types = {col["name"]: col.get("type", "string") for col in schema}

    # Styles
    header_font = Font(bold=True)
    header_fill = PatternFill(start_color="E0E0E0", end_color="E0E0E0", fill_type="solid")
    header_alignment = Alignment(horizontal="center")

    # Write header
    row_num = 1
    if include_header:
        for col_num, col_name in enumerate(columns, 1):
            cell = ws.cell(row=row_num, column=col_num, value=col_name)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_alignment
        row_num += 1

    # Determine row count from first column
    data_row_count = 0
    if columns and columns[0] in data:
        data_row_count = len(data[columns[0]])

    # Write data rows
    for i in range(data_row_count):
        for col_num, col_name in enumerate(columns, 1):
            values = data.get(col_name, [])
            value = values[i] if i < len(values) else None

            # Handle special values
            if value is None:
                cell_value = None
            elif isinstance(value, (list, dict)):
                import json
                cell_value = json.dumps(value)
            elif isinstance(value, datetime):
                cell_value = value
            else:
                # Try to preserve numeric types
                col_type = column_types.get(col_name, "string").lower()
                if col_type in ("int", "long", "integer", "bigint", "smallint"):
                    try:
                        cell_value = int(value)
                    except (ValueError, TypeError):
                        cell_value = value
                elif col_type in ("float", "double", "decimal", "numeric"):
                    try:
                        cell_value = float(value)
                    except (ValueError, TypeError):
                        cell_value = value
                else:
                    cell_value = value

            ws.cell(row=row_num, column=col_num, value=cell_value)
        row_num += 1

    # Auto-adjust column widths
    for col_num, col_name in enumerate(columns, 1):
        max_length = len(col_name)
        column_letter = get_column_letter(col_num)

        # Sample first 100 rows for width calculation
        for i in range(min(100, data_row_count)):
            values = data.get(col_name, [])
            if i < len(values) and values[i] is not None:
                cell_length = len(str(values[i]))
                max_length = max(max_length, cell_length)

        # Cap at 50 characters
        adjusted_width = min(max_length + 2, 50)
        ws.column_dimensions[column_letter].width = adjusted_width

    # Add metadata sheet if provided
    if metadata:
        ws_meta = wb.create_sheet(title="Metadata")
        meta_row = 1
        for key, value in metadata.items():
            ws_meta.cell(row=meta_row, column=1, value=key).font = Font(bold=True)
            ws_meta.cell(row=meta_row, column=2, value=str(value))
            meta_row += 1
        ws_meta.column_dimensions["A"].width = 20
        ws_meta.column_dimensions["B"].width = 50

    # Save to bytes
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def generate_filename(
    base_name: str,
    format: str,
    filter_values: Optional[dict[str, Any]] = None,
    include_timestamp: bool = True,
) -> str:
    """Generate a filename for export.

    Args:
        base_name: Base name (dashboard or chart name)
        format: File format (csv or excel)
        filter_values: Optional filter values to include
        include_timestamp: Whether to include timestamp

    Returns:
        Generated filename
    """
    import re

    # Sanitize base name
    safe_name = re.sub(r"[^\w\s-]", "", base_name)
    safe_name = re.sub(r"[-\s]+", "-", safe_name).strip("-")
    safe_name = safe_name[:50]  # Limit length

    parts = [safe_name]

    # Add filter suffix if provided
    if filter_values:
        filter_parts = []
        for key, value in sorted(filter_values.items()):
            if value is not None:
                safe_value = str(value)[:20]
                safe_value = re.sub(r"[^\w-]", "", safe_value)
                filter_parts.append(f"{key}-{safe_value}")
        if filter_parts:
            parts.append("_".join(filter_parts[:3]))  # Max 3 filters in name

    # Add timestamp
    if include_timestamp:
        timestamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
        parts.append(timestamp)

    # Add extension
    extension = "xlsx" if format == "excel" else "csv"

    return f"{'_'.join(parts)}.{extension}"


def get_content_type(format: str) -> str:
    """Get MIME content type for export format.

    Args:
        format: Export format (csv or excel)

    Returns:
        MIME type string
    """
    if format == "excel":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return "text/csv"
