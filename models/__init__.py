"""Data models module."""

from models.catalog import Catalog, Namespace, Table, Field, Quality

# Backward compatibility aliases (deprecated)
Domain = Catalog
Database = Namespace

__all__ = ["Catalog", "Namespace", "Table", "Field", "Quality", "Domain", "Database"]
