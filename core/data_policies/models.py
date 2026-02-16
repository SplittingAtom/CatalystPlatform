"""Pydantic models for Shield data policy evaluation."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class TableRef(BaseModel):
    """Reference to an Iceberg table."""

    catalog: str
    namespace: str
    table: str

    @classmethod
    def from_identifier(cls, identifier: str) -> "TableRef":
        """Parse 'catalog.namespace.table' into a TableRef."""
        parts = identifier.split(".")
        if len(parts) != 3:
            raise ValueError(
                f"Invalid table identifier: {identifier}. "
                "Expected format: catalog.namespace.table"
            )
        return cls(catalog=parts[0], namespace=parts[1], table=parts[2])


class EvalRequest(BaseModel):
    """Request to evaluate data policies for table access."""

    user_id: str
    user_groups: list[str] = Field(default_factory=list)
    is_super_admin: bool = False
    tables: list[TableRef]
    user_email: str = ""
    user_group_names: list[str] = Field(default_factory=list)


class EvalResult(BaseModel):
    """Evaluation result for a single table."""

    table: str
    allowed: bool
    matched_policy: Optional[str] = None
    denial_reason: Optional[str] = None


class MaskingDirective(BaseModel):
    """Describes how to mask a specific column in query results."""

    table: str
    column: str
    function: str  # redact, hash, nullify, partial
    config: dict[str, Any] = Field(default_factory=dict)
    matched_policy: str


class RowFilterDirective(BaseModel):
    """Describes a row-level filter to apply before query execution."""

    table: str
    expression: str
    matched_policy: str


class EvalResponse(BaseModel):
    """Response from Shield policy evaluation."""

    results: list[EvalResult]
    masking: list[MaskingDirective] = Field(default_factory=list)
    row_filters: list[RowFilterDirective] = Field(default_factory=list)


class PolicyPrincipal(BaseModel):
    """Principal (user or group) assigned to a policy."""

    id: int
    policy_id: str
    group_id: Optional[str] = None
    user_id: Optional[str] = None


class DataPolicy(BaseModel):
    """Data access policy definition."""

    id: str
    name: str
    description: Optional[str] = None
    policy_type: str = "access"
    catalog_pattern: str = "*"
    namespace_pattern: str = "*"
    table_pattern: str = "*"
    effect: str = "deny"
    priority: int = 0
    is_enabled: bool = True
    principals: list[PolicyPrincipal] = Field(default_factory=list)
    masking_columns: list[str] = Field(default_factory=list)
    masking_function: Optional[str] = None
    masking_config: dict[str, Any] = Field(default_factory=dict)
    filter_expression: Optional[str] = None
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PolicyCreate(BaseModel):
    """Request to create a new data policy."""

    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    policy_type: str = "access"
    catalog_pattern: str = Field(default="*", max_length=255)
    namespace_pattern: str = Field(default="*", max_length=255)
    table_pattern: str = Field(default="*", max_length=255)
    effect: str = "deny"
    priority: int = Field(default=0, ge=0, le=1000000)
    is_enabled: bool = True
    group_ids: list[str] = Field(default_factory=list)
    user_ids: list[str] = Field(default_factory=list)
    masking_columns: list[str] = Field(default_factory=list)
    masking_function: Optional[str] = None
    masking_config: dict[str, Any] = Field(default_factory=dict)
    filter_expression: Optional[str] = None

    @model_validator(mode="after")
    def validate_policy_fields(self) -> "PolicyCreate":
        if self.policy_type == "row_filter":
            if not self.filter_expression or not self.filter_expression.strip():
                raise ValueError("filter_expression required for row_filter policies")
            if len(self.filter_expression) > 4000:
                raise ValueError("filter_expression exceeds maximum length (4000)")
            self.effect = "allow"
            if self.masking_columns:
                raise ValueError("masking_columns not allowed for row_filter policies")
            if self.masking_function:
                raise ValueError("masking_function not allowed for row_filter policies")
        elif self.policy_type == "masking":
            if not self.masking_columns:
                raise ValueError("masking_columns required for masking policies")
            if len(self.masking_columns) > 100:
                raise ValueError("too many masking columns (max 100)")
            valid = {"redact", "hash", "nullify", "partial"}
            if self.masking_function not in valid:
                raise ValueError(
                    f"masking_function must be one of: {', '.join(sorted(valid))}"
                )
            self.effect = "allow"
            if self.filter_expression:
                raise ValueError("filter_expression not allowed for masking policies")
        else:
            # Access policies should not have masking or filter fields.
            if self.masking_columns:
                raise ValueError("masking_columns not allowed for access policies")
            if self.masking_function:
                raise ValueError("masking_function not allowed for access policies")
            if self.filter_expression:
                raise ValueError("filter_expression not allowed for access policies")
        return self


class PolicyUpdate(BaseModel):
    """Request to update an existing data policy."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    catalog_pattern: Optional[str] = None
    namespace_pattern: Optional[str] = None
    table_pattern: Optional[str] = None
    effect: Optional[str] = None
    priority: Optional[int] = None
    is_enabled: Optional[bool] = None
    group_ids: Optional[list[str]] = None
    user_ids: Optional[list[str]] = None
    masking_columns: Optional[list[str]] = None
    masking_function: Optional[str] = None
    masking_config: Optional[dict[str, Any]] = None
    filter_expression: Optional[str] = None


class AuditEntry(BaseModel):
    """Policy audit log entry."""

    id: int
    policy_id: Optional[str] = None
    policy_name: Optional[str] = None
    user_id: str
    user_email: Optional[str] = None
    table_identifier: Optional[str] = None
    effect: str
    reason: Optional[str] = None
    ip_address: Optional[str] = None
    evaluated_at: datetime


class AuditLogResponse(BaseModel):
    """Response for audit log queries."""

    entries: list[AuditEntry]
    total: int
    limit: int
    offset: int
