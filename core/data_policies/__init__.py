"""Data policies module - Shield client for fine-grained access control."""

from core.data_policies.client import ShieldClient, get_shield_client
from core.data_policies.models import EvalRequest, EvalResult, EvalResponse, TableRef

__all__ = [
    "ShieldClient",
    "get_shield_client",
    "EvalRequest",
    "EvalResult",
    "EvalResponse",
    "TableRef",
]
