"""Workload dispatcher for routing jobs to remote reactors."""

import logging
import os
from typing import Any, Optional
from uuid import UUID

import httpx

from config.settings import get_app_db_uri
from core import event_types
from core.event_publishers import publish_workload_event
from core.reactor_endpoint import ReactorEndpointError, validate_reactor_endpoint
from core.reactor_repository import ReactorRepository
from models.reactor import (
    Reactor,
    Workload,
    WorkloadCreate,
    WorkloadDispatch,
    WorkloadInput,
    WorkloadOutput,
    WorkloadPriority,
    WorkloadStatus,
)

logger = logging.getLogger(__name__)


class NoReactorAvailableError(Exception):
    """Raised when no reactor is available for dispatch."""



class DispatchError(Exception):
    """Raised when workload dispatch fails."""



def _get_default_callback_url() -> str:
    """Get the default callback URL based on PLATFORM_URL."""
    platform_url = os.getenv("PLATFORM_URL", "localhost")
    return f"http://{platform_url}:8000"


class WorkloadDispatcher:
    """Dispatches workloads to available reactors."""

    def __init__(
        self,
        repository: Optional[ReactorRepository] = None,
        callback_base_url: Optional[str] = None,
    ):
        """Initialize the dispatcher.

        Args:
            repository: Optional reactor repository. Creates one if not provided.
            callback_base_url: Base URL for reactor callbacks. Defaults to PLATFORM_URL:8000.
        """
        self._repo = repository
        self._callback_base_url = (callback_base_url or _get_default_callback_url()).rstrip("/")
        self._http_client: Optional[httpx.AsyncClient] = None

    def _get_repository(self) -> ReactorRepository:
        """Get or create the reactor repository."""
        if self._repo is None:
            connection_string = get_app_db_uri()
            if not connection_string:
                raise RuntimeError("Database connection string not configured")
            self._repo = ReactorRepository(connection_string)
        return self._repo

    async def _get_http_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client for reactor communication."""
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=30.0)
        return self._http_client

    async def close(self):
        """Close the HTTP client."""
        if self._http_client:
            await self._http_client.aclose()
            self._http_client = None

    def create_workload(
        self,
        job_type: str,
        input_spec: dict[str, Any],
        operations: list[dict[str, Any]],
        output_spec: Optional[dict[str, Any]] = None,
        priority: str = "normal",
        timeout_seconds: int = 3600,
        max_retries: int = 3,
        execution_id: Optional[UUID] = None,
    ) -> Workload:
        """Create a new workload for dispatch.

        Args:
            job_type: Type of job (query, pipeline, ingestion, script)
            input_spec: Input specification
            operations: List of operations to perform
            output_spec: Output specification
            priority: Priority level (low, normal, high, critical)
            timeout_seconds: Timeout in seconds
            max_retries: Maximum retry attempts
            execution_id: Optional linked job execution ID

        Returns:
            Created workload
        """
        repo = self._get_repository()

        workload_create = WorkloadCreate(
            job_type=job_type,
            priority=WorkloadPriority(priority),
            input=WorkloadInput(**input_spec),
            operations=operations,
            output=WorkloadOutput(**(output_spec or {})),
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )

        return repo.create_workload(workload_create, execution_id)

    def select_reactor(
        self,
        workload: Workload,
        exclude_reactor_ids: Optional[list[str]] = None,
    ) -> Optional[Reactor]:
        """Select the best reactor for a workload.

        Selection criteria:
        1. Must be healthy (active status, recent heartbeat)
        2. Must have available capacity
        3. Must support the job type
        4. Prefer reactors with lower current load
        5. Exclude specified reactors (for retries)

        Args:
            workload: Workload to dispatch
            exclude_reactor_ids: Reactor IDs to exclude (e.g., failed attempts)

        Returns:
            Selected reactor or None if none available
        """
        repo = self._get_repository()
        exclude_reactor_ids = exclude_reactor_ids or []

        # Get all healthy reactors
        reactors = repo.get_healthy_reactors()

        # Filter by capability and exclusions
        capable_reactors = []
        for reactor in reactors:
            # Skip excluded reactors
            if reactor.reactor_id in exclude_reactor_ids:
                continue

            # Check if reactor supports this job type
            capabilities = reactor.capabilities or {}
            supported_types = capabilities.get("job_types", ["query", "pipeline", "ingestion", "script"])
            if workload.job_type not in supported_types:
                continue

            # Check capacity
            max_jobs = capabilities.get("max_concurrent_jobs", 4)
            if reactor.current_jobs >= max_jobs:
                continue

            capable_reactors.append(reactor)

        if not capable_reactors:
            return None

        # Sort by load (lowest first) - prefer least loaded reactors
        capable_reactors.sort(
            key=lambda r: r.current_jobs / max(r.capabilities.get("max_concurrent_jobs", 4), 1)
        )

        return capable_reactors[0]

    async def dispatch(
        self,
        workload: Workload,
        reactor: Optional[Reactor] = None,
        exclude_reactor_ids: Optional[list[str]] = None,
    ) -> Workload:
        """Dispatch a workload to a reactor.

        Args:
            workload: Workload to dispatch
            reactor: Optional specific reactor to use
            exclude_reactor_ids: Reactor IDs to exclude from selection

        Returns:
            Updated workload with dispatch information

        Raises:
            NoReactorAvailableError: If no reactor is available
            DispatchError: If dispatch to reactor fails
        """
        repo = self._get_repository()

        # Select reactor if not specified
        if reactor is None:
            reactor = self.select_reactor(workload, exclude_reactor_ids)
            if reactor is None:
                publish_workload_event(
                    event_types.WORKLOAD_DISPATCH_FAILED,
                    workload_id=workload.workload_id,
                    job_type=workload.job_type,
                    error=f"No healthy reactor available for {workload.job_type} workload",
                )
                raise NoReactorAvailableError(
                    f"No healthy reactor available for {workload.job_type} workload"
                )

        logger.info(
            f"Dispatching workload {workload.workload_id} to reactor {reactor.name} ({reactor.reactor_id})"
        )

        # Build dispatch payload
        dispatch_payload = WorkloadDispatch(
            workload_id=workload.workload_id,
            execution_id=str(workload.execution_id) if workload.execution_id else None,
            job_type=workload.job_type,
            priority=workload.priority,
            timeout_seconds=workload.max_retries * 3600,  # TODO: get from workload
            input=workload.input,
            operations=workload.operations,
            output=workload.output,
            callback_url=f"{self._callback_base_url}/reactors/callback",
            api_token=reactor.api_token or "",
        )

        try:
            validate_reactor_endpoint(reactor.endpoint)
        except ReactorEndpointError as e:
            raise DispatchError(f"Reactor endpoint refused: {e}")

        # Send to reactor
        client = await self._get_http_client()
        try:
            response = await client.post(
                f"{reactor.endpoint}/workloads",
                json=dispatch_payload.model_dump(),
                timeout=30.0,
            )
            response.raise_for_status()

            # Parse response
            result = response.json()
            if not result.get("accepted"):
                raise DispatchError(f"Reactor rejected workload: {result.get('error', 'Unknown error')}")

            # Update workload status in database
            updated = repo.dispatch_workload(
                workload.workload_id,
                reactor.id,
                timeout_seconds=dispatch_payload.timeout_seconds,
            )

            if updated is None:
                raise DispatchError(f"Failed to update workload status after dispatch")

            logger.info(f"Successfully dispatched workload {workload.workload_id} to {reactor.name}")
            publish_workload_event(
                event_types.WORKLOAD_DISPATCHED,
                workload_id=workload.workload_id,
                job_type=workload.job_type,
                reactor_id=reactor.reactor_id,
                reactor_name=reactor.name,
            )
            return updated

        except httpx.HTTPStatusError as e:
            logger.error(f"Reactor {reactor.name} returned error: {e.response.status_code}")
            publish_workload_event(
                event_types.WORKLOAD_DISPATCH_FAILED,
                workload_id=workload.workload_id,
                job_type=workload.job_type,
                reactor_id=reactor.reactor_id,
                reactor_name=reactor.name,
                error=f"Reactor returned HTTP {e.response.status_code}",
            )
            raise DispatchError(f"Reactor returned HTTP {e.response.status_code}")
        except httpx.RequestError as e:
            logger.error(f"Failed to connect to reactor {reactor.name}: {e}")
            publish_workload_event(
                event_types.WORKLOAD_DISPATCH_FAILED,
                workload_id=workload.workload_id,
                job_type=workload.job_type,
                reactor_id=reactor.reactor_id,
                reactor_name=reactor.name,
                error=f"Failed to connect to reactor: {e}",
            )
            raise DispatchError(f"Failed to connect to reactor: {e}")
        except DispatchError as e:
            publish_workload_event(
                event_types.WORKLOAD_DISPATCH_FAILED,
                workload_id=workload.workload_id,
                job_type=workload.job_type,
                reactor_id=reactor.reactor_id,
                reactor_name=reactor.name,
                error=str(e),
            )
            raise

    async def dispatch_pending(self, max_dispatches: int = 10) -> list[Workload]:
        """Dispatch pending workloads to available reactors.

        Args:
            max_dispatches: Maximum number of workloads to dispatch

        Returns:
            List of successfully dispatched workloads
        """
        repo = self._get_repository()
        pending = repo.get_pending_workloads(limit=max_dispatches)

        dispatched = []
        for workload in pending:
            try:
                result = await self.dispatch(workload)
                dispatched.append(result)
            except NoReactorAvailableError:
                logger.warning(f"No reactor available for workload {workload.workload_id}")
                break  # Stop if no reactors available
            except DispatchError as e:
                logger.error(f"Failed to dispatch workload {workload.workload_id}: {e}")
                continue

        return dispatched

    def check_timeouts(self) -> int:
        """Check for and handle timed-out workloads.

        Returns:
            Number of workloads marked as timed out
        """
        repo = self._get_repository()
        timed_out = repo.get_timed_out_workloads()

        count = 0
        for workload in timed_out:
            if repo.timeout_workload(workload.workload_id):
                count += 1
                logger.warning(
                    f"Workload {workload.workload_id} timed out on reactor {workload.reactor_id}"
                )

                # Check if reactor should be marked unhealthy
                if workload.reactor_id:
                    reactor = repo.get_reactor_by_uuid(workload.reactor_id)
                    if reactor and reactor.consecutive_failures >= 3:
                        repo.update_reactor(
                            reactor.reactor_id,
                            {"status": "unhealthy"},
                        )
                        logger.warning(f"Marked reactor {reactor.name} as unhealthy")

        return count

    async def retry_failed(self, max_retries: int = 10) -> list[Workload]:
        """Retry failed workloads that haven't exceeded max retries.

        Args:
            max_retries: Maximum workloads to retry

        Returns:
            List of workloads queued for retry
        """
        repo = self._get_repository()

        # Get failed workloads that can be retried
        # This is done through retry_workload which checks retry_count < max_retries
        retried = []

        # Get recent failed workloads
        failed = repo.list_workloads(
            filters={"status": WorkloadStatus.FAILED, "limit": max_retries}
        )

        for workload_summary in failed.workloads:
            workload = repo.get_workload(workload_summary.workload_id)
            if workload and workload.retry_count < workload.max_retries:
                retried_workload = repo.retry_workload(workload.workload_id)
                if retried_workload:
                    retried.append(retried_workload)
                    logger.info(
                        f"Queued workload {workload.workload_id} for retry "
                        f"(attempt {retried_workload.retry_count + 1}/{retried_workload.max_retries})"
                    )

        return retried


# Singleton dispatcher instance
_dispatcher: Optional[WorkloadDispatcher] = None


def get_dispatcher(callback_base_url: Optional[str] = None) -> WorkloadDispatcher:
    """Get or create the global dispatcher instance.

    Args:
        callback_base_url: Optional callback URL. Defaults to PLATFORM_URL:8000.
    """
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = WorkloadDispatcher(callback_base_url=callback_base_url)
    return _dispatcher


def init_dispatcher(callback_base_url: Optional[str] = None) -> WorkloadDispatcher:
    """Initialize the global dispatcher instance.

    Args:
        callback_base_url: Optional callback URL. Defaults to PLATFORM_URL:8000.
    """
    global _dispatcher
    _dispatcher = WorkloadDispatcher(callback_base_url=callback_base_url)
    return _dispatcher
