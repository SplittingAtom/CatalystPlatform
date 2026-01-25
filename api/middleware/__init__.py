"""API middleware modules."""

from .metrics import PrometheusMiddleware
from .auth import AuthMiddleware, get_current_user, get_optional_user
from .permissions import (
    require_auth,
    require_access,
    require_reader,
    require_contributor,
    require_catalog_reader,
    require_catalog_contributor,
    require_ingestion_contributor,
    require_wrangling_reader,
    require_wrangling_contributor,
    require_query_reader,
    require_query_contributor,
    require_bi_reader,
    require_bi_contributor,
    require_logs_reader,
    require_config_contributor,
    require_user_management,
    require_super_admin,
)

__all__ = [
    "PrometheusMiddleware",
    "AuthMiddleware",
    "get_current_user",
    "get_optional_user",
    "require_auth",
    "require_access",
    "require_reader",
    "require_contributor",
    "require_catalog_reader",
    "require_catalog_contributor",
    "require_ingestion_contributor",
    "require_wrangling_reader",
    "require_wrangling_contributor",
    "require_query_reader",
    "require_query_contributor",
    "require_bi_reader",
    "require_bi_contributor",
    "require_logs_reader",
    "require_config_contributor",
    "require_user_management",
    "require_super_admin",
]
