"""S3 Storage Connectivity health check with circuit breaker integration."""

import logging
import time
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from core.health_monitor.base_check import BaseHealthCheck, CheckOutcome
from core.health_monitor.registry import register_check

logger = logging.getLogger(__name__)


@register_check
class S3ConnectivityCheck(BaseHealthCheck):
    """Check connectivity to each enabled S3 storage bucket."""

    check_key = "s3_connectivity"

    def run(self, config_overrides: dict[str, Any]) -> CheckOutcome:
        timeout = config_overrides.get("timeout_seconds", 10)

        start = time.monotonic()
        try:
            buckets = self._get_enabled_buckets()
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            return CheckOutcome(
                passed=False,
                message=f"Failed to load bucket configs: {e}",
                duration_ms=duration_ms,
                details={"error": str(e)},
                fail_count=1,
                pass_count=0,
            )

        if not buckets:
            duration_ms = int((time.monotonic() - start) * 1000)
            return CheckOutcome(
                passed=True,
                message="No enabled buckets configured",
                duration_ms=duration_ms,
            )

        pass_count = 0
        fail_count = 0
        bucket_results: list[dict[str, Any]] = []

        for bucket in buckets:
            bucket_name = bucket.get("s3_bucket", "unknown")
            ok, msg = self._check_bucket(bucket, timeout)

            if ok:
                pass_count += 1
                self._record_circuit_success(bucket_name)
            else:
                fail_count += 1
                self._record_circuit_failure(bucket_name)

            bucket_results.append({
                "bucket": bucket_name,
                "name": bucket.get("name", bucket_name),
                "passed": ok,
                "message": msg,
            })

        duration_ms = int((time.monotonic() - start) * 1000)
        all_passed = fail_count == 0

        return CheckOutcome(
            passed=all_passed,
            message=f"{pass_count}/{pass_count + fail_count} buckets reachable",
            duration_ms=duration_ms,
            details={"buckets": bucket_results},
            pass_count=pass_count,
            fail_count=fail_count,
        )

    def _get_enabled_buckets(self) -> list[dict[str, Any]]:
        """Load enabled bucket configurations from the storage repository."""
        from config.settings import get_app_db_uri
        from core.storage_repository import StorageRepository

        conn_str = get_app_db_uri()
        if not conn_str:
            return []

        repo = StorageRepository(conn_str)
        buckets_raw = repo.list_buckets()  # default excludes disabled
        results = []
        for b in buckets_raw:
            creds = repo.get_bucket_with_credentials(b.id)
            results.append({
                "name": b.name,
                "s3_bucket": b.bucket_name,
                "endpoint_url": b.endpoint,
                "region": b.region,
                "access_key_id": creds.access_key_id if creds else None,
                "secret_access_key": creds.secret_access_key if creds else None,
            })
        return results

    def _check_bucket(self, bucket: dict[str, Any], timeout: int) -> tuple[bool, str]:
        """Run head_bucket on a single S3 bucket."""
        access_key = bucket.get("access_key_id")
        secret_key = bucket.get("secret_access_key")
        if not access_key or not secret_key:
            return False, "Missing S3 credentials"
        try:
            s3 = boto3.client(
                "s3",
                endpoint_url=bucket.get("endpoint_url"),
                region_name=bucket.get("region", "us-east-1"),
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                config=BotoConfig(
                    connect_timeout=timeout,
                    read_timeout=timeout,
                    retries={"max_attempts": 1},
                ),
            )
            s3.head_bucket(Bucket=bucket["s3_bucket"])
            return True, "OK"
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "Unknown")
            return False, f"S3 error {code}: {e}"
        except Exception as e:
            return False, f"Connection failed: {e}"

    def _record_circuit_success(self, bucket_name: str) -> None:
        try:
            from core.circuit_breaker import get_circuit_breaker
            breaker = get_circuit_breaker(f"s3_{bucket_name}")
            breaker.record_success()
        except Exception:
            pass

    def _record_circuit_failure(self, bucket_name: str) -> None:
        try:
            from core.circuit_breaker import get_circuit_breaker
            breaker = get_circuit_breaker(f"s3_{bucket_name}")
            breaker.record_failure()
        except Exception:
            pass
