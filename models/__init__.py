"""Data models module."""

from models.catalog import (
    Catalog,
    Field,
    Namespace,
    PartitionField,
    PartitionTransform,
    Quality,
    Table,
)

# Backward compatibility aliases (deprecated)
Domain = Catalog
Database = Namespace

__all__ = [
    "Catalog",
    "Database",
    "Domain",
    "Field",
    "Namespace",
    "PartitionField",
    "PartitionTransform",
    "Quality",
    "Table",
]
