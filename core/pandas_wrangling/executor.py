"""Execute Pandas operations on DataFrames."""

import re
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd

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


class PandasExecutor:
    """Executes Pandas operations on DataFrames."""

    def __init__(self, table_loader: Optional[Callable[[str], pd.DataFrame]] = None):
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

    def execute_operation(self, df: pd.DataFrame, operation: Operation) -> pd.DataFrame:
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
        df: pd.DataFrame,
        operations: list[Operation],
    ) -> pd.DataFrame:
        """Execute a pipeline of operations."""
        result = df
        for op in operations:
            if op.enabled:
                result = self.execute_operation(result, op)
        return result

    # =========================================================================
    # Selection & Filtering
    # =========================================================================

    def _execute_filter(self, df: pd.DataFrame, config: FilterConfig) -> pd.DataFrame:
        """Filter rows by condition."""
        col = df[config.column]

        match config.operator:
            case FilterOperator.EQ:
                mask = col == config.value
            case FilterOperator.NE:
                mask = col != config.value
            case FilterOperator.GT:
                mask = col > config.value
            case FilterOperator.GTE:
                mask = col >= config.value
            case FilterOperator.LT:
                mask = col < config.value
            case FilterOperator.LTE:
                mask = col <= config.value
            case FilterOperator.IN:
                mask = col.isin(config.value)
            case FilterOperator.NOT_IN:
                mask = ~col.isin(config.value)
            case FilterOperator.CONTAINS:
                mask = col.astype(str).str.contains(config.value, regex=False, na=False)
            case FilterOperator.NOT_CONTAINS:
                mask = ~col.astype(str).str.contains(config.value, regex=False, na=False)
            case FilterOperator.STARTS_WITH:
                mask = col.astype(str).str.startswith(config.value, na=False)
            case FilterOperator.ENDS_WITH:
                mask = col.astype(str).str.endswith(config.value, na=False)
            case FilterOperator.REGEX:
                mask = col.astype(str).str.contains(config.value, regex=True, na=False)
            case FilterOperator.IS_NULL:
                mask = col.isna()
            case FilterOperator.IS_NOT_NULL:
                mask = col.notna()
            case FilterOperator.BETWEEN:
                mask = (col >= config.value) & (col <= config.value2)
            case _:
                raise ValueError(f"Unknown filter operator: {config.operator}")

        return df[mask].reset_index(drop=True)

    def _execute_select(self, df: pd.DataFrame, config: SelectConfig) -> pd.DataFrame:
        """Select specific columns."""
        return df[config.columns].copy()

    def _execute_head(self, df: pd.DataFrame, config: HeadConfig) -> pd.DataFrame:
        """Get first N rows."""
        return df.head(config.n).copy()

    def _execute_tail(self, df: pd.DataFrame, config: TailConfig) -> pd.DataFrame:
        """Get last N rows."""
        return df.tail(config.n).reset_index(drop=True)

    def _execute_slice(self, df: pd.DataFrame, config: SliceConfig) -> pd.DataFrame:
        """Get rows by offset and length."""
        return df.iloc[config.offset : config.offset + config.length].reset_index(drop=True)

    def _execute_sample(self, df: pd.DataFrame, config: SampleConfig) -> pd.DataFrame:
        """Random sample of rows."""
        if config.n is not None:
            n = min(config.n, len(df))
            return df.sample(n=n, random_state=config.seed).reset_index(drop=True)
        elif config.fraction is not None:
            return df.sample(frac=config.fraction, random_state=config.seed).reset_index(drop=True)
        else:
            raise ValueError("Sample requires either n or fraction")

    def _execute_unique(self, df: pd.DataFrame, config: UniqueConfig) -> pd.DataFrame:
        """Remove duplicate rows."""
        subset = config.columns if config.columns else None
        keep_map = {"first": "first", "last": "last", "any": "first", "none": False}
        keep = keep_map.get(config.keep, "first")
        return df.drop_duplicates(subset=subset, keep=keep).reset_index(drop=True)

    # =========================================================================
    # Column Operations
    # =========================================================================

    def _execute_rename(self, df: pd.DataFrame, config: RenameConfig) -> pd.DataFrame:
        """Rename columns."""
        return df.rename(columns=config.mapping)

    def _execute_drop(self, df: pd.DataFrame, config: DropConfig) -> pd.DataFrame:
        """Drop columns."""
        return df.drop(columns=config.columns)

    def _execute_cast(self, df: pd.DataFrame, config: CastConfig) -> pd.DataFrame:
        """Cast column to different type."""
        dtype_map = {
            DataType.STRING: "string",
            DataType.INT32: "int32",
            DataType.INT64: "int64",
            DataType.FLOAT32: "float32",
            DataType.FLOAT64: "float64",
            DataType.BOOLEAN: "boolean",
            DataType.DATE: "datetime64[ns]",
            DataType.DATETIME: "datetime64[ns]",
        }
        target_dtype = dtype_map.get(config.dtype)
        if not target_dtype:
            raise ValueError(f"Unknown data type: {config.dtype}")

        result = df.copy()
        if config.dtype in (DataType.DATE, DataType.DATETIME):
            result[config.column] = pd.to_datetime(result[config.column])
        else:
            result[config.column] = result[config.column].astype(target_dtype)
        return result

    def _execute_with_column(self, df: pd.DataFrame, config: WithColumnConfig) -> pd.DataFrame:
        """Add or modify a column with an expression."""
        expr_result = self._evaluate_expression(df, config.expression)
        result = df.copy()
        result[config.name] = expr_result
        return result

    def _execute_reorder(self, df: pd.DataFrame, config: ReorderConfig) -> pd.DataFrame:
        """Reorder columns."""
        return df[config.columns].copy()

    # =========================================================================
    # Sorting
    # =========================================================================

    def _execute_sort(self, df: pd.DataFrame, config: SortConfig) -> pd.DataFrame:
        """Sort by columns."""
        descending = config.descending
        if isinstance(descending, bool):
            ascending = [not descending] * len(config.columns)
        else:
            ascending = [not d for d in descending]

        return df.sort_values(
            by=config.columns,
            ascending=ascending,
            na_position="last" if config.nulls_last else "first",
        ).reset_index(drop=True)

    def _execute_top_k(self, df: pd.DataFrame, config: TopKConfig) -> pd.DataFrame:
        """Get top K rows by column."""
        if config.descending:
            return df.nlargest(config.k, config.column).reset_index(drop=True)
        else:
            return df.nsmallest(config.k, config.column).reset_index(drop=True)

    # =========================================================================
    # Aggregations
    # =========================================================================

    def _execute_group_by(self, df: pd.DataFrame, config: GroupByConfig) -> pd.DataFrame:
        """Group by and aggregate."""
        agg_dict = {}

        for agg in config.aggregations:
            col = agg.column
            func = agg.function
            alias = agg.alias or f"{col}_{func.value}"

            func_map = {
                AggFunction.SUM: "sum",
                AggFunction.MEAN: "mean",
                AggFunction.MIN: "min",
                AggFunction.MAX: "max",
                AggFunction.COUNT: "count",
                AggFunction.FIRST: "first",
                AggFunction.LAST: "last",
                AggFunction.STD: "std",
                AggFunction.VAR: "var",
                AggFunction.N_UNIQUE: "nunique",
                AggFunction.LIST: list,
                AggFunction.MEDIAN: "median",
            }

            pandas_func = func_map.get(func)
            if pandas_func is None:
                raise ValueError(f"Unknown aggregation function: {func}")

            if col not in agg_dict:
                agg_dict[col] = []
            agg_dict[col].append((alias, pandas_func))

        # Build aggregation spec for pandas
        agg_spec = {}
        for col, funcs in agg_dict.items():
            agg_spec[col] = [(alias, func) for alias, func in funcs]

        grouped = df.groupby(config.group_columns, as_index=False)

        # Perform aggregations
        result_frames = []
        for col, funcs in agg_dict.items():
            for alias, func in funcs:
                if func == list:
                    agg_result = grouped[col].agg(list)
                    agg_result.columns = config.group_columns + [alias]
                else:
                    agg_result = grouped[col].agg(func)
                    agg_result.columns = config.group_columns + [alias]
                result_frames.append(agg_result)

        # Merge all aggregation results
        if result_frames:
            result = result_frames[0]
            for frame in result_frames[1:]:
                result = result.merge(frame, on=config.group_columns, how="outer")
            return result

        return grouped.first()

    def _execute_pivot(self, df: pd.DataFrame, config: PivotConfig) -> pd.DataFrame:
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

        result = df.pivot_table(
            index=config.index,
            columns=config.on,
            values=config.values,
            aggfunc=agg_func,
        ).reset_index()

        # Flatten column names if MultiIndex
        if isinstance(result.columns, pd.MultiIndex):
            result.columns = [
                "_".join(str(c) for c in col).strip("_") if isinstance(col, tuple) else col
                for col in result.columns
            ]

        return result

    def _execute_unpivot(self, df: pd.DataFrame, config: UnpivotConfig) -> pd.DataFrame:
        """Unpivot/melt table."""
        return df.melt(
            id_vars=config.index,
            value_vars=config.on,
            var_name=config.variable_name,
            value_name=config.value_name,
        )

    # =========================================================================
    # Joins
    # =========================================================================

    def _execute_join(self, df: pd.DataFrame, config: JoinConfig) -> pd.DataFrame:
        """Join with another table."""
        if not self.table_loader:
            raise ValueError("Table loader not configured for join operations")

        right_df = self.table_loader(config.right_table)

        join_map = {
            JoinType.INNER: "inner",
            JoinType.LEFT: "left",
            JoinType.RIGHT: "right",
            JoinType.OUTER: "outer",
            JoinType.SEMI: "inner",  # Will filter after
            JoinType.ANTI: "left",  # Will filter after
        }
        how = join_map.get(config.how, "inner")

        # Handle semi and anti joins
        if config.how == JoinType.SEMI:
            merged = df.merge(
                right_df[config.right_on].drop_duplicates(),
                left_on=config.left_on,
                right_on=config.right_on,
                how="inner",
            )
            # Drop the right columns
            cols_to_drop = [c for c in merged.columns if c in config.right_on and c not in config.left_on]
            return merged.drop(columns=cols_to_drop)
        elif config.how == JoinType.ANTI:
            merged = df.merge(
                right_df[config.right_on].drop_duplicates(),
                left_on=config.left_on,
                right_on=config.right_on,
                how="left",
                indicator=True,
            )
            result = merged[merged["_merge"] == "left_only"].drop(columns=["_merge"])
            cols_to_drop = [c for c in result.columns if c in config.right_on and c not in config.left_on]
            return result.drop(columns=cols_to_drop, errors="ignore")

        return df.merge(
            right_df,
            left_on=config.left_on,
            right_on=config.right_on,
            how=how,
            suffixes=("", config.suffix),
        )

    def _execute_concat(self, df: pd.DataFrame, config: ConcatConfig) -> pd.DataFrame:
        """Concatenate with other tables."""
        if not self.table_loader:
            raise ValueError("Table loader not configured for concat operations")

        dfs = [df] + [self.table_loader(t) for t in config.tables]

        if config.how == "vertical":
            return pd.concat(dfs, axis=0, ignore_index=True)
        elif config.how == "horizontal":
            return pd.concat(dfs, axis=1)
        elif config.how == "diagonal":
            return pd.concat(dfs, axis=0, ignore_index=True)  # Same as vertical with different alignment
        else:
            return pd.concat(dfs, axis=0, ignore_index=True)

    # =========================================================================
    # String Operations
    # =========================================================================

    def _execute_str_lower(self, df: pd.DataFrame, config: StrLowerConfig) -> pd.DataFrame:
        """Convert string to lowercase."""
        output = config.output_column or config.column
        result = df.copy()
        result[output] = result[config.column].astype(str).str.lower()
        return result

    def _execute_str_upper(self, df: pd.DataFrame, config: StrUpperConfig) -> pd.DataFrame:
        """Convert string to uppercase."""
        output = config.output_column or config.column
        result = df.copy()
        result[output] = result[config.column].astype(str).str.upper()
        return result

    def _execute_str_strip(self, df: pd.DataFrame, config: StrStripConfig) -> pd.DataFrame:
        """Strip whitespace from string."""
        output = config.output_column or config.column
        result = df.copy()
        if config.characters:
            result[output] = result[config.column].astype(str).str.strip(config.characters)
        else:
            result[output] = result[config.column].astype(str).str.strip()
        return result

    def _execute_str_replace(self, df: pd.DataFrame, config: StrReplaceConfig) -> pd.DataFrame:
        """Replace pattern in string."""
        output = config.output_column or config.column
        result = df.copy()
        result[output] = result[config.column].astype(str).str.replace(
            config.pattern,
            config.replacement,
            regex=not config.literal,
        )
        return result

    def _execute_str_extract(self, df: pd.DataFrame, config: StrExtractConfig) -> pd.DataFrame:
        """Extract with regex."""
        output = config.output_column or f"{config.column}_extracted"
        result = df.copy()
        extracted = result[config.column].astype(str).str.extract(config.pattern, expand=False)
        if isinstance(extracted, pd.DataFrame):
            # Multiple groups - take the specified one
            result[output] = extracted.iloc[:, config.group_index - 1] if config.group_index <= len(extracted.columns) else extracted.iloc[:, 0]
        else:
            result[output] = extracted
        return result

    def _execute_str_split(self, df: pd.DataFrame, config: StrSplitConfig) -> pd.DataFrame:
        """Split string by separator."""
        output = config.output_column or f"{config.column}_split"
        result = df.copy()
        result[output] = result[config.column].astype(str).str.split(config.separator)
        return result

    def _execute_str_contains(self, df: pd.DataFrame, config: StrContainsConfig) -> pd.DataFrame:
        """Check if string contains pattern."""
        output = config.output_column or f"{config.column}_contains"
        result = df.copy()
        result[output] = result[config.column].astype(str).str.contains(
            config.pattern,
            regex=not config.literal,
            na=False,
        )
        return result

    def _execute_str_concat(self, df: pd.DataFrame, config: StrConcatConfig) -> pd.DataFrame:
        """Concatenate string columns."""
        result = df.copy()
        cols = [result[c].astype(str) for c in config.columns]
        if config.separator:
            result[config.output_column] = cols[0].str.cat(cols[1:], sep=config.separator)
        else:
            result[config.output_column] = cols[0].str.cat(cols[1:])
        return result

    # =========================================================================
    # DateTime Operations
    # =========================================================================

    def _execute_dt_extract(self, df: pd.DataFrame, config: DtExtractConfig) -> pd.DataFrame:
        """Extract datetime component."""
        output = config.output_column or f"{config.column}_{config.component.value}"
        result = df.copy()
        dt_col = pd.to_datetime(result[config.column])

        match config.component:
            case DateTimeComponent.YEAR:
                result[output] = dt_col.dt.year
            case DateTimeComponent.MONTH:
                result[output] = dt_col.dt.month
            case DateTimeComponent.DAY:
                result[output] = dt_col.dt.day
            case DateTimeComponent.HOUR:
                result[output] = dt_col.dt.hour
            case DateTimeComponent.MINUTE:
                result[output] = dt_col.dt.minute
            case DateTimeComponent.SECOND:
                result[output] = dt_col.dt.second
            case DateTimeComponent.WEEKDAY:
                result[output] = dt_col.dt.weekday
            case DateTimeComponent.WEEK:
                result[output] = dt_col.dt.isocalendar().week
            case DateTimeComponent.DAY_OF_YEAR:
                result[output] = dt_col.dt.dayofyear
            case DateTimeComponent.QUARTER:
                result[output] = dt_col.dt.quarter
            case _:
                raise ValueError(f"Unknown datetime component: {config.component}")

        return result

    def _execute_dt_truncate(self, df: pd.DataFrame, config: DtTruncateConfig) -> pd.DataFrame:
        """Truncate datetime to interval."""
        output = config.output_column or config.column
        result = df.copy()
        dt_col = pd.to_datetime(result[config.column])

        # Parse Polars-style duration string (e.g., "1d", "1h", "1mo")
        freq = self._parse_duration_to_freq(config.every)
        result[output] = dt_col.dt.floor(freq)
        return result

    def _execute_dt_offset(self, df: pd.DataFrame, config: DtOffsetConfig) -> pd.DataFrame:
        """Offset datetime by duration."""
        output = config.output_column or config.column
        result = df.copy()
        dt_col = pd.to_datetime(result[config.column])

        offset = self._parse_duration_to_offset(config.offset)
        result[output] = dt_col + offset
        return result

    # =========================================================================
    # Null Handling
    # =========================================================================

    def _execute_fill_null(self, df: pd.DataFrame, config: FillNullConfig) -> pd.DataFrame:
        """Fill null values."""
        output = config.output_column or config.column
        result = df.copy()
        col = result[config.column]

        match config.strategy:
            case FillNullStrategy.VALUE:
                result[output] = col.fillna(config.value)
            case FillNullStrategy.FORWARD:
                result[output] = col.ffill()
            case FillNullStrategy.BACKWARD:
                result[output] = col.bfill()
            case FillNullStrategy.MEAN:
                result[output] = col.fillna(col.mean())
            case FillNullStrategy.MIN:
                result[output] = col.fillna(col.min())
            case FillNullStrategy.MAX:
                result[output] = col.fillna(col.max())
            case FillNullStrategy.ZERO:
                result[output] = col.fillna(0)
            case _:
                raise ValueError(f"Unknown fill null strategy: {config.strategy}")

        return result

    def _execute_drop_nulls(self, df: pd.DataFrame, config: DropNullsConfig) -> pd.DataFrame:
        """Drop rows with null values."""
        return df.dropna(subset=config.columns).reset_index(drop=True)

    # =========================================================================
    # Expressions
    # =========================================================================

    def _execute_when_then(self, df: pd.DataFrame, config: WhenThenConfig) -> pd.DataFrame:
        """Conditional logic (CASE WHEN)."""
        if not config.cases:
            raise ValueError("When-then requires at least one case")

        result = df.copy()

        # Start with the otherwise value
        if config.otherwise is not None:
            output = pd.Series([config.otherwise] * len(df), index=df.index)
        else:
            output = pd.Series([None] * len(df), index=df.index)

        # Apply conditions in reverse order (last match wins, but we go first match)
        for case in reversed(config.cases):
            condition = self._evaluate_condition(df, case.when)
            output = output.where(~condition, case.then)

        result[config.output_column] = output
        return result

    def _execute_window(self, df: pd.DataFrame, config: WindowConfig) -> pd.DataFrame:
        """Window function."""
        result = df.copy()
        col = result[config.column]

        if config.partition_by:
            grouped = result.groupby(config.partition_by)

            match config.function:
                case WindowFunction.SUM:
                    result[config.output_column] = grouped[config.column].transform("sum")
                case WindowFunction.MEAN:
                    result[config.output_column] = grouped[config.column].transform("mean")
                case WindowFunction.MIN:
                    result[config.output_column] = grouped[config.column].transform("min")
                case WindowFunction.MAX:
                    result[config.output_column] = grouped[config.column].transform("max")
                case WindowFunction.COUNT:
                    result[config.output_column] = grouped[config.column].transform("count")
                case WindowFunction.RANK:
                    result[config.output_column] = grouped[config.column].rank(method="min")
                case WindowFunction.DENSE_RANK:
                    result[config.output_column] = grouped[config.column].rank(method="dense")
                case WindowFunction.ROW_NUMBER:
                    result[config.output_column] = grouped.cumcount() + 1
                case _:
                    raise ValueError(f"Unknown window function: {config.function}")
        else:
            match config.function:
                case WindowFunction.SUM:
                    result[config.output_column] = col.sum()
                case WindowFunction.MEAN:
                    result[config.output_column] = col.mean()
                case WindowFunction.MIN:
                    result[config.output_column] = col.min()
                case WindowFunction.MAX:
                    result[config.output_column] = col.max()
                case WindowFunction.COUNT:
                    result[config.output_column] = col.count()
                case WindowFunction.RANK:
                    result[config.output_column] = col.rank(method="min")
                case WindowFunction.DENSE_RANK:
                    result[config.output_column] = col.rank(method="dense")
                case WindowFunction.ROW_NUMBER:
                    result[config.output_column] = range(1, len(df) + 1)
                case _:
                    raise ValueError(f"Unknown window function: {config.function}")

        return result

    def _execute_rolling(self, df: pd.DataFrame, config: RollingConfig) -> pd.DataFrame:
        """Rolling calculation."""
        result = df.copy()
        col = result[config.column]

        rolling = col.rolling(
            window=config.window_size,
            min_periods=config.min_periods or 1,
            center=config.center,
        )

        match config.function:
            case RollingFunction.SUM:
                result[config.output_column] = rolling.sum()
            case RollingFunction.MEAN:
                result[config.output_column] = rolling.mean()
            case RollingFunction.MIN:
                result[config.output_column] = rolling.min()
            case RollingFunction.MAX:
                result[config.output_column] = rolling.max()
            case RollingFunction.STD:
                result[config.output_column] = rolling.std()
            case RollingFunction.VAR:
                result[config.output_column] = rolling.var()
            case _:
                raise ValueError(f"Unknown rolling function: {config.function}")

        return result

    def _execute_arithmetic(self, df: pd.DataFrame, config: ArithmeticConfig) -> pd.DataFrame:
        """Arithmetic expression."""
        result = df.copy()
        result[config.output_column] = self._evaluate_expression(df, config.expression)
        return result

    # =========================================================================
    # Nested Data
    # =========================================================================

    def _execute_explode(self, df: pd.DataFrame, config: ExplodeConfig) -> pd.DataFrame:
        """Explode list column."""
        return df.explode(config.column).reset_index(drop=True)

    def _execute_flatten(self, df: pd.DataFrame, config: FlattenConfig) -> pd.DataFrame:
        """Flatten nested struct/dict column."""
        result = df.copy()
        # If the column contains dicts, normalize them
        if result[config.column].apply(lambda x: isinstance(x, dict)).any():
            flattened = pd.json_normalize(result[config.column])
            result = result.drop(columns=[config.column])
            result = pd.concat([result, flattened], axis=1)
        return result

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _evaluate_expression(self, df: pd.DataFrame, expr_str: str) -> pd.Series:
        """
        Evaluate an expression string in the context of a DataFrame.

        Supports a safe subset of operations:
        - Column references: col('name') or df['name']
        - Arithmetic: +, -, *, /, //, %, **
        - Comparisons: ==, !=, <, >, <=, >=
        - Boolean: &, |, ~
        """
        # Create a safe namespace with column access
        safe_namespace: dict[str, Any] = {
            "col": lambda name: df[name],
            "lit": lambda val: pd.Series([val] * len(df), index=df.index),
            "np": np,
            "pd": pd,
        }

        # Add all columns as variables
        for col_name in df.columns:
            safe_namespace[col_name] = df[col_name]

        try:
            result = eval(expr_str, {"__builtins__": {}}, safe_namespace)
            if isinstance(result, pd.Series):
                return result
            else:
                return pd.Series([result] * len(df), index=df.index)
        except Exception as e:
            raise ValueError(f"Invalid expression '{expr_str}': {e}")

    def _evaluate_condition(self, df: pd.DataFrame, condition_str: str) -> pd.Series:
        """Evaluate a condition string to a boolean Series."""
        return self._evaluate_expression(df, condition_str).astype(bool)

    def _parse_duration_to_freq(self, duration: str) -> str:
        """Convert Polars-style duration to pandas frequency string."""
        # Common mappings
        mapping = {
            "1d": "D",
            "1h": "h",
            "1m": "min",
            "1s": "s",
            "1w": "W",
            "1mo": "ME",
            "1y": "YE",
        }
        if duration in mapping:
            return mapping[duration]

        # Try to parse more complex durations
        match = re.match(r"(\d+)([a-z]+)", duration)
        if match:
            num, unit = match.groups()
            unit_map = {
                "d": "D",
                "h": "h",
                "m": "min",
                "s": "s",
                "w": "W",
                "mo": "ME",
                "y": "YE",
            }
            if unit in unit_map:
                return f"{num}{unit_map[unit]}"

        return duration  # Return as-is, might work

    def _parse_duration_to_offset(self, duration: str) -> pd.DateOffset:
        """Convert Polars-style duration to pandas DateOffset."""
        match = re.match(r"(-?\d+)([a-z]+)", duration)
        if not match:
            raise ValueError(f"Invalid duration format: {duration}")

        num = int(match.group(1))
        unit = match.group(2)

        offset_map = {
            "d": pd.DateOffset(days=num),
            "h": pd.DateOffset(hours=num),
            "m": pd.DateOffset(minutes=num),
            "s": pd.DateOffset(seconds=num),
            "w": pd.DateOffset(weeks=num),
            "mo": pd.DateOffset(months=num),
            "y": pd.DateOffset(years=num),
        }

        if unit in offset_map:
            return offset_map[unit]

        raise ValueError(f"Unknown duration unit: {unit}")
