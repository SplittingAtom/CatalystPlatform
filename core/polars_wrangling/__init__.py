"""Polars-based data wrangling module."""

from core.polars_wrangling.codegen import CodeGenerator
from core.polars_wrangling.executor import PolarsExecutor
from core.polars_wrangling.session import SessionManager, WranglingSession, session_manager

__all__ = [
    "SessionManager",
    "WranglingSession",
    "PolarsExecutor",
    "CodeGenerator",
    "session_manager",
]
