#!/usr/bin/env python3
"""Scheduler worker for processing queued jobs.

This script runs as a background worker to process jobs from the scheduler queue.
Workers register themselves with a pool on startup and send periodic heartbeats.

Usage:
    # Run worker in default pool
    python -m core.scheduler.worker

    # Run worker in specific pool
    python -m core.scheduler.worker --pool heavy-jobs

    # Run with custom settings
    SCHEDULER_WORKER_THREADS=5 python -m core.scheduler.worker --pool fast-jobs
"""

import argparse
import logging
import os
import signal
import socket
import sys
import threading
import time
from typing import Optional

from config.settings import get_app_db_uri, get_scheduler_config

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


class SchedulerWorker:
    """Worker for processing scheduled jobs with registration and heartbeats."""

    def __init__(
        self,
        pool_name: str = "Default",
        poll_interval: float = 1.0,
        heartbeat_interval: float = 30.0,
        batch_size: int = 1,
        worker_id: Optional[str] = None,
    ):
        """Initialize the worker.

        Args:
            pool_name: Name of the worker pool to join
            poll_interval: Seconds between queue polls when idle
            heartbeat_interval: Seconds between heartbeat updates
            batch_size: Number of messages to process per poll
            worker_id: Optional custom worker ID (auto-generated if not provided)
        """
        self.pool_name = pool_name
        self.poll_interval = poll_interval
        self.heartbeat_interval = heartbeat_interval
        self.batch_size = batch_size
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}"
        self.hostname = socket.gethostname()
        self.pid = os.getpid()

        self._running = False
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._jobs_processed = 0
        self._jobs_failed = 0
        self._current_job_id: Optional[str] = None
        self._repo = None
        self._queue_name: Optional[str] = None

    def _get_repository(self):
        """Get or create the scheduler repository."""
        if self._repo is None:
            from core.scheduler_repository import SchedulerRepository

            connection_string = get_app_db_uri()
            if not connection_string:
                raise RuntimeError("Database connection string not configured")
            self._repo = SchedulerRepository(connection_string)
        return self._repo

    def _register(self) -> bool:
        """Register this worker with the pool."""
        try:
            from models.scheduler import WorkerRegistration

            repo = self._get_repository()
            registration = WorkerRegistration(
                pool_name=self.pool_name,
                worker_id=self.worker_id,
                hostname=self.hostname,
                pid=self.pid,
                metadata={
                    "python_version": sys.version,
                    "poll_interval": self.poll_interval,
                    "batch_size": self.batch_size,
                },
            )
            worker = repo.register_worker(registration)
            logger.info(f"Registered worker {self.worker_id} in pool '{self.pool_name}'")

            # Get the queue name for this pool
            pool = repo.get_worker_pool_by_name(self.pool_name)
            if pool:
                self._queue_name = pool.queue_name
                logger.info(f"Worker will process queue: {self._queue_name}")
            return True

        except Exception as e:
            logger.error(f"Failed to register worker: {e}")
            return False

    def _deregister(self) -> None:
        """Deregister this worker from the pool."""
        try:
            repo = self._get_repository()
            repo.deregister_worker(self.worker_id, self.pool_name)
            logger.info(f"Deregistered worker {self.worker_id}")
        except Exception as e:
            logger.error(f"Failed to deregister worker: {e}")

    def _send_heartbeat(self) -> None:
        """Send a heartbeat update."""
        try:
            from models.scheduler import WorkerHeartbeat, WorkerStatus

            repo = self._get_repository()
            status = WorkerStatus.BUSY if self._current_job_id else WorkerStatus.IDLE
            heartbeat = WorkerHeartbeat(
                status=status,
                current_job_id=self._current_job_id,
                jobs_processed=self._jobs_processed,
                jobs_failed=self._jobs_failed,
            )
            repo.worker_heartbeat(self.worker_id, self.pool_name, heartbeat)
            logger.debug(f"Heartbeat sent: status={status}, jobs_processed={self._jobs_processed}")
        except Exception as e:
            logger.warning(f"Failed to send heartbeat: {e}")

    def _heartbeat_loop(self) -> None:
        """Background thread for sending heartbeats."""
        while self._running:
            self._send_heartbeat()
            time.sleep(self.heartbeat_interval)

    def start(self) -> None:
        """Start processing jobs."""
        from core.scheduler.broker import init_broker
        from core.scheduler.tasks import process_queue

        logger.info(f"Starting scheduler worker (pool: {self.pool_name}, id: {self.worker_id})")

        # Register with pool
        if not self._register():
            logger.error("Worker registration failed, exiting")
            return

        # Initialize broker
        broker = init_broker()
        queue_name = self._queue_name or "scheduler"

        self._running = True

        # Start heartbeat thread
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._heartbeat_thread.start()

        idle_count = 0

        try:
            while self._running:
                try:
                    results = process_queue(queue_name, self.batch_size)

                    if results:
                        idle_count = 0
                        for result in results:
                            job_id = result.get("job_id")
                            self._current_job_id = job_id

                            if result.get("success"):
                                self._jobs_processed += 1
                                logger.info(
                                    f"Job {job_id} completed successfully "
                                    f"(duration: {result.get('duration_ms', 0)}ms)"
                                )
                            else:
                                self._jobs_failed += 1
                                logger.warning(
                                    f"Job {job_id} failed: {result.get('error')}"
                                )

                            self._current_job_id = None
                    else:
                        # No messages, wait before polling again
                        idle_count += 1
                        if idle_count % 60 == 0:  # Log every minute when idle
                            logger.info(
                                f"Worker idle (processed: {self._jobs_processed}, "
                                f"failed: {self._jobs_failed})"
                            )
                        time.sleep(self.poll_interval)

                except KeyboardInterrupt:
                    logger.info("Worker interrupted, shutting down...")
                    self._running = False
                except Exception as e:
                    logger.exception(f"Error processing queue: {e}")
                    time.sleep(self.poll_interval * 5)  # Back off on errors

        finally:
            # Deregister on shutdown
            self._deregister()

        logger.info(
            f"Worker stopped (processed: {self._jobs_processed}, failed: {self._jobs_failed})"
        )

    def stop(self) -> None:
        """Stop the worker gracefully."""
        logger.info("Stop signal received")
        self._running = False


def main():
    """Main entry point for the worker."""
    parser = argparse.ArgumentParser(description="Catalyst Scheduler Worker")
    parser.add_argument(
        "--pool",
        default="Default",
        help="Worker pool name to join (default: Default)",
    )
    parser.add_argument(
        "--worker-id",
        default=None,
        help="Custom worker ID (auto-generated if not specified)",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=1.0,
        help="Seconds between polls when idle (default: 1.0)",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=30.0,
        help="Seconds between heartbeat updates (default: 30.0)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1,
        help="Messages to process per poll (default: 1)",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging level (default: INFO)",
    )

    args = parser.parse_args()

    # Set log level
    logging.getLogger().setLevel(getattr(logging, args.log_level))

    # Create and start worker
    worker = SchedulerWorker(
        pool_name=args.pool,
        worker_id=args.worker_id,
        poll_interval=args.poll_interval,
        heartbeat_interval=args.heartbeat_interval,
        batch_size=args.batch_size,
    )

    # Handle shutdown signals
    def signal_handler(signum, frame):
        worker.stop()

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    # Start worker
    worker.start()


if __name__ == "__main__":
    main()
