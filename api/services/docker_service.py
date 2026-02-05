"""Docker service for infrastructure management.

Provides a wrapper around the docker-py library for listing containers,
retrieving stats, and accessing logs. Used by the infrastructure dashboard.
"""

import logging
import re
from datetime import datetime
from typing import Any, Optional

import docker
from docker.errors import DockerException, NotFound

logger = logging.getLogger(__name__)

# Patterns for environment variable keys that indicate secrets
SECRET_KEY_PATTERNS = re.compile(
    r"(PASSWORD|PASSWD|PASS|SECRET|KEY|TOKEN|CREDENTIAL|API[_-]?KEY|PRIVATE|AUTH|JWT|BEARER|SIGNING|ENCRYPTION|CERT)",
    re.IGNORECASE,
)

# Patterns for secret values in logs to sanitize
SECRET_LOG_PATTERNS = [
    # Generic key=value patterns with sensitive key names
    re.compile(r"(password|passwd|pass|secret|key|token|credential|api[_-]?key|auth)[=:]\s*\S+", re.IGNORECASE),
    # Bearer tokens
    re.compile(r"Bearer\s+[A-Za-z0-9\-_.~+/]+=*", re.IGNORECASE),
    # Authorization headers
    re.compile(r"Authorization:\s*\S+", re.IGNORECASE),
    # API keys with common prefixes
    re.compile(r"(sk[-_]|pk[-_]|api[-_])[a-zA-Z0-9]{20,}"),
    # JWT tokens (three base64 sections separated by dots)
    re.compile(r"eyJ[A-Za-z0-9\-_]+\.eyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_.+/=]+"),
    # AWS-style access keys
    re.compile(r"AKIA[0-9A-Z]{16}"),
    # Generic long hex strings that might be secrets (32+ chars)
    re.compile(r"['\"][a-f0-9]{32,}['\"]"),
]


class DockerService:
    """Service for interacting with the Docker daemon."""

    _client: Optional[docker.DockerClient] = None

    @classmethod
    def get_client(cls) -> Optional[docker.DockerClient]:
        """Get or create the Docker client.

        Returns None if Docker is not available.
        """
        if cls._client is None:
            try:
                cls._client = docker.from_env()
                cls._client.ping()
            except DockerException as e:
                logger.warning(f"Failed to connect to Docker daemon: {e}")
                return None
        return cls._client

    @classmethod
    def is_available(cls) -> bool:
        """Check if Docker daemon is accessible."""
        return cls.get_client() is not None

    @classmethod
    def get_version(cls) -> Optional[str]:
        """Get the Docker version string."""
        client = cls.get_client()
        if not client:
            return None
        try:
            version_info = client.version()
            return version_info.get("Version", "unknown")
        except DockerException:
            return None

    @classmethod
    def list_containers(
        cls,
        all: bool = True,
        filters: Optional[dict[str, Any]] = None,
    ) -> list[dict[str, Any]]:
        """List all containers with summary information.

        Args:
            all: Include stopped containers
            filters: Docker filters (e.g., {"label": "com.docker.compose.project"})

        Returns:
            List of container summary dictionaries
        """
        client = cls.get_client()
        if not client:
            return []

        try:
            containers = client.containers.list(all=all, filters=filters)
            return [cls._container_to_summary(c) for c in containers]
        except DockerException as e:
            logger.error(f"Failed to list containers: {e}")
            return []

    @classmethod
    def get_container(cls, container_id: str) -> Optional[dict[str, Any]]:
        """Get detailed information about a specific container.

        Args:
            container_id: Container ID or name

        Returns:
            Container details dictionary or None if not found
        """
        client = cls.get_client()
        if not client:
            return None

        try:
            container = client.containers.get(container_id)
            return cls._container_to_details(container)
        except NotFound:
            logger.warning(f"Container not found: {container_id}")
            return None
        except DockerException as e:
            logger.error(f"Failed to get container {container_id}: {e}")
            return None

    @classmethod
    def get_container_stats(cls, container_id: str) -> Optional[dict[str, Any]]:
        """Get live resource usage statistics for a container.

        Args:
            container_id: Container ID or name

        Returns:
            Stats dictionary with cpu_percent, memory_usage_mb, etc.
        """
        client = cls.get_client()
        if not client:
            return None

        try:
            container = client.containers.get(container_id)
            if container.status != "running":
                return None

            # stream=False returns a single snapshot
            stats = container.stats(stream=False)
            return cls._parse_stats(stats)
        except NotFound:
            return None
        except DockerException as e:
            logger.error(f"Failed to get stats for {container_id}: {e}")
            return None

    @classmethod
    def get_container_logs(
        cls,
        container_id: str,
        tail: int = 100,
        timestamps: bool = True,
    ) -> Optional[str]:
        """Get container logs with sanitization.

        Args:
            container_id: Container ID or name
            tail: Number of lines from the end (clamped to 1-10000)
            timestamps: Include timestamps

        Returns:
            Sanitized log string or None if not found
        """
        client = cls.get_client()
        if not client:
            return None

        # Clamp tail to valid range
        tail = max(1, min(tail, 10000))

        try:
            container = client.containers.get(container_id)
            logs = container.logs(
                tail=tail,
                timestamps=timestamps,
                stdout=True,
                stderr=True,
            )
            log_text = logs.decode("utf-8", errors="replace")
            return cls._sanitize_logs(log_text)
        except NotFound:
            return None
        except DockerException as e:
            logger.error(f"Failed to get logs for {container_id}: {e}")
            return None

    @classmethod
    def _sanitize_logs(cls, logs: str) -> str:
        """Sanitize container logs to hide potential secrets.

        Args:
            logs: Raw log text

        Returns:
            Sanitized log text with secrets replaced
        """
        result = logs
        for pattern in SECRET_LOG_PATTERNS:
            result = pattern.sub("***REDACTED***", result)
        return result

    @classmethod
    def list_stacks(cls) -> list[dict[str, Any]]:
        """List Docker Compose stacks.

        Groups containers by their com.docker.compose.project label.

        Returns:
            List of stack dictionaries with name, services_count, etc.
        """
        containers = cls.list_containers(all=True)

        # Group by stack name
        stacks: dict[str, list[dict[str, Any]]] = {}
        for container in containers:
            stack_name = container.get("stack")
            if stack_name:
                if stack_name not in stacks:
                    stacks[stack_name] = []
                stacks[stack_name].append(container)

        result = []
        for name, stack_containers in stacks.items():
            running_count = sum(
                1 for c in stack_containers if c["status"] == "running"
            )
            total_count = len(stack_containers)

            if running_count == total_count:
                status = "running"
            elif running_count == 0:
                status = "stopped"
            else:
                status = "partial"

            result.append({
                "name": name,
                "services_count": total_count,
                "running_count": running_count,
                "status": status,
            })

        return sorted(result, key=lambda s: s["name"])

    @classmethod
    def _container_to_summary(cls, container) -> dict[str, Any]:
        """Convert a Docker container object to a summary dictionary."""
        labels = container.labels or {}

        # Extract ports
        ports = []
        port_bindings = container.attrs.get("NetworkSettings", {}).get("Ports", {})
        for container_port, host_bindings in (port_bindings or {}).items():
            if host_bindings:
                for binding in host_bindings:
                    host_port = binding.get("HostPort", "")
                    if host_port:
                        ports.append(f"{host_port}:{container_port}")
            else:
                ports.append(container_port)

        # Parse timestamps
        created_at = container.attrs.get("Created", "")
        started_at = container.attrs.get("State", {}).get("StartedAt")

        # Determine health status
        health = None
        health_state = container.attrs.get("State", {}).get("Health", {})
        if health_state:
            health = health_state.get("Status")

        return {
            "id": container.short_id,
            "name": container.name,
            "image": container.image.tags[0] if container.image.tags else container.image.short_id,
            "status": container.status,
            "state": container.attrs.get("State", {}).get("Status", "unknown"),
            "created_at": created_at,
            "started_at": started_at,
            "stack": labels.get("com.docker.compose.project"),
            "service": labels.get("com.docker.compose.service"),
            "ports": ports,
            "health": health,
        }

    @classmethod
    def _container_to_details(cls, container) -> dict[str, Any]:
        """Convert a Docker container object to a detailed dictionary."""
        summary = cls._container_to_summary(container)

        # Networks
        network_settings = container.attrs.get("NetworkSettings", {})
        networks = list(network_settings.get("Networks", {}).keys())

        # Volumes
        mounts = container.attrs.get("Mounts", [])
        volumes = [
            f"{m.get('Source', '')}:{m.get('Destination', '')}"
            for m in mounts
            if m.get("Source") and m.get("Destination")
        ]

        # Environment (sanitized)
        config = container.attrs.get("Config", {})
        env_list = config.get("Env", [])
        environment = cls._sanitize_env(env_list)

        # Get live stats if running
        stats = None
        if container.status == "running":
            try:
                raw_stats = container.stats(stream=False)
                stats = cls._parse_stats(raw_stats)
            except Exception as e:
                logger.debug(f"Failed to get stats: {e}")

        return {
            **summary,
            "networks": networks,
            "volumes": volumes,
            "environment": environment,
            "stats": stats,
        }

    @classmethod
    def _sanitize_env(cls, env_list: list[str]) -> list[str]:
        """Sanitize environment variables by hiding secret values.

        Args:
            env_list: List of "KEY=value" strings

        Returns:
            List with secret values replaced with "***"
        """
        sanitized = []
        for env in env_list:
            if "=" in env:
                key, _, value = env.partition("=")
                if SECRET_KEY_PATTERNS.search(key):
                    sanitized.append(f"{key}=***")
                else:
                    sanitized.append(env)
            else:
                sanitized.append(env)
        return sanitized

    @classmethod
    def _parse_stats(cls, stats: dict[str, Any]) -> dict[str, Any]:
        """Parse Docker stats response into a friendly format.

        Args:
            stats: Raw stats dictionary from Docker API

        Returns:
            Dictionary with cpu_percent, memory_usage_mb, etc.
        """
        # CPU calculation
        cpu_delta = (
            stats.get("cpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0)
            - stats.get("precpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0)
        )
        system_delta = (
            stats.get("cpu_stats", {}).get("system_cpu_usage", 0)
            - stats.get("precpu_stats", {}).get("system_cpu_usage", 0)
        )
        num_cpus = len(
            stats.get("cpu_stats", {}).get("cpu_usage", {}).get("percpu_usage", [1])
        ) or 1

        cpu_percent = 0.0
        if system_delta > 0 and cpu_delta > 0:
            cpu_percent = (cpu_delta / system_delta) * num_cpus * 100.0

        # Memory calculation
        memory_stats = stats.get("memory_stats", {})
        memory_usage = memory_stats.get("usage", 0)
        memory_limit = memory_stats.get("limit", 1)

        # Subtract cache from usage for more accurate reading
        cache = memory_stats.get("stats", {}).get("cache", 0)
        memory_usage = max(0, memory_usage - cache)

        memory_usage_mb = memory_usage / (1024 * 1024)
        memory_limit_mb = memory_limit / (1024 * 1024)
        memory_percent = (memory_usage / memory_limit) * 100 if memory_limit > 0 else 0

        return {
            "cpu_percent": round(cpu_percent, 2),
            "memory_usage_mb": round(memory_usage_mb, 2),
            "memory_limit_mb": round(memory_limit_mb, 2),
            "memory_percent": round(memory_percent, 2),
        }
