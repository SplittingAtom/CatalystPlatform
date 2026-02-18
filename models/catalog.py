"""Catalog hierarchy models: Catalog -> Namespace -> Table -> Field."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Union
import re


class Quality(Enum):
    """Data quality tier for namespaces."""

    SANDBOX = "sandbox"  # Experimentation
    BRONZE = "bronze"  # Raw, unprocessed data
    SILVER = "silver"  # Cleaned, validated data
    GOLD = "gold"  # Aggregated, business-ready data


class PartitionTransform(str, Enum):
    """Supported partition transform types for Iceberg tables.

    Iceberg supports various transforms on source columns for partitioning:
    - identity: Exact value (no transformation)
    - year: Extract year from timestamp/date
    - month: Extract year-month from timestamp/date
    - day: Extract year-month-day from timestamp/date
    - hour: Extract year-month-day-hour from timestamp
    - bucket: Hash into N buckets
    - truncate: Truncate to width W
    """

    IDENTITY = "identity"  # Exact value partitioning
    YEAR = "year"  # Extract year from timestamp/date
    MONTH = "month"  # Extract year-month from timestamp/date
    DAY = "day"  # Extract year-month-day from timestamp/date
    HOUR = "hour"  # Extract year-month-day-hour from timestamp
    BUCKET = "bucket"  # Hash into N buckets
    TRUNCATE = "truncate"  # Truncate to width W


NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass
class PartitionField:
    """Defines a partition field with transform.

    Examples:
        PartitionField("country")  # identity partition
        PartitionField("created_at", transform=PartitionTransform.YEAR)
        PartitionField("user_id", transform=PartitionTransform.BUCKET, transform_arg=16)
        PartitionField("zip_code", transform=PartitionTransform.TRUNCATE, transform_arg=5)
    """

    source_column: str
    transform: PartitionTransform = PartitionTransform.IDENTITY
    transform_arg: Optional[int] = None  # For bucket(N) and truncate(W)
    name: Optional[str] = None  # Partition field name (defaults based on transform)

    def __post_init__(self):
        # Convert string transform to enum if needed
        if isinstance(self.transform, str):
            self.transform = PartitionTransform(self.transform.lower())

        # Validate transform_arg is provided for bucket/truncate
        if self.transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
            if self.transform_arg is None or self.transform_arg < 1:
                raise ValueError(
                    f"{self.transform.value} transform requires a positive integer argument"
                )

        # Set default name if not provided
        if self.name is None:
            if self.transform == PartitionTransform.IDENTITY:
                self.name = self.source_column
            else:
                self.name = f"{self.source_column}_{self.transform.value}"

    def to_spec_string(self) -> str:
        """Convert to human-readable spec string for API responses.

        Returns:
            String like 'country', 'year(created_at)', 'bucket(16, user_id)'
        """
        if self.transform == PartitionTransform.IDENTITY:
            return self.source_column
        elif self.transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
            return f"{self.transform.value}({self.transform_arg}, {self.source_column})"
        else:
            return f"{self.transform.value}({self.source_column})"

    @classmethod
    def from_string(cls, spec: str) -> "PartitionField":
        """Parse a partition spec string.

        Supports:
            "country"                    -> identity(country)
            "year(created_at)"           -> year transform
            "bucket(16, user_id)"        -> bucket transform with N=16
            "truncate(5, zip_code)"      -> truncate transform with W=5

        Args:
            spec: Partition specification string

        Returns:
            PartitionField instance

        Raises:
            ValueError: If spec format is invalid
        """
        spec = spec.strip()

        # Check for transform function pattern: func(args)
        match = re.match(r"^(\w+)\((.+)\)$", spec)
        if match:
            transform_name = match.group(1).lower()
            args = match.group(2)

            try:
                transform = PartitionTransform(transform_name)
            except ValueError:
                raise ValueError(f"Unknown partition transform: {transform_name}")

            if transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
                # Parse: N, column_name
                parts = [p.strip() for p in args.split(",")]
                if len(parts) != 2:
                    raise ValueError(
                        f"{transform_name} requires format: {transform_name}(N, column)"
                    )
                try:
                    transform_arg = int(parts[0])
                except ValueError:
                    raise ValueError(f"First argument to {transform_name} must be an integer")
                return cls(
                    source_column=parts[1],
                    transform=transform,
                    transform_arg=transform_arg,
                )
            else:
                # Temporal transforms: year(col), month(col), etc.
                return cls(source_column=args.strip(), transform=transform)
        else:
            # Simple column name -> identity transform
            return cls(source_column=spec, transform=PartitionTransform.IDENTITY)

    def to_dict(self) -> dict:
        """Convert to dictionary for API responses."""
        result = {
            "source_column": self.source_column,
            "transform": self.transform.value,
            "name": self.name,
        }
        if self.transform_arg is not None:
            result["transform_arg"] = self.transform_arg
        return result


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
    """Represents an Iceberg table.

    Partition specification can be provided as:
    - List of PartitionField objects
    - List of strings (e.g., ["country", "year(created_at)", "bucket(16, user_id)"])
    - Mixed list (backwards compatible)
    """

    name: str
    fields: list[Field] = field(default_factory=list)
    description: Optional[str] = None
    partition_by: list[Union[str, PartitionField]] = field(default_factory=list)

    def __post_init__(self):
        validate_name(self.name, "Table")
        # Convert string partition specs to PartitionField objects
        if self.partition_by:
            converted: list[PartitionField] = []
            for p in self.partition_by:
                if isinstance(p, str):
                    converted.append(PartitionField.from_string(p))
                elif isinstance(p, PartitionField):
                    converted.append(p)
                elif isinstance(p, dict):
                    # Handle dict input from API (e.g., {"source_column": "x", "transform": "year"})
                    transform = PartitionTransform(p.get("transform", "identity"))
                    converted.append(PartitionField(
                        source_column=p["source_column"],
                        transform=transform,
                        transform_arg=p.get("transform_arg"),
                        name=p.get("name"),
                    ))
                else:
                    raise ValueError(f"Invalid partition spec type: {type(p)}")
            self.partition_by = converted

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
