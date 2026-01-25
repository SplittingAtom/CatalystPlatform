"""Pydantic models for Functions module."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ============================================================================
# Enums
# ============================================================================


class FunctionStatus(str, Enum):
    """Function status levels."""

    ENABLED = "enabled"
    DISABLED = "disabled"
    ERROR = "error"


class FunctionVisibility(str, Enum):
    """Function visibility levels."""

    PRIVATE = "private"
    GROUP = "group"
    PUBLIC = "public"


class ParameterType(str, Enum):
    """Supported parameter types for function parameters."""

    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    LIST = "list"
    DICT = "dict"


class ChangeType(str, Enum):
    """Types of changes for version history."""

    CREATE = "create"
    UPDATE = "update"
    RESTORE = "restore"


# ============================================================================
# Parameter Models
# ============================================================================


class FunctionParameter(BaseModel):
    """Definition of a function parameter."""

    name: str = Field(..., pattern=r"^[a-z][a-z0-9_]*$", description="Parameter name")
    type: ParameterType = Field(default=ParameterType.STRING, description="Parameter type")
    required: bool = Field(default=True, description="Whether the parameter is required")
    default: Optional[Any] = Field(default=None, description="Default value if not provided")
    description: Optional[str] = Field(default=None, description="Parameter description")


# ============================================================================
# Group Access Models
# ============================================================================


class FunctionGroupAccess(BaseModel):
    """Response model for function group access."""

    group_id: UUID
    group_name: str
    granted_at: datetime
    granted_by: Optional[UUID] = None

    class Config:
        from_attributes = True


# ============================================================================
# Version Models
# ============================================================================


class FunctionVersion(BaseModel):
    """Response model for function version history."""

    id: UUID
    function_id: UUID
    version: int
    code: str
    parameters: list[FunctionParameter]
    change_type: ChangeType
    changed_by: Optional[UUID]
    changed_by_name: Optional[str] = None
    changed_at: datetime
    change_reason: Optional[str]

    class Config:
        from_attributes = True


# ============================================================================
# Execution Models
# ============================================================================


class FunctionExecution(BaseModel):
    """Response model for function execution history."""

    id: UUID
    function_id: UUID
    executed_by: Optional[UUID]
    executed_by_name: Optional[str] = None
    parameters: Optional[dict[str, Any]]
    result_type: Optional[str]
    result_preview: Optional[str]
    row_count: Optional[int]
    execution_time_ms: Optional[int]
    error_message: Optional[str]
    executed_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Request Models
# ============================================================================


class FunctionCreate(BaseModel):
    """Request model for creating a function."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="Function name (lowercase, alphanumeric, underscores)",
    )
    description: Optional[str] = Field(default=None, description="Function description")
    code: str = Field(..., min_length=1, description="Python function code")
    parameters: list[FunctionParameter] = Field(
        default_factory=list, description="Function parameters"
    )
    return_type: str = Field(default="any", description="Return type: value, dataframe, any")
    visibility: FunctionVisibility = Field(
        default=FunctionVisibility.PRIVATE, description="Visibility level"
    )
    group_ids: Optional[list[UUID]] = Field(
        default=None, description="Group IDs for group visibility"
    )

    @field_validator("code")
    @classmethod
    def validate_code_size(cls, v: str) -> str:
        """Validate code size (max 100KB)."""
        if len(v.encode("utf-8")) > 100 * 1024:
            raise ValueError("Code exceeds 100KB limit")
        return v

    @field_validator("return_type")
    @classmethod
    def validate_return_type(cls, v: str) -> str:
        """Validate return type."""
        valid_types = {"value", "dataframe", "any"}
        if v not in valid_types:
            raise ValueError(f"return_type must be one of: {', '.join(valid_types)}")
        return v

    @field_validator("parameters")
    @classmethod
    def validate_parameters(cls, v: list[FunctionParameter]) -> list[FunctionParameter]:
        """Validate parameters list."""
        if len(v) > 20:
            raise ValueError("Maximum 20 parameters per function")
        # Check for duplicate names
        names = [p.name for p in v]
        if len(names) != len(set(names)):
            raise ValueError("Parameter names must be unique")
        return v

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]]) -> Optional[list[UUID]]:
        """Validate group_ids."""
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per function")
        return v


class FunctionUpdate(BaseModel):
    """Request model for updating a function."""

    name: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="Function name",
    )
    description: Optional[str] = Field(default=None, description="Function description")
    code: Optional[str] = Field(default=None, description="Python function code")
    parameters: Optional[list[FunctionParameter]] = Field(
        default=None, description="Function parameters"
    )
    return_type: Optional[str] = Field(default=None, description="Return type")
    status: Optional[FunctionStatus] = Field(default=None, description="Function status")
    visibility: Optional[FunctionVisibility] = Field(default=None, description="Visibility level")
    group_ids: Optional[list[UUID]] = Field(
        default=None, description="Replace all group access"
    )
    change_reason: Optional[str] = Field(default=None, description="Reason for the change")

    @field_validator("code")
    @classmethod
    def validate_code_size(cls, v: Optional[str]) -> Optional[str]:
        """Validate code size (max 100KB)."""
        if v is not None and len(v.encode("utf-8")) > 100 * 1024:
            raise ValueError("Code exceeds 100KB limit")
        return v

    @field_validator("return_type")
    @classmethod
    def validate_return_type(cls, v: Optional[str]) -> Optional[str]:
        """Validate return type."""
        if v is not None:
            valid_types = {"value", "dataframe", "any"}
            if v not in valid_types:
                raise ValueError(f"return_type must be one of: {', '.join(valid_types)}")
        return v

    @field_validator("parameters")
    @classmethod
    def validate_parameters(
        cls, v: Optional[list[FunctionParameter]]
    ) -> Optional[list[FunctionParameter]]:
        """Validate parameters list."""
        if v is None:
            return v
        if len(v) > 20:
            raise ValueError("Maximum 20 parameters per function")
        names = [p.name for p in v]
        if len(names) != len(set(names)):
            raise ValueError("Parameter names must be unique")
        return v

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]]) -> Optional[list[UUID]]:
        """Validate group_ids."""
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per function")
        return v


class FunctionInvokeRequest(BaseModel):
    """Request model for invoking a function."""

    parameters: dict[str, Any] = Field(
        default_factory=dict, description="Function parameters as key-value pairs"
    )


class FunctionValidateRequest(BaseModel):
    """Request model for validating function code."""

    code: str = Field(..., description="Python code to validate")


# ============================================================================
# Response Models
# ============================================================================


class FunctionSummary(BaseModel):
    """Summary model for function list views."""

    id: UUID
    name: str
    description: Optional[str]
    status: FunctionStatus
    visibility: FunctionVisibility
    parameter_count: int
    return_type: str
    owner_id: Optional[UUID]
    owner_name: Optional[str] = None
    version: int
    execution_count: int
    last_executed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class Function(BaseModel):
    """Full response model for a function."""

    id: UUID
    name: str
    description: Optional[str]
    code: str
    parameters: list[FunctionParameter]
    return_type: str
    status: FunctionStatus
    visibility: FunctionVisibility
    groups: list[FunctionGroupAccess] = []
    owner_id: Optional[UUID]
    owner_name: Optional[str] = None
    version: int
    execution_count: int
    last_executed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class FunctionInvokeResponse(BaseModel):
    """Response model for function invocation."""

    success: bool
    result_type: str  # 'value', 'dataframe', 'error'
    data: Optional[Any] = None  # scalar value or columnar format for dataframes
    schema_: Optional[list[dict[str, str]]] = Field(
        default=None, serialization_alias="schema", description="Schema for dataframe results"
    )
    row_count: Optional[int] = None
    execution_time_ms: int
    error: Optional[str] = None


class FunctionValidateResponse(BaseModel):
    """Response model for code validation."""

    valid: bool
    error: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)


# ============================================================================
# List/Filter Models
# ============================================================================


class FunctionListFilters(BaseModel):
    """Filters for listing functions."""

    scope: str = Field(default="my", description="Scope: my, group, public, all")
    status: Optional[FunctionStatus] = Field(default=None, description="Filter by status")
    search: Optional[str] = Field(default=None, description="Search in name, description, code")
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=100, description="Results per page")
    sort_by: str = Field(default="updated", description="Sort by: updated, created, name, executions")
    sort_order: str = Field(default="desc", description="Sort order: asc, desc")


class FunctionListResponse(BaseModel):
    """Response model for listing functions."""

    functions: list[FunctionSummary]
    total: int
    page: int
    limit: int
    has_more: bool


# ============================================================================
# Playground Models
# ============================================================================


class PlaygroundExecuteRequest(BaseModel):
    """Request model for executing playground code."""

    code: str = Field(..., min_length=1, description="Python function code to execute")
    parameters: dict[str, Any] = Field(
        default_factory=dict, description="Function parameters as key-value pairs"
    )

    @field_validator("code")
    @classmethod
    def validate_code_size(cls, v: str) -> str:
        """Validate code size (max 100KB)."""
        if len(v.encode("utf-8")) > 100 * 1024:
            raise ValueError("Code exceeds 100KB limit")
        return v


class PlaygroundParameter(BaseModel):
    """Parsed parameter from function signature."""

    name: str = Field(..., description="Parameter name")
    type: str = Field(default="any", description="Parameter type hint")
    required: bool = Field(default=True, description="Whether parameter is required")
    default: Optional[Any] = Field(default=None, description="Default value if any")


class PlaygroundParseRequest(BaseModel):
    """Request model for parsing playground code."""

    code: str = Field(..., min_length=1, description="Python function code to parse")


class PlaygroundParseResponse(BaseModel):
    """Response model for parsed function signature."""

    function_name: Optional[str] = Field(
        default=None, description="Extracted function name"
    )
    parameters: list[PlaygroundParameter] = Field(
        default_factory=list, description="Extracted parameters"
    )
    docstring: Optional[str] = Field(default=None, description="Function docstring")
    valid: bool = Field(default=True, description="Whether code is valid")
    error: Optional[str] = Field(default=None, description="Parse error if any")
