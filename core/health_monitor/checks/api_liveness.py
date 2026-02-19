"""API Liveness health check with self-healing via uvicorn restart."""

import logging
import time
from typing import Any

import httpx

from core.health_monitor.base_check import BaseHealthCheck, CheckOutcome
from core.health_monitor.registry import register_check

logger = logging.getLogger(__name__)


@register_check
class ApiLivenessCheck(BaseHealthCheck):
    """Check that the API server responds to HTTP requests."""

    check_key = "api_liveness"

    def run(self, config_overrides: dict[str, Any]) -> CheckOutcome:
        endpoint = config_overrides.get("endpoint", "http://localhost:8000/health/simple")
        timeout = config_overrides.get("timeout_seconds", 5)

        start = time.monotonic()
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(endpoint)
            duration_ms = int((time.monotonic() - start) * 1000)

            if resp.status_code == 200:
                return CheckOutcome(
                    passed=True,
                    message=f"API responded 200 in {duration_ms}ms",
                    duration_ms=duration_ms,
                    details={"status_code": resp.status_code},
                )
            return CheckOutcome(
                passed=False,
                message=f"API returned status {resp.status_code}",
                duration_ms=duration_ms,
                details={"status_code": resp.status_code},
                fail_count=1,
                pass_count=0,
            )
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            return CheckOutcome(
                passed=False,
                message=f"API unreachable: {e}",
                duration_ms=duration_ms,
                details={"error": str(e)},
                fail_count=1,
                pass_count=0,
            )

    def heal(self, config_overrides: dict[str, Any]) -> tuple[bool, str]:
        """Restart the uvicorn process."""
        import os
        import signal
        import subprocess

        try:
            # Find uvicorn processes
            result = subprocess.run(
                ["pgrep", "-f", "uvicorn"],
                capture_output=True,
                text=True,
                timeout=5,
            )

            pids = [p.strip() for p in result.stdout.strip().split("\n") if p.strip()]
            if pids:
                for pid in pids:
                    try:
                        os.kill(int(pid), signal.SIGTERM)
                    except (ProcessLookupError, ValueError):
                        pass
                time.sleep(2)

            # Restart uvicorn
            env = os.environ.copy()
            env["POLARS_RTCOMPAT"] = "1"
            subprocess.Popen(
                [
                    "python3", "-m", "uvicorn",
                    "api.main:app",
                    "--host", "0.0.0.0",
                    "--port", "8000",
                    "--workers", "2",
                ],
                env=env,
                stdout=open("/tmp/api.log", "a"),
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

            # Wait for the API to come back
            time.sleep(3)
            endpoint = config_overrides.get("endpoint", "http://localhost:8000/health/simple")
            try:
                with httpx.Client(timeout=5) as client:
                    resp = client.get(endpoint)
                if resp.status_code == 200:
                    return True, "API restarted and responding"
            except Exception:
                pass

            return True, "API restart initiated (may still be starting)"
        except Exception as e:
            logger.exception(f"Failed to restart API: {e}")
            return False, f"Heal failed: {e}"
