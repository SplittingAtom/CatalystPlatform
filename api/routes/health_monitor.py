"""Health Monitor API routes.

Provides endpoints for listing monitors with sparklines, updating config,
triggering manual checks, and viewing heal audit logs.
"""

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.permissions import require_access
from models.auth import AccessLevel

from core.health_monitor_repository import get_health_monitor_repository
from models.health_monitor import (
    HealLogResponse,
    MonitorEventResult,
    MonitorListResponse,
    MonitorUpdateRequest,
    MonitorWithSparkline,
    SparklineBar,
    TriggerRunResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health-monitor", tags=["Health Monitor"])

# The auth middleware only establishes who is calling: every route names its guard.
READ = [Depends(require_access("configurations", AccessLevel.READER, log_first=True))]
WRITE = [Depends(require_access("configurations", AccessLevel.CONTRIBUTOR, log_first=True))]

SPARKLINE_HOURS = 48
SPARKLINE_BUCKET_MINUTES = 30
SPARKLINE_TOTAL_BARS = (SPARKLINE_HOURS * 60) // SPARKLINE_BUCKET_MINUTES  # 96


def _get_repo():
    repo = get_health_monitor_repository()
    if not repo:
        raise HTTPException(status_code=500, detail="Health monitor database not available")
    return repo


def _fill_sparkline(raw_bars: list[SparklineBar]) -> list[SparklineBar]:
    """Fill all 96 half-hour slots, inserting no_data for gaps."""
    now = datetime.now(timezone.utc)
    # Round current time down to nearest 30-min boundary
    current_bucket = now.replace(
        minute=(now.minute // SPARKLINE_BUCKET_MINUTES) * SPARKLINE_BUCKET_MINUTES,
        second=0,
        microsecond=0,
    )
    # End bucket is the current 30-min slot (inclusive)
    end_bucket = current_bucket
    start_bucket = end_bucket - timedelta(minutes=(SPARKLINE_TOTAL_BARS - 1) * SPARKLINE_BUCKET_MINUTES)

    # Index raw bars by bucket start
    bar_map: dict[str, SparklineBar] = {}
    for bar in raw_bars:
        key = bar.bucket_start.strftime("%Y-%m-%dT%H:%M")
        bar_map[key] = bar

    filled: list[SparklineBar] = []
    for i in range(SPARKLINE_TOTAL_BARS):
        bucket = start_bucket + timedelta(minutes=i * SPARKLINE_BUCKET_MINUTES)
        key = bucket.strftime("%Y-%m-%dT%H:%M")
        if key in bar_map:
            filled.append(bar_map[key])
        else:
            filled.append(
                SparklineBar(
                    bucket_start=bucket,
                    status="no_data",
                )
            )

    return filled


def _calc_uptime(sparkline: list[SparklineBar]) -> float | None:
    """Calculate uptime percentage from sparkline bars with data."""
    bars_with_data = [b for b in sparkline if b.status != "no_data"]
    if not bars_with_data:
        return None
    passing = sum(1 for b in bars_with_data if b.status == "pass")
    return round((passing / len(bars_with_data)) * 100, 2)


# ============================================================================
# Endpoints
# ============================================================================


@router.get("", response_model=MonitorListResponse, dependencies=READ)
def list_monitors():
    """List all monitors with 48-hour sparklines."""
    repo = _get_repo()
    monitors = repo.list_monitors()

    results: list[MonitorWithSparkline] = []
    counts = {"passing": 0, "failing": 0, "unknown": 0, "paused": 0}

    for mon in monitors:
        raw_bars = repo.get_sparkline(mon.id, hours=SPARKLINE_HOURS)
        sparkline = _fill_sparkline(raw_bars)
        uptime = _calc_uptime(sparkline)

        results.append(
            MonitorWithSparkline(
                monitor=mon,
                sparkline=sparkline,
                uptime_percentage=uptime,
            )
        )
        counts[mon.current_status.value] = counts.get(mon.current_status.value, 0) + 1

    return MonitorListResponse(monitors=results, summary=counts)


@router.get("/module-health", dependencies=READ)
def module_health():
    """Check health of the health monitor infrastructure."""
    repo = _get_repo()
    db_ok = repo.health_check()

    scheduler_running = False
    try:
        from core.health_monitor.scheduler import get_health_monitor_scheduler
        sched = get_health_monitor_scheduler()
        if sched:
            scheduler_running = sched.is_running()
    except Exception:
        pass

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "scheduler": {"running": scheduler_running},
    }


@router.get("/{monitor_id}", response_model=MonitorWithSparkline, dependencies=READ)
def get_monitor(monitor_id: int):
    """Get a single monitor with its sparkline."""
    repo = _get_repo()
    mon = repo.get_monitor_by_id(monitor_id)
    if not mon:
        raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")

    raw_bars = repo.get_sparkline(mon.id, hours=SPARKLINE_HOURS)
    sparkline = _fill_sparkline(raw_bars)
    uptime = _calc_uptime(sparkline)

    return MonitorWithSparkline(
        monitor=mon,
        sparkline=sparkline,
        uptime_percentage=uptime,
    )


@router.patch("/{monitor_id}", response_model=MonitorWithSparkline, dependencies=WRITE)
def update_monitor(monitor_id: int, request: MonitorUpdateRequest):
    """Update a monitor's configuration."""
    repo = _get_repo()
    updates = request.model_dump(exclude_none=True)
    updated = repo.update_monitor(monitor_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")

    # Reschedule if cron or enabled changed
    if "cron_expression" in updates or "enabled" in updates:
        try:
            from core.health_monitor.scheduler import get_health_monitor_scheduler
            sched = get_health_monitor_scheduler()
            if sched and sched.is_running():
                sched.reschedule_monitor(
                    updated.check_key,
                    updated.cron_expression,
                    updated.enabled,
                )
        except Exception as e:
            logger.warning(f"Failed to reschedule monitor: {e}")

    raw_bars = repo.get_sparkline(updated.id, hours=SPARKLINE_HOURS)
    sparkline = _fill_sparkline(raw_bars)
    uptime = _calc_uptime(sparkline)

    return MonitorWithSparkline(
        monitor=updated,
        sparkline=sparkline,
        uptime_percentage=uptime,
    )


@router.post("/{monitor_id}/trigger", response_model=TriggerRunResponse, dependencies=WRITE)
def trigger_monitor(monitor_id: int):
    """Manually trigger a health check run."""
    repo = _get_repo()
    mon = repo.get_monitor_by_id(monitor_id)
    if not mon:
        raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")

    from core.health_monitor.runner import HealthMonitorRunner

    runner = HealthMonitorRunner()
    result = runner.run_monitor(mon.check_key)

    if "error" in result:
        raise HTTPException(status_code=500, detail=result["error"])

    return TriggerRunResponse(
        monitor_id=result.get("monitor_id", monitor_id),
        check_key=result.get("check_key", mon.check_key),
        result=MonitorEventResult(result.get("result", "fail")),
        message=result.get("message", ""),
        duration_ms=result.get("duration_ms"),
        pass_count=result.get("pass_count", 1),
        fail_count=result.get("fail_count", 0),
        details=result.get("details", {}),
    )


@router.get("/{monitor_id}/heal-log", response_model=HealLogResponse, dependencies=READ)
def get_heal_log(
    monitor_id: int,
    limit: int = Query(20, ge=1, le=100),
):
    """Get the heal audit trail for a monitor."""
    repo = _get_repo()
    mon = repo.get_monitor_by_id(monitor_id)
    if not mon:
        raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")

    entries, total = repo.get_heal_log(monitor_id, limit=limit)
    return HealLogResponse(entries=entries, total_count=total)
