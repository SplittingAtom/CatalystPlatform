"""Domain hierarchy models: Domain -> Database -> Table -> Field."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
import re


class Quality(Enum):
    """Data quality tier for databases."""

    SANDBOX = "sandbox"  # Experimentation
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
class Database:
    """Represents a database within a domain."""

    name: str
    quality: Quality
    tables: dict[str, Table] = field(default_factory=dict)
    description: Optional[str] = None

    def __post_init__(self):
        validate_name(self.name, "Database")

    def add_table(self, table: Table) -> "Database":
        """Add a table to the database. Returns self for chaining."""
        self.tables[table.name] = table
        return self

    def get_table(self, name: str) -> Optional[Table]:
        return self.tables.get(name)

    @property
    def table_names(self) -> list[str]:
        return list(self.tables.keys())


@dataclass
class Domain:
    """Top-level domain containing databases."""

    name: str
    databases: dict[str, Database] = field(default_factory=dict)
    description: Optional[str] = None

    def __post_init__(self):
        validate_name(self.name, "Domain")

    def add_database(self, database: Database) -> "Domain":
        """Add a database to the domain. Returns self for chaining."""
        self.databases[database.name] = database
        return self

    def get_database(self, name: str) -> Optional[Database]:
        return self.databases.get(name)

    @property
    def database_names(self) -> list[str]:
        return list(self.databases.keys())

    def get_full_table_path(self, database_name: str, table_name: str) -> str:
        """Get the full namespace path for a table: domain.database.table"""
        return f"{self.name}.{database_name}.{table_name}"
