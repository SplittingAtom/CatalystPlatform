"""Catalog hierarchy models: Catalog -> Namespace -> Table -> Field."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
import re


class Quality(Enum):
    """Data quality tier for namespaces."""

    BRONZE = "bronze"  # Raw, unprocessed data
    SILVER = "silver"  # Cleaned, validated data
    GOLD = "gold"  # Aggregated, business-ready data


NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def validate_name(name: str, entity_type: str) -> None:
    """Validate that a name follows naming conventions."""
    if not NAME_PATTERN.match(name):
        raise ValueError(
            f"{entity_type} name '{name}' must be lowercase, start with a letter, "
            "and contain only letters, numbers, and underscores"
        )


@dataclass
class Field:
    """Represents a column/field in a table."""

    name: str
    data_type: str  # Iceberg type: string, long, double, boolean, timestamp, date, etc.
    nullable: bool = True
    description: Optional[str] = None

    def __post_init__(self):
        validate_name(self.name, "Field")


@dataclass
class Table:
    """Represents an Iceberg table."""

    name: str
    fields: list[Field] = field(default_factory=list)
    description: Optional[str] = None
    partition_by: list[str] = field(default_factory=list)

    def __post_init__(self):
        validate_name(self.name, "Table")

    def add_field(
        self,
        name: str,
        data_type: str,
        nullable: bool = True,
        description: Optional[str] = None,
    ) -> "Table":
        """Add a field to the table. Returns self for chaining."""
        self.fields.append(
            Field(name=name, data_type=data_type, nullable=nullable, description=description)
        )
        return self

    @property
    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]


@dataclass
class Namespace:
    """Represents a namespace within a catalog."""

    name: str
    quality: Quality
    tables: dict[str, Table] = field(default_factory=dict)
    description: Optional[str] = None

    def __post_init__(self):
        validate_name(self.name, "Namespace")

    def add_table(self, table: Table) -> "Namespace":
        """Add a table to the namespace. Returns self for chaining."""
        self.tables[table.name] = table
        return self

    def get_table(self, name: str) -> Optional[Table]:
        return self.tables.get(name)

    @property
    def table_names(self) -> list[str]:
        return list(self.tables.keys())


@dataclass
class Catalog:
    """Top-level catalog containing namespaces."""

    name: str
    namespaces: dict[str, Namespace] = field(default_factory=dict)
    description: Optional[str] = None

    def __post_init__(self):
        validate_name(self.name, "Catalog")

    def add_namespace(self, namespace: Namespace) -> "Catalog":
        """Add a namespace to the catalog. Returns self for chaining."""
        self.namespaces[namespace.name] = namespace
        return self

    def get_namespace(self, name: str) -> Optional[Namespace]:
        return self.namespaces.get(name)

    @property
    def namespace_names(self) -> list[str]:
        return list(self.namespaces.keys())

    def get_full_table_path(self, namespace_name: str, table_name: str) -> str:
        """Get the full namespace path for a table: catalog.namespace.table"""
        return f"{self.name}.{namespace_name}.{table_name}"
