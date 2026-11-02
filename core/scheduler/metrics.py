"""Prometheus metrics for the scheduler module."""

from prometheus_client import Counter, Gauge, Histogram

# Jobs queued by the cron poller
SCHEDULER_JOBS_QUEUED = Counter(
    "catalyst_scheduler_jobs_queued_total",
    "Jobs queued by the cron poller",
)

# Completed executions by status
SCHEDULER_JOBS_COMPLETED = Counter(
    "catalyst_scheduler_jobs_completed_total",
    "Completed job executions",
    ["status"],
)

# Skipped jobs (active execution already exists)
SCHEDULER_JOBS_SKIPPED = Counter(
    "catalyst_scheduler_jobs_skipped_total",
    "Jobs skipped because an active execution exists",
)

# Queue depth (pending messages)
SCHEDULER_QUEUE_DEPTH = Gauge(
    "catalyst_scheduler_queue_depth",
    "Number of pending messages in the scheduler queue",
    multiprocess_mode="mostrecent",
)

# Job execution duration
SCHEDULER_JOB_DURATION = Histogram(
    "catalyst_scheduler_job_duration_seconds",
    "Job execution duration in seconds",
    buckets=[1, 5, 10, 30, 60, 120, 300, 600, 1800, 3600],
)

# Poll cycle duration
SCHEDULER_POLL_DURATION = Histogram(
    "catalyst_scheduler_poll_duration_seconds",
    "Cron poll cycle duration in seconds",
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0],
)
