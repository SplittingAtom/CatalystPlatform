"""Execute Polars operations on DataFrames."""

from typing import Any, Callable, Optional

import polars as pl

from models.wrangling import (
    AggFunction,
    ArithmeticConfig,
    CastConfig,
    ConcatConfig,
    DataType,
    DateTimeComponent,
    DropConfig,
    DropNullsConfig,
    DtExtractConfig,
    DtOffsetConfig,
    DtTruncateConfig,
    ExplodeConfig,
    FillNullConfig,
    FillNullStrategy,
    FilterConfig,
    FilterOperator,
    FlattenConfig,
    GroupByConfig,
    HeadConfig,
    JoinConfig,
    JoinType,
    Operation,
    OperationType,
    PivotConfig,
    RenameConfig,
    ReorderConfig,
    RollingConfig,
    RollingFunction,
    SampleConfig,
    SelectConfig,
    SliceConfig,
    SortConfig,
    StrConcatConfig,
    StrContainsConfig,
    StrExtractConfig,
    StrLowerConfig,
    StrReplaceConfig,
    StrSplitConfig,
    StrStripConfig,
    StrUpperConfig,
    TailConfig,
    TopKConfig,
    UniqueConfig,
    UnpivotConfig,
    WhenThenConfig,
    WindowConfig,
    WindowFunction,
    WithColumnConfig,
)


class PolarsExecutor:
    """Executes Polars operations on DataFrames."""

    def __init__(self, table_loader: Optional[Callable[[str], pl.DataFrame]] = None):
        """
        Initialize the executor.

        Args:
            table_loader: Optional function to load tables by identifier for joins/concat
        """
        self.table_loader = table_loader
        self._operation_handlers: dict[OperationType, Callable] = {
            OperationType.FILTER: self._execute_filter,
            OperationType.SELECT: self._execute_select,
            OperationType.HEAD: self._execute_head,
            OperationType.TAIL: self._execute_tail,
            OperationType.SLICE: self._execute_slice,
            OperationType.SAMPLE: self._execute_sample,
            OperationType.UNIQUE: self._execute_unique,
            OperationType.RENAME: self._execute_rename,
            OperationType.DROP: self._execute_drop,
            OperationType.CAST: self._execute_cast,
            OperationType.WITH_COLUMN: self._execute_with_column,
            OperationType.REORDER: self._execute_reorder,
            OperationType.SORT: self._execute_sort,
            OperationType.TOP_K: self._execute_top_k,
            OperationType.GROUP_BY: self._execute_group_by,
            OperationType.PIVOT: self._execute_pivot,
            OperationType.UNPIVOT: self._execute_unpivot,
            OperationType.JOIN: self._execute_join,
            OperationType.CONCAT: self._execute_concat,
            OperationType.STR_LOWER: self._execute_str_lower,
            OperationType.STR_UPPER: self._execute_str_upper,
            OperationType.STR_STRIP: self._execute_str_strip,
            OperationType.STR_REPLACE: self._execute_str_replace,
            OperationType.STR_EXTRACT: self._execute_str_extract,
            OperationType.STR_SPLIT: self._execute_str_split,
            OperationType.STR_CONTAINS: self._execute_str_contains,
            OperationType.STR_CONCAT: self._execute_str_concat,
            OperationType.DT_EXTRACT: self._execute_dt_extract,
            OperationType.DT_TRUNCATE: self._execute_dt_truncate,
            OperationType.DT_OFFSET: self._execute_dt_offset,
            OperationType.FILL_NULL: self._execute_fill_null,
            OperationType.DROP_NULLS: self._execute_drop_nulls,
            OperationType.WHEN_THEN: self._execute_when_then,
            OperationType.WINDOW: self._execute_window,
            OperationType.ROLLING: self._execute_rolling,
            OperationType.ARITHMETIC: self._execute_arithmetic,
            OperationType.EXPLODE: self._execute_explode,
            OperationType.FLATTEN: self._execute_flatten,
        }

    def execute_operation(self, df: pl.DataFrame, operation: Operation) -> pl.DataFrame:
        """Execute a single operation on a DataFrame."""
        if not operation.enabled:
            return df

        handler = self._operation_handlers.get(operation.type)
        if not handler:
            raise ValueError(f"Unknown operation type: {operation.type}")

        config = operation.get_typed_config()
        return handler(df, config)

    def execute_pipeline(
        self,
        df: pl.DataFrame,
        operations: list[Operation],
    ) -> pl.DataFrame:
        """Execute a pipeline of operations."""
        result = df
        for op in operations:
            if op.enabled:
                result = self.execute_operation(result, op)
        return result

    # =========================================================================
    # Selection & Filtering
    # =========================================================================

    def _execute_filter(self, df: pl.DataFrame, config: FilterConfig) -> pl.DataFrame:
        """Filter rows by condition."""
        col = pl.col(config.column)

        match config.operator:
            case FilterOperator.EQ:
                expr = col == config.value
            case FilterOperator.NE:
                expr = col != config.value
            case FilterOperator.GT:
                expr = col > config.value
            case FilterOperator.GTE:
                expr = col >= config.value
            case FilterOperator.LT:
                expr = col < config.value
            case FilterOperator.LTE:
                expr = col <= config.value
            case FilterOperator.IN:
                expr = col.is_in(config.value)
            case FilterOperator.NOT_IN:
                expr = ~col.is_in(config.value)
            case FilterOperator.CONTAINS:
                expr = col.str.contains(config.value, literal=True)
            case FilterOperator.NOT_CONTAINS:
                expr = ~col.str.contains(config.value, literal=True)
            case FilterOperator.STARTS_WITH:
                expr = col.str.starts_with(config.value)
            case FilterOperator.ENDS_WITH:
                expr = col.str.ends_with(config.value)
            case FilterOperator.REGEX:
                expr = col.str.contains(config.value, literal=False)
            case FilterOperator.IS_NULL:
                expr = col.is_null()
            case FilterOperator.IS_NOT_NULL:
                expr = col.is_not_null()
            case FilterOperator.BETWEEN:
                expr = (col >= config.value) & (col <= config.value2)
            case _:
                raise ValueError(f"Unknown filter operator: {config.operator}")

        return df.filter(expr)

    def _execute_select(self, df: pl.DataFrame, config: SelectConfig) -> pl.DataFrame:
        """Select specific columns."""
        return df.select(config.columns)

    def _execute_head(self, df: pl.DataFrame, config: HeadConfig) -> pl.DataFrame:
        """Get first N rows."""
        return df.head(config.n)

    def _execute_tail(self, df: pl.DataFrame, config: TailConfig) -> pl.DataFrame:
        """Get last N rows."""
        return df.tail(config.n)

    def _execute_slice(self, df: pl.DataFrame, config: SliceConfig) -> pl.DataFrame:
        """Get rows by offset and length."""
        return df.slice(config.offset, config.length)

    def _execute_sample(self, df: pl.DataFrame, config: SampleConfig) -> pl.DataFrame:
        """Random sample of rows."""
        if config.n is not None:
            return df.sample(n=min(config.n, df.height), seed=config.seed)
        elif config.fraction is not None:
            return df.sample(fraction=config.fraction, seed=config.seed)
        else:
            raise ValueError("Sample requires either n or fraction")

    def _execute_unique(self, df: pl.DataFrame, config: UniqueConfig) -> pl.DataFrame:
        """Remove duplicate rows."""
        subset = config.columns if config.columns else None
        return df.unique(subset=subset, keep=config.keep)

    # =========================================================================
    # Column Operations
    # =========================================================================

    def _execute_rename(self, df: pl.DataFrame, config: RenameConfig) -> pl.DataFrame:
        """Rename columns."""
        return df.rename(config.mapping)

    def _execute_drop(self, df: pl.DataFrame, config: DropConfig) -> pl.DataFrame:
        """Drop columns."""
        return df.drop(config.columns)

    def _execute_cast(self, df: pl.DataFrame, config: CastConfig) -> pl.DataFrame:
        """Cast column to different type."""
        dtype_map = {
            DataType.STRING: pl.Utf8,
            DataType.INT32: pl.Int32,
            DataType.INT64: pl.Int64,
            DataType.FLOAT32: pl.Float32,
            DataType.FLOAT64: pl.Float64,
            DataType.BOOLEAN: pl.Boolean,
            DataType.DATE: pl.Date,
            DataType.DATETIME: pl.Datetime,
        }
        target_dtype = dtype_map.get(config.dtype)
        if not target_dtype:
            raise ValueError(f"Unknown data type: {config.dtype}")

        return df.with_columns(pl.col(config.column).cast(target_dtype))

    def _execute_with_column(self, df: pl.DataFrame, config: WithColumnConfig) -> pl.DataFrame:
        """Add or modify a column with an expression."""
        expr = self._parse_expression(config.expression)
        return df.with_columns(expr.alias(config.name))

    def _execute_reorder(self, df: pl.DataFrame, config: ReorderConfig) -> pl.DataFrame:
        """Reorder columns."""
        return df.select(config.columns)

    # =========================================================================
    # Sorting
    # =========================================================================

    def _execute_sort(self, df: pl.DataFrame, config: SortConfig) -> pl.DataFrame:
        """Sort by columns."""
        descending = config.descending
        if isinstance(descending, bool):
            descending = [descending] * len(config.columns)
        return df.sort(config.columns, descending=descending, nulls_last=config.nulls_last)

    def _execute_top_k(self, df: pl.DataFrame, config: TopKConfig) -> pl.DataFrame:
        """Get top K rows by column."""
        return df.top_k(config.k, by=config.column, descending=config.descending)

    # =========================================================================
    # Aggregations
    # =========================================================================

    def _execute_group_by(self, df: pl.DataFrame, config: GroupByConfig) -> pl.DataFrame:
        """Group by and aggregate."""
        agg_exprs = []
        for agg in config.aggregations:
            col = pl.col(agg.column)
            match agg.function:
                case AggFunction.SUM:
                    expr = col.sum()
                case AggFunction.MEAN:
                    expr = col.mean()
                case AggFunction.MIN:
                    expr = col.min()
                case AggFunction.MAX:
                    expr = col.max()
                case AggFunction.COUNT:
                    expr = col.count()
                case AggFunction.FIRST:
                    expr = col.first()
                case AggFunction.LAST:
                    expr = col.last()
                case AggFunction.STD:
                    expr = col.std()
                case AggFunction.VAR:
                    expr = col.var()
                case AggFunction.N_UNIQUE:
                    expr = col.n_unique()
                case AggFunction.LIST:
                    expr = col.implode()
                case AggFunction.MEDIAN:
                    expr = col.median()
                case _:
                    raise ValueError(f"Unknown aggregation function: {agg.function}")

            if agg.alias:
                expr = expr.alias(agg.alias)
            else:
                expr = expr.alias(f"{agg.column}_{agg.function.value}")

            agg_exprs.append(expr)

        return df.group_by(config.group_columns).agg(agg_exprs)

    def _execute_pivot(self, df: pl.DataFrame, config: PivotConfig) -> pl.DataFrame:
        """Pivot table."""
        agg_func_map = {
            AggFunction.SUM: "sum",
            AggFunction.MEAN: "mean",
            AggFunction.MIN: "min",
            AggFunction.MAX: "max",
            AggFunction.COUNT: "count",
            AggFunction.FIRST: "first",
            AggFunction.LAST: "last",
        }
        agg_func = agg_func_map.get(config.aggregate, "sum")
        return df.pivot(
            on=config.on,
            index=config.index,
            values=config.values,
            aggregate_function=agg_func,
        )

    def _execute_unpivot(self, df: pl.DataFrame, config: UnpivotConfig) -> pl.DataFrame:
        """Unpivot/melt table."""
        return df.unpivot(
            on=config.on,
            index=config.index,
            variable_name=config.variable_name,
            value_name=config.value_name,
        )

    # =========================================================================
    # Joins
    # =========================================================================

    def _execute_join(self, df: pl.DataFrame, config: JoinConfig) -> pl.DataFrame:
        """Join with another table."""
        if not self.table_loader:
            raise ValueError("Table loader not configured for join operations")

        right_df = self.table_loader(config.right_table)

        join_map = {
            JoinType.INNER: "inner",
            JoinType.LEFT: "left",
            JoinType.RIGHT: "right",
            JoinType.OUTER: "full",
            JoinType.SEMI: "semi",
            JoinType.ANTI: "anti",
        }
        how = join_map.get(config.how, "inner")

        return df.join(
            right_df,
            left_on=config.left_on,
            right_on=config.right_on,
            how=how,
            suffix=config.suffix,
        )

    def _execute_concat(self, df: pl.DataFrame, config: ConcatConfig) -> pl.DataFrame:
        """Concatenate with other tables."""
        if not self.table_loader:
            raise ValueError("Table loader not configured for concat operations")

        dfs = [df] + [self.table_loader(t) for t in config.tables]
        return pl.concat(dfs, how=config.how)

    # =========================================================================
    # String Operations
    # =========================================================================

    def _execute_str_lower(self, df: pl.DataFrame, config: StrLowerConfig) -> pl.DataFrame:
        """Convert string to lowercase."""
        output = config.output_column or config.column
        return df.with_columns(pl.col(config.column).str.to_lowercase().alias(output))

    def _execute_str_upper(self, df: pl.DataFrame, config: StrUpperConfig) -> pl.DataFrame:
        """Convert string to uppercase."""
        output = config.output_column or config.column
        return df.with_columns(pl.col(config.column).str.to_uppercase().alias(output))

    def _execute_str_strip(self, df: pl.DataFrame, config: StrStripConfig) -> pl.DataFrame:
        """Strip whitespace from string."""
        output = config.output_column or config.column
        expr = pl.col(config.column)
        if config.characters:
            expr = expr.str.strip_chars(config.characters)
        else:
            expr = expr.str.strip_chars()
        return df.with_columns(expr.alias(output))

    def _execute_str_replace(self, df: pl.DataFrame, config: StrReplaceConfig) -> pl.DataFrame:
        """Replace pattern in string."""
        output = config.output_column or config.column
        return df.with_columns(
            pl.col(config.column)
            .str.replace_all(config.pattern, config.replacement, literal=config.literal)
            .alias(output)
        )

    def _execute_str_extract(self, df: pl.DataFrame, config: StrExtractConfig) -> pl.DataFrame:
        """Extract with regex."""
        output = config.output_column or f"{config.column}_extracted"
        return df.with_columns(
            pl.col(config.column).str.extract(config.pattern, config.group_index).alias(output)
        )

    def _execute_str_split(self, df: pl.DataFrame, config: StrSplitConfig) -> pl.DataFrame:
        """Split string by separator."""
        output = config.output_column or f"{config.column}_split"
        return df.with_columns(pl.col(config.column).str.split(config.separator).alias(output))

    def _execute_str_contains(self, df: pl.DataFrame, config: StrContainsConfig) -> pl.DataFrame:
        """Check if string contains pattern."""
        output = config.output_column or f"{config.column}_contains"
        return df.with_columns(
            pl.col(config.column).str.contains(config.pattern, literal=config.literal).alias(output)
        )

    def _execute_str_concat(self, df: pl.DataFrame, config: StrConcatConfig) -> pl.DataFrame:
        """Concatenate string columns."""
        cols = [pl.col(c).cast(pl.Utf8) for c in config.columns]
        if config.separator:
            expr = pl.concat_str(cols, separator=config.separator)
        else:
            expr = pl.concat_str(cols)
        return df.with_columns(expr.alias(config.output_column))

    # =========================================================================
    # DateTime Operations
    # =========================================================================

    def _execute_dt_extract(self, df: pl.DataFrame, config: DtExtractConfig) -> pl.DataFrame:
        """Extract datetime component."""
        output = config.output_column or f"{config.column}_{config.component.value}"
        col = pl.col(config.column)

        match config.component:
            case DateTimeComponent.YEAR:
                expr = col.dt.year()
            case DateTimeComponent.MONTH:
                expr = col.dt.month()
            case DateTimeComponent.DAY:
                expr = col.dt.day()
            case DateTimeComponent.HOUR:
                expr = col.dt.hour()
            case DateTimeComponent.MINUTE:
                expr = col.dt.minute()
            case DateTimeComponent.SECOND:
                expr = col.dt.second()
            case DateTimeComponent.WEEKDAY:
                expr = col.dt.weekday()
            case DateTimeComponent.WEEK:
                expr = col.dt.week()
            case DateTimeComponent.DAY_OF_YEAR:
                expr = col.dt.ordinal_day()
            case DateTimeComponent.QUARTER:
                expr = col.dt.quarter()
            case _:
                raise ValueError(f"Unknown datetime component: {config.component}")

        return df.with_columns(expr.alias(output))

    def _execute_dt_truncate(self, df: pl.DataFrame, config: DtTruncateConfig) -> pl.DataFrame:
        """Truncate datetime to interval."""
        output = config.output_column or config.column
        return df.with_columns(pl.col(config.column).dt.truncate(config.every).alias(output))

    def _execute_dt_offset(self, df: pl.DataFrame, config: DtOffsetConfig) -> pl.DataFrame:
        """Offset datetime by duration."""
        output = config.output_column or config.column
        return df.with_columns(pl.col(config.column).dt.offset_by(config.offset).alias(output))

    # =========================================================================
    # Null Handling
    # =========================================================================

    def _execute_fill_null(self, df: pl.DataFrame, config: FillNullConfig) -> pl.DataFrame:
        """Fill null values."""
        output = config.output_column or config.column
        col = pl.col(config.column)

        match config.strategy:
            case FillNullStrategy.VALUE:
                expr = col.fill_null(config.value)
            case FillNullStrategy.FORWARD:
                expr = col.forward_fill()
            case FillNullStrategy.BACKWARD:
                expr = col.backward_fill()
            case FillNullStrategy.MEAN:
                expr = col.fill_null(col.mean())
            case FillNullStrategy.MIN:
                expr = col.fill_null(col.min())
            case FillNullStrategy.MAX:
                expr = col.fill_null(col.max())
            case FillNullStrategy.ZERO:
                expr = col.fill_null(0)
            case _:
                raise ValueError(f"Unknown fill null strategy: {config.strategy}")

        return df.with_columns(expr.alias(output))

    def _execute_drop_nulls(self, df: pl.DataFrame, config: DropNullsConfig) -> pl.DataFrame:
        """Drop rows with null values."""
        return df.drop_nulls(subset=config.columns)

    # =========================================================================
    # Expressions
    # =========================================================================

    def _execute_when_then(self, df: pl.DataFrame, config: WhenThenConfig) -> pl.DataFrame:
        """Conditional logic (CASE WHEN)."""
        if not config.cases:
            raise ValueError("When-then requires at least one case")

        first_case = config.cases[0]
        expr = pl.when(self._parse_expression(first_case.when)).then(first_case.then)

        for case in config.cases[1:]:
            expr = expr.when(self._parse_expression(case.when)).then(case.then)

        if config.otherwise is not None:
            expr = expr.otherwise(config.otherwise)
        else:
            expr = expr.otherwise(pl.lit(None))

        return df.with_columns(expr.alias(config.output_column))

    def _execute_window(self, df: pl.DataFrame, config: WindowConfig) -> pl.DataFrame:
        """Window function."""
        col = pl.col(config.column)

        match config.function:
            case WindowFunction.SUM:
                expr = col.sum()
            case WindowFunction.MEAN:
                expr = col.mean()
            case WindowFunction.MIN:
                expr = col.min()
            case WindowFunction.MAX:
                expr = col.max()
            case WindowFunction.COUNT:
                expr = col.count()
            case WindowFunction.RANK:
                expr = col.rank()
            case WindowFunction.DENSE_RANK:
                expr = col.rank(method="dense")
            case WindowFunction.ROW_NUMBER:
                expr = pl.int_range(pl.len()).over(config.partition_by or []) + 1
                return df.with_columns(expr.alias(config.output_column))
            case _:
                raise ValueError(f"Unknown window function: {config.function}")

        if config.partition_by:
            expr = expr.over(config.partition_by)

        return df.with_columns(expr.alias(config.output_column))

    def _execute_rolling(self, df: pl.DataFrame, config: RollingConfig) -> pl.DataFrame:
        """Rolling calculation."""
        col = pl.col(config.column)

        match config.function:
            case RollingFunction.SUM:
                expr = col.rolling_sum(
                    config.window_size, min_periods=config.min_periods, center=config.center
                )
            case RollingFunction.MEAN:
                expr = col.rolling_mean(
                    config.window_size, min_periods=config.min_periods, center=config.center
                )
            case RollingFunction.MIN:
                expr = col.rolling_min(
                    config.window_size, min_periods=config.min_periods, center=config.center
                )
            case RollingFunction.MAX:
                expr = col.rolling_max(
                    config.window_size, min_periods=config.min_periods, center=config.center
                )
            case RollingFunction.STD:
                expr = col.rolling_std(
                    config.window_size, min_periods=config.min_periods, center=config.center
                )
            case RollingFunction.VAR:
                expr = col.rolling_var(
                    config.window_size, min_periods=config.min_periods, center=config.center
                )
            case _:
                raise ValueError(f"Unknown rolling function: {config.function}")

        return df.with_columns(expr.alias(config.output_column))

    def _execute_arithmetic(self, df: pl.DataFrame, config: ArithmeticConfig) -> pl.DataFrame:
        """Arithmetic expression."""
        expr = self._parse_expression(config.expression)
        return df.with_columns(expr.alias(config.output_column))

    # =========================================================================
    # Nested Data
    # =========================================================================

    def _execute_explode(self, df: pl.DataFrame, config: ExplodeConfig) -> pl.DataFrame:
        """Explode list column."""
        return df.explode(config.column)

    def _execute_flatten(self, df: pl.DataFrame, config: FlattenConfig) -> pl.DataFrame:
        """Flatten nested struct column."""
        return df.unnest(config.column)

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _parse_expression(self, expr_str: str) -> pl.Expr:
        """
        Parse an expression string into a Polars expression.

        Supports a safe subset of expressions:
        - col('name') - column reference
        - lit(value) - literal value
        - Arithmetic: +, -, *, /, //, %, **
        - Comparisons: ==, !=, <, >, <=, >=
        - Boolean: &, |, ~
        """
        safe_namespace: dict[str, Any] = {
            "col": pl.col,
            "lit": pl.lit,
            "when": pl.when,
            "sum": pl.sum,
            "mean": pl.mean,
            "min": pl.min,
            "max": pl.max,
            "count": pl.count,
            "first": pl.first,
            "last": pl.last,
            "len": pl.len,
            "concat_str": pl.concat_str,
            "pl": pl,
        }

        try:
            result = eval(expr_str, {"__builtins__": {}}, safe_namespace)
            if isinstance(result, pl.Expr):
                return result
            else:
                return pl.lit(result)
        except Exception as e:
            raise ValueError(f"Invalid expression '{expr_str}': {e}")
