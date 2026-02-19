"""Pydantic models for the Health Monitor system."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


# =============================================================================
# Enums
# =============================================================================


class MonitorStatus(str, Enum):
    PASSING = "passing"
    FAILING = "failing"
    UNKNOWN = "unknown"
    PAUSED = "paused"


class MonitorEventResult(str, Enum):
    PASS = "pass"
    FAIL = "fail"


class HealActionStatus(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    SKIPPED = "skipped"


# =============================================================================
# Core Models
# =============================================================================


class HealthMonitor(BaseModel):
    id: int
    check_key: str
    display_name: str
    description: Optional[str] = None
    enabled: bool = True
    cron_expression: str = "*/5 * * * *"
    consecutive_failure_threshold: int = 3
    heal_cooldown_seconds: int = 300
    max_heals_per_hour: int = 5
    config_overrides: dict[str, Any] = Field(default_factory=dict)
    current_status: MonitorStatus = MonitorStatus.UNKNOWN
    last_run_at: Optional[datetime] = None
    last_heal_at: Optional[datetime] = None
    consecutive_failures: int = 0
    heal_count_this_hour: int = 0
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class HealthMonitorEvent(BaseModel):
    id: int
    monitor_id: int
    result: MonitorEventResult
    ran_at: datetime
    duration_ms: Optional[int] = None
    message: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict)
    pass_count: int = 1
    fail_count: int = 0


class HealLogEntry(BaseModel):
    id: int
    monitor_id: int
    attempted_at: datetime
    action: str
    status: HealActionStatus
    details: dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None


# =============================================================================
# Sparkline Models
# =============================================================================


class SparklineBar(BaseModel):
    bucket_start: datetime
    pass_count: int = 0
    fail_count: int = 0
    total_checks: int = 0
    status: str = "no_data"  # pass, fail, mixed, no_data


class MonitorWithSparkline(BaseModel):
    monitor: HealthMonitor
    sparkline: list[SparklineBar] = Field(default_factory=list)
    uptime_percentage: Optional[float] = None


# =============================================================================
# API Request/Response Models
# =============================================================================


class MonitorListResponse(BaseModel):
    monitors: list[MonitorWithSparkline]
    summary: dict[str, int] = Field(default_factory=dict)


class MonitorUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    cron_expression: Optional[str] = None
    consecutive_failure_threshold: Optional[int] = None
    heal_cooldown_seconds: Optional[int] = None
    max_heals_per_hour: Optional[int] = None
    config_overrides: Optional[dict[str, Any]] = None


class TriggerRunResponse(BaseModel):
    monitor_id: int
    check_key: str
    result: MonitorEventResult
    message: str
    duration_ms: Optional[int] = None
    pass_count: int = 1
    fail_count: int = 0
    details: dict[str, Any] = Field(default_factory=dict)


class HealLogResponse(BaseModel):
    entries: list[HealLogEntry]
    total_count: int
