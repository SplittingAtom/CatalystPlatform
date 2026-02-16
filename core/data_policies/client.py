"""HTTP client for the Shield policy evaluation service."""

import logging
import os
from typing import Optional

import httpx

from core.data_policies.models import (
    AuditLogResponse,
    DataPolicy,
    EvalRequest,
    EvalResponse,
    EvalResult,
    MaskingDirective,
    PolicyCreate,
    PolicyUpdate,
    RowFilterDirective,
    TableRef,
)

logger = logging.getLogger(__name__)

# Singleton client instance
_shield_client: Optional["ShieldClient"] = None


def get_shield_client() -> "ShieldClient":
    """Get or create the singleton ShieldClient instance."""
    global _shield_client
    if _shield_client is None:
        base_url = os.getenv("SHIELD_URL", "http://localhost:8818")
        timeout = float(os.getenv("SHIELD_TIMEOUT", "5"))
        _shield_client = ShieldClient(base_url=base_url, timeout=timeout)
    return _shield_client


class ShieldClient:
    """HTTP client for Shield policy evaluation service."""

    def __init__(self, base_url: str = "http://localhost:8818", timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
        )

    def close(self) -> None:
        """Close the HTTP client."""
        self._client.close()

    # =========================================================================
    # Evaluation
    # =========================================================================

    def evaluate(
        self,
        user_id: str,
        user_groups: list[str],
        is_super_admin: bool,
        table_identifiers: list[str],
    ) -> list[EvalResult]:
        """Evaluate data policies for table access.

        Args:
            user_id: UUID of the requesting user.
            user_groups: List of group UUIDs the user belongs to.
            is_super_admin: Whether the user is a super admin.
            table_identifiers: List of table identifiers (catalog.namespace.table).

        Returns:
            List of EvalResult with allowed/denied status per table.

        Raises:
            httpx.HTTPStatusError: If Shield returns an error.
            httpx.ConnectError: If Shield is unreachable.
        """
        tables = []
        for identifier in table_identifiers:
            try:
                tables.append(TableRef.from_identifier(identifier))
            except ValueError:
                logger.warning(f"Skipping invalid table identifier: {identifier}")
                continue

        if not tables:
            return []

        request = EvalRequest(
            user_id=user_id,
            user_groups=user_groups,
            is_super_admin=is_super_admin,
            tables=tables,
        )

        response = self._client.post(
            "/evaluate",
            json=request.model_dump(),
        )
        response.raise_for_status()
        eval_response = EvalResponse.model_validate(response.json())
        return eval_response.results

    def check_table_access(
        self,
        user_id: str,
        user_groups: list[str],
        is_super_admin: bool,
        table_identifiers: list[str],
    ) -> None:
        """Check table access and raise PermissionError if any table is denied.

        Args:
            user_id: UUID of the requesting user.
            user_groups: List of group UUIDs the user belongs to.
            is_super_admin: Whether the user is a super admin.
            table_identifiers: List of table identifiers to check.

        Raises:
            PermissionError: If any table access is denied.
        """
        results = self.evaluate(user_id, user_groups, is_super_admin, table_identifiers)

        denied = [r for r in results if not r.allowed]
        if denied:
            denied_tables = ", ".join(r.table for r in denied)
            reasons = "; ".join(
                r.denial_reason or f"Access denied to {r.table}" for r in denied
            )
            raise PermissionError(
                f"Access denied to table(s): {denied_tables}. {reasons}"
            )

    def evaluate_with_masking(
        self,
        user_id: str,
        user_groups: list[str],
        is_super_admin: bool,
        table_identifiers: list[str],
        user_email: str = "",
        user_group_names: list[str] | None = None,
    ) -> tuple[list[EvalResult], list[MaskingDirective], list[RowFilterDirective]]:
        """Evaluate data policies and return access results, masking, and row filters.

        Args:
            user_id: UUID of the requesting user.
            user_groups: List of group UUIDs the user belongs to.
            is_super_admin: Whether the user is a super admin.
            table_identifiers: List of table identifiers (catalog.namespace.table).
            user_email: Email address for variable substitution in row filters.
            user_group_names: Group names for variable substitution in row filters.

        Returns:
            Tuple of (access results, masking directives, row filter directives).
        """
        tables = []
        for identifier in table_identifiers:
            try:
                tables.append(TableRef.from_identifier(identifier))
            except ValueError:
                logger.warning(f"Skipping invalid table identifier: {identifier}")
                continue

        if not tables:
            return [], [], []

        request = EvalRequest(
            user_id=user_id,
            user_groups=user_groups,
            is_super_admin=is_super_admin,
            tables=tables,
            user_email=user_email,
            user_group_names=user_group_names or [],
        )

        response = self._client.post(
            "/evaluate",
            json=request.model_dump(),
        )
        response.raise_for_status()
        eval_response = EvalResponse.model_validate(response.json())
        return eval_response.results, eval_response.masking, eval_response.row_filters

    # =========================================================================
    # Policy CRUD (Admin)
    # =========================================================================

    def list_policies(self, auth_token: Optional[str] = None) -> list[DataPolicy]:
        """List all data policies."""
        headers = self._auth_headers(auth_token)
        response = self._client.get("/policies", headers=headers)
        response.raise_for_status()
        return [DataPolicy.model_validate(p) for p in response.json()]

    def get_policy(self, policy_id: str, auth_token: Optional[str] = None) -> DataPolicy:
        """Get a single policy by ID."""
        headers = self._auth_headers(auth_token)
        response = self._client.get(f"/policies/{policy_id}", headers=headers)
        response.raise_for_status()
        return DataPolicy.model_validate(response.json())

    def create_policy(
        self, policy: PolicyCreate, auth_token: Optional[str] = None
    ) -> DataPolicy:
        """Create a new data policy."""
        headers = self._auth_headers(auth_token)
        response = self._client.post(
            "/policies",
            json=policy.model_dump(),
            headers=headers,
        )
        response.raise_for_status()
        return DataPolicy.model_validate(response.json())

    def update_policy(
        self,
        policy_id: str,
        update: PolicyUpdate,
        auth_token: Optional[str] = None,
    ) -> DataPolicy:
        """Update an existing data policy."""
        headers = self._auth_headers(auth_token)
        response = self._client.put(
            f"/policies/{policy_id}",
            json=update.model_dump(exclude_none=True),
            headers=headers,
        )
        response.raise_for_status()
        return DataPolicy.model_validate(response.json())

    def delete_policy(self, policy_id: str, auth_token: Optional[str] = None) -> None:
        """Delete a data policy."""
        headers = self._auth_headers(auth_token)
        response = self._client.delete(f"/policies/{policy_id}", headers=headers)
        response.raise_for_status()

    # =========================================================================
    # Audit Log
    # =========================================================================

    def get_audit_log(
        self,
        user_id: Optional[str] = None,
        table_identifier: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        auth_token: Optional[str] = None,
    ) -> AuditLogResponse:
        """Query the policy audit log."""
        headers = self._auth_headers(auth_token)
        params: dict[str, str | int] = {"limit": limit, "offset": offset}
        if user_id:
            params["user_id"] = user_id
        if table_identifier:
            params["table_identifier"] = table_identifier

        response = self._client.get("/audit", params=params, headers=headers)
        response.raise_for_status()
        return AuditLogResponse.model_validate(response.json())

    # =========================================================================
    # Cache Management
    # =========================================================================

    def invalidate_cache(self, auth_token: Optional[str] = None) -> None:
        """Invalidate the Shield policy cache."""
        headers = self._auth_headers(auth_token)
        response = self._client.post("/cache/invalidate", headers=headers)
        response.raise_for_status()

    # =========================================================================
    # Health
    # =========================================================================

    def health_check(self) -> dict:
        """Check Shield service health."""
        try:
            response = self._client.get("/health")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    # =========================================================================
    # Helpers
    # =========================================================================

    def _auth_headers(self, token: Optional[str] = None) -> dict[str, str]:
        """Build authorization headers."""
        if token:
            return {"Authorization": f"Bearer {token}"}
        return {}
