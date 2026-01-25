"""Base executor class for DataFrame operations.

This module provides a base class that both PolarsExecutor and PandasExecutor
inherit from, eliminating code duplication for the execute_operation and
execute_pipeline methods.
"""

from abc import ABC, abstractmethod
from typing import Any, Callable, Generic, Optional, TypeVar

from models.wrangling import Operation, OperationType

# Generic type for DataFrame (Polars or Pandas)
DF = TypeVar("DF")


class BaseExecutor(ABC, Generic[DF]):
    """Base class for DataFrame operation executors.

    This abstract base class provides the common execution logic for both
    Polars and Pandas executors. Subclasses must implement the individual
    operation methods.

    Type Parameters:
        DF: The DataFrame type (pl.DataFrame or pd.DataFrame)

    Example:
        class PolarsExecutor(BaseExecutor[pl.DataFrame]):
            def _execute_filter(self, df: pl.DataFrame, config: FilterConfig) -> pl.DataFrame:
                # Polars-specific implementation
                ...
    """

    def __init__(self, table_loader: Optional[Callable[[str], DF]] = None):
        """Initialize the executor.

        Args:
            table_loader: Optional function to load tables by identifier for joins/concat
        """
        self.table_loader = table_loader
        self._operation_handlers: dict[OperationType, Callable[[DF, Any], DF]] = (
            self._build_operation_handlers()
        )

    @abstractmethod
    def _build_operation_handlers(self) -> dict[OperationType, Callable[[DF, Any], DF]]:
        """Build the mapping of operation types to handler methods.

        Subclasses must implement this to return a dictionary mapping each
        OperationType to the corresponding handler method.

        Returns:
            Dictionary mapping OperationType to handler callable
        """
        pass

    def execute_operation(self, df: DF, operation: Operation) -> DF:
        """Execute a single operation on a DataFrame.

        Args:
            df: The input DataFrame
            operation: The operation to execute

        Returns:
            The transformed DataFrame

        Raises:
            ValueError: If the operation type is unknown
        """
        if not operation.enabled:
            return df

        handler = self._operation_handlers.get(operation.type)
        if not handler:
            raise ValueError(f"Unknown operation type: {operation.type}")

        config = operation.get_typed_config()
        return handler(df, config)

    def execute_pipeline(self, df: DF, operations: list[Operation]) -> DF:
        """Execute a pipeline of operations.

        Args:
            df: The input DataFrame
            operations: List of operations to execute in order

        Returns:
            The transformed DataFrame after all operations
        """
        result = df
        for op in operations:
            if op.enabled:
                result = self.execute_operation(result, op)
        return result


# All supported operation types - shared constant for validation
SUPPORTED_OPERATIONS: set[OperationType] = {
    OperationType.FILTER,
    OperationType.SELECT,
    OperationType.HEAD,
    OperationType.TAIL,
    OperationType.SLICE,
    OperationType.SAMPLE,
    OperationType.UNIQUE,
    OperationType.RENAME,
    OperationType.DROP,
    OperationType.CAST,
    OperationType.WITH_COLUMN,
    OperationType.REORDER,
    OperationType.SORT,
    OperationType.TOP_K,
    OperationType.GROUP_BY,
    OperationType.PIVOT,
    OperationType.UNPIVOT,
    OperationType.JOIN,
    OperationType.CONCAT,
    OperationType.STR_LOWER,
    OperationType.STR_UPPER,
    OperationType.STR_STRIP,
    OperationType.STR_REPLACE,
    OperationType.STR_EXTRACT,
    OperationType.STR_SPLIT,
    OperationType.STR_CONTAINS,
    OperationType.STR_CONCAT,
    OperationType.DT_EXTRACT,
    OperationType.DT_TRUNCATE,
    OperationType.DT_OFFSET,
    OperationType.FILL_NULL,
    OperationType.DROP_NULLS,
    OperationType.WHEN_THEN,
    OperationType.WINDOW,
    OperationType.ROLLING,
    OperationType.ARITHMETIC,
    OperationType.EXPLODE,
    OperationType.FLATTEN,
}
