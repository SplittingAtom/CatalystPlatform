"""Pydantic models for Polars wrangling operations."""

from enum import Enum
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field


# ============================================================================
# Enums
# ============================================================================


class FilterOperator(str, Enum):
    """Filter comparison operators."""

    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    IN = "in"
    NOT_IN = "not_in"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    REGEX = "regex"
    IS_NULL = "is_null"
    IS_NOT_NULL = "is_not_null"
    BETWEEN = "between"


class JoinType(str, Enum):
    """Join types."""

    INNER = "inner"
    LEFT = "left"
    RIGHT = "right"
    OUTER = "outer"
    SEMI = "semi"
    ANTI = "anti"


class AggFunction(str, Enum):
    """Aggregation functions."""

    SUM = "sum"
    MEAN = "mean"
    MIN = "min"
    MAX = "max"
    COUNT = "count"
    FIRST = "first"
    LAST = "last"
    STD = "std"
    VAR = "var"
    N_UNIQUE = "n_unique"
    LIST = "list"
    MEDIAN = "median"


class FillNullStrategy(str, Enum):
    """Fill null strategies."""

    VALUE = "value"
    FORWARD = "forward"
    BACKWARD = "backward"
    MEAN = "mean"
    MIN = "min"
    MAX = "max"
    ZERO = "zero"


class DataType(str, Enum):
    """Polars data types for casting."""

    STRING = "string"
    INT32 = "int32"
    INT64 = "int64"
    FLOAT32 = "float32"
    FLOAT64 = "float64"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"


class DateTimeComponent(str, Enum):
    """DateTime extraction components."""

    YEAR = "year"
    MONTH = "month"
    DAY = "day"
    HOUR = "hour"
    MINUTE = "minute"
    SECOND = "second"
    WEEKDAY = "weekday"
    WEEK = "week"
    DAY_OF_YEAR = "day_of_year"
    QUARTER = "quarter"


class WindowFunction(str, Enum):
    """Window functions."""

    SUM = "sum"
    MEAN = "mean"
    MIN = "min"
    MAX = "max"
    COUNT = "count"
    RANK = "rank"
    DENSE_RANK = "dense_rank"
    ROW_NUMBER = "row_number"


class RollingFunction(str, Enum):
    """Rolling functions."""

    SUM = "sum"
    MEAN = "mean"
    MIN = "min"
    MAX = "max"
    STD = "std"
    VAR = "var"


# ============================================================================
# Operation Configs
# ============================================================================


class FilterConfig(BaseModel):
    """Filter rows by condition."""

    column: str
    operator: FilterOperator
    value: Optional[Any] = None
    value2: Optional[Any] = None


class SelectConfig(BaseModel):
    """Select specific columns."""

    columns: list[str]


class HeadConfig(BaseModel):
    """Get first N rows."""

    n: int = 10


class TailConfig(BaseModel):
    """Get last N rows."""

    n: int = 10


class SliceConfig(BaseModel):
    """Get rows by offset and length."""

    offset: int = 0
    length: int = 100


class SampleConfig(BaseModel):
    """Random sample of rows."""

    n: Optional[int] = None
    fraction: Optional[float] = None
    seed: Optional[int] = None


class UniqueConfig(BaseModel):
    """Remove duplicate rows."""

    columns: Optional[list[str]] = None
    keep: Literal["first", "last", "any", "none"] = "first"


class RenameConfig(BaseModel):
    """Rename columns."""

    mapping: dict[str, str]


class DropConfig(BaseModel):
    """Drop columns."""

    columns: list[str]


class CastConfig(BaseModel):
    """Cast column to different type."""

    column: str
    dtype: DataType


class WithColumnConfig(BaseModel):
    """Add or modify a column with an expression."""

    name: str
    expression: str


class ReorderConfig(BaseModel):
    """Reorder columns."""

    columns: list[str]


class SortConfig(BaseModel):
    """Sort by columns."""

    columns: list[str]
    descending: Union[bool, list[bool]] = False
    nulls_last: bool = True


class TopKConfig(BaseModel):
    """Get top K rows by column."""

    k: int
    column: str
    descending: bool = True


class AggregationSpec(BaseModel):
    """Specification for an aggregation."""

    column: str
    function: AggFunction
    alias: Optional[str] = None


class GroupByConfig(BaseModel):
    """Group by and aggregate."""

    group_columns: list[str]
    aggregations: list[AggregationSpec]


class PivotConfig(BaseModel):
    """Pivot table."""

    on: str
    index: list[str]
    values: str
    aggregate: AggFunction = AggFunction.SUM


class UnpivotConfig(BaseModel):
    """Unpivot/melt table."""

    on: list[str]
    index: Optional[list[str]] = None
    variable_name: str = "variable"
    value_name: str = "value"


class JoinConfig(BaseModel):
    """Join with another table."""

    right_table: str
    left_on: list[str]
    right_on: list[str]
    how: JoinType = JoinType.INNER
    suffix: str = "_right"


class ConcatConfig(BaseModel):
    """Concatenate with other tables."""

    tables: list[str]
    how: Literal["vertical", "horizontal", "diagonal"] = "vertical"


class StrLowerConfig(BaseModel):
    """Convert string to lowercase."""

    column: str
    output_column: Optional[str] = None


class StrUpperConfig(BaseModel):
    """Convert string to uppercase."""

    column: str
    output_column: Optional[str] = None


class StrStripConfig(BaseModel):
    """Strip whitespace from string."""

    column: str
    output_column: Optional[str] = None
    characters: Optional[str] = None


class StrReplaceConfig(BaseModel):
    """Replace pattern in string."""

    column: str
    pattern: str
    replacement: str
    literal: bool = False
    output_column: Optional[str] = None


class StrExtractConfig(BaseModel):
    """Extract with regex."""

    column: str
    pattern: str
    group_index: int = 1
    output_column: Optional[str] = None


class StrSplitConfig(BaseModel):
    """Split string by separator."""

    column: str
    separator: str
    output_column: Optional[str] = None


class StrContainsConfig(BaseModel):
    """Check if string contains pattern."""

    column: str
    pattern: str
    literal: bool = False
    output_column: Optional[str] = None


class StrConcatConfig(BaseModel):
    """Concatenate string columns."""

    columns: list[str]
    separator: str = ""
    output_column: str


class DtExtractConfig(BaseModel):
    """Extract datetime component."""

    column: str
    component: DateTimeComponent
    output_column: Optional[str] = None


class DtTruncateConfig(BaseModel):
    """Truncate datetime to interval."""

    column: str
    every: str
    output_column: Optional[str] = None


class DtOffsetConfig(BaseModel):
    """Offset datetime by duration."""

    column: str
    offset: str
    output_column: Optional[str] = None


class FillNullConfig(BaseModel):
    """Fill null values."""

    column: str
    strategy: FillNullStrategy = FillNullStrategy.VALUE
    value: Optional[Any] = None
    output_column: Optional[str] = None


class DropNullsConfig(BaseModel):
    """Drop rows with null values."""

    columns: Optional[list[str]] = None


class WhenThenCase(BaseModel):
    """A single when-then case."""

    when: str
    then: Any


class WhenThenConfig(BaseModel):
    """Conditional logic (CASE WHEN)."""

    cases: list[WhenThenCase]
    otherwise: Any = None
    output_column: str


class WindowConfig(BaseModel):
    """Window function."""

    column: str
    function: WindowFunction
    partition_by: Optional[list[str]] = None
    order_by: Optional[list[str]] = None
    descending: bool = False
    output_column: str


class RollingConfig(BaseModel):
    """Rolling calculation."""

    column: str
    function: RollingFunction
    window_size: int
    min_periods: Optional[int] = None
    center: bool = False
    output_column: str


class ArithmeticConfig(BaseModel):
    """Arithmetic expression."""

    expression: str
    output_column: str


class ExplodeConfig(BaseModel):
    """Explode list column."""

    column: str


class FlattenConfig(BaseModel):
    """Flatten nested struct column."""

    column: str


class SaveToExistingConfig(BaseModel):
    """Save dataframe to existing Iceberg table."""

    target_table: str
    mode: Literal["append", "overwrite"] = "append"


class SaveToNewConfig(BaseModel):
    """Save dataframe to new Iceberg table."""

    target_table: str


# ============================================================================
# Unified Operation Model
# ============================================================================


class OperationType(str, Enum):
    """All supported operation types."""

    # Selection & Filtering
    FILTER = "filter"
    SELECT = "select"
    HEAD = "head"
    TAIL = "tail"
    SLICE = "slice"
    SAMPLE = "sample"
    UNIQUE = "unique"

    # Column Operations
    RENAME = "rename"
    DROP = "drop"
    CAST = "cast"
    WITH_COLUMN = "with_column"
    REORDER = "reorder"

    # Sorting
    SORT = "sort"
    TOP_K = "top_k"

    # Aggregations
    GROUP_BY = "group_by"
    PIVOT = "pivot"
    UNPIVOT = "unpivot"

    # Joins
    JOIN = "join"
    CONCAT = "concat"

    # String Operations
    STR_LOWER = "str_lower"
    STR_UPPER = "str_upper"
    STR_STRIP = "str_strip"
    STR_REPLACE = "str_replace"
    STR_EXTRACT = "str_extract"
    STR_SPLIT = "str_split"
    STR_CONTAINS = "str_contains"
    STR_CONCAT = "str_concat"

    # DateTime Operations
    DT_EXTRACT = "dt_extract"
    DT_TRUNCATE = "dt_truncate"
    DT_OFFSET = "dt_offset"

    # Null Handling
    FILL_NULL = "fill_null"
    DROP_NULLS = "drop_nulls"

    # Expressions
    WHEN_THEN = "when_then"
    WINDOW = "window"
    ROLLING = "rolling"
    ARITHMETIC = "arithmetic"

    # Nested Data
    EXPLODE = "explode"
    FLATTEN = "flatten"

    # Datalake Operations
    SAVE_TO_EXISTING = "save_to_existing"
    SAVE_TO_NEW = "save_to_new"


OPERATION_CONFIG_MAP = {
    OperationType.FILTER: FilterConfig,
    OperationType.SELECT: SelectConfig,
    OperationType.HEAD: HeadConfig,
    OperationType.TAIL: TailConfig,
    OperationType.SLICE: SliceConfig,
    OperationType.SAMPLE: SampleConfig,
    OperationType.UNIQUE: UniqueConfig,
    OperationType.RENAME: RenameConfig,
    OperationType.DROP: DropConfig,
    OperationType.CAST: CastConfig,
    OperationType.WITH_COLUMN: WithColumnConfig,
    OperationType.REORDER: ReorderConfig,
    OperationType.SORT: SortConfig,
    OperationType.TOP_K: TopKConfig,
    OperationType.GROUP_BY: GroupByConfig,
    OperationType.PIVOT: PivotConfig,
    OperationType.UNPIVOT: UnpivotConfig,
    OperationType.JOIN: JoinConfig,
    OperationType.CONCAT: ConcatConfig,
    OperationType.STR_LOWER: StrLowerConfig,
    OperationType.STR_UPPER: StrUpperConfig,
    OperationType.STR_STRIP: StrStripConfig,
    OperationType.STR_REPLACE: StrReplaceConfig,
    OperationType.STR_EXTRACT: StrExtractConfig,
    OperationType.STR_SPLIT: StrSplitConfig,
    OperationType.STR_CONTAINS: StrContainsConfig,
    OperationType.STR_CONCAT: StrConcatConfig,
    OperationType.DT_EXTRACT: DtExtractConfig,
    OperationType.DT_TRUNCATE: DtTruncateConfig,
    OperationType.DT_OFFSET: DtOffsetConfig,
    OperationType.FILL_NULL: FillNullConfig,
    OperationType.DROP_NULLS: DropNullsConfig,
    OperationType.WHEN_THEN: WhenThenConfig,
    OperationType.WINDOW: WindowConfig,
    OperationType.ROLLING: RollingConfig,
    OperationType.ARITHMETIC: ArithmeticConfig,
    OperationType.EXPLODE: ExplodeConfig,
    OperationType.FLATTEN: FlattenConfig,
    OperationType.SAVE_TO_EXISTING: SaveToExistingConfig,
    OperationType.SAVE_TO_NEW: SaveToNewConfig,
}


class Operation(BaseModel):
    """A single wrangling operation."""

    id: Optional[str] = None
    type: OperationType
    config: dict[str, Any]
    enabled: bool = True

    def get_typed_config(self):
        """Get the config as the appropriate typed model."""
        config_class = OPERATION_CONFIG_MAP.get(self.type)
        if config_class:
            return config_class(**self.config)
        return self.config


# ============================================================================
# API Request/Response Models
# ============================================================================


class SessionStartRequest(BaseModel):
    """Request to start a wrangling session."""

    source_table: str


class SessionStartResponse(BaseModel):
    """Response from starting a session."""

    session_id: str
    schema_: list[dict[str, Any]] = Field(serialization_alias="schema")
    row_count: int
    data: Optional[dict[str, Any]] = None
    engine: Literal["polars", "pandas"] = "polars"


class ExecuteRequest(BaseModel):
    """Request to execute operations."""

    operations: list[Operation]
    preview: bool = True
    limit: int = 1000


class ExecuteResponse(BaseModel):
    """Response from executing operations."""

    schema_: list[dict[str, Any]] = Field(serialization_alias="schema")
    row_count: int
    data: Optional[dict[str, Any]] = None
    applied: bool = False
    error: Optional[str] = None


class SaveRequest(BaseModel):
    """Request to save data to Iceberg."""

    target_table: str
    mode: Literal["overwrite", "append"] = "overwrite"


class SaveResponse(BaseModel):
    """Response from save operation."""

    success: bool
    rows_written: int
    error: Optional[str] = None


class CodeRequest(BaseModel):
    """Request for code generation."""

    operations: list[Operation]
    format: Literal["inline", "function"] = "inline"
    function_name: Optional[str] = "transform_data"


class CodeResponse(BaseModel):
    """Response with generated code."""

    code: str


class SessionState(BaseModel):
    """Current session state."""

    session_id: str
    source_table: str
    schema_: list[dict[str, Any]] = Field(serialization_alias="schema")
    row_count: int
    history_length: int
    can_undo: bool
    applied_operations: list[Operation]
    engine: Literal["polars", "pandas"] = "polars"


class PipelineRequest(BaseModel):
    """Stateless pipeline execution request."""

    source_table: str
    operations: list[Operation]
    limit: int = 1000


class PipelineResponse(BaseModel):
    """Stateless pipeline execution response."""

    schema_: list[dict[str, Any]] = Field(serialization_alias="schema")
    row_count: int
    data: dict[str, Any]
    code: str
    error: Optional[str] = None
