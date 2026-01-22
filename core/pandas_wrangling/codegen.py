"""Generate executable Python code from wrangling operations using Pandas."""

from typing import Any

from models.wrangling import Operation, OperationType


class PandasCodeGenerator:
    """Generates Python/Pandas code from operations."""

    def __init__(self, source_table: str):
        self.source_table = source_table

    def generate(self, operations: list[Operation]) -> str:
        """Generate complete Python code for a pipeline."""
        lines = [
            "import pandas as pd",
            "import numpy as np",
            "from pyiceberg.catalog import load_catalog",
            "",
            "# Load catalog and source table",
            "catalog = load_catalog('catalyst')",
            f"table = catalog.load_table('{self.source_table}')",
            "df = table.scan().to_pandas()",
            "",
            "# Apply transformations",
        ]

        for op in operations:
            if op.enabled:
                code = self._generate_operation(op)
                lines.append(code)

        lines.extend([
            "",
            "# Result is in 'df'",
            "print(df)",
        ])

        return "\n".join(lines)

    def _generate_operation(self, op: Operation) -> str:
        """Generate code for a single operation."""
        config = op.config

        match op.type:
            case OperationType.FILTER:
                return self._gen_filter(config)
            case OperationType.SELECT:
                return self._gen_select(config)
            case OperationType.HEAD:
                return f"df = df.head({config.get('n', 10)})"
            case OperationType.TAIL:
                return f"df = df.tail({config.get('n', 10)}).reset_index(drop=True)"
            case OperationType.SLICE:
                offset = config.get("offset", 0)
                length = config.get("length", 100)
                return f"df = df.iloc[{offset}:{offset + length}].reset_index(drop=True)"
            case OperationType.SAMPLE:
                return self._gen_sample(config)
            case OperationType.UNIQUE:
                return self._gen_unique(config)
            case OperationType.RENAME:
                return f"df = df.rename(columns={self._repr(config['mapping'])})"
            case OperationType.DROP:
                return f"df = df.drop(columns={self._repr(config['columns'])})"
            case OperationType.CAST:
                return self._gen_cast(config)
            case OperationType.WITH_COLUMN:
                return f"df[{self._repr(config['name'])}] = {config['expression']}"
            case OperationType.REORDER:
                return f"df = df[{self._repr(config['columns'])}]"
            case OperationType.SORT:
                return self._gen_sort(config)
            case OperationType.TOP_K:
                return self._gen_top_k(config)
            case OperationType.GROUP_BY:
                return self._gen_group_by(config)
            case OperationType.PIVOT:
                return self._gen_pivot(config)
            case OperationType.UNPIVOT:
                return self._gen_unpivot(config)
            case OperationType.JOIN:
                return self._gen_join(config)
            case OperationType.CONCAT:
                return self._gen_concat(config)
            case OperationType.STR_LOWER:
                return self._gen_str_op(config, "str.lower()")
            case OperationType.STR_UPPER:
                return self._gen_str_op(config, "str.upper()")
            case OperationType.STR_STRIP:
                return self._gen_str_strip(config)
            case OperationType.STR_REPLACE:
                return self._gen_str_replace(config)
            case OperationType.STR_EXTRACT:
                return self._gen_str_extract(config)
            case OperationType.STR_SPLIT:
                return self._gen_str_split(config)
            case OperationType.STR_CONTAINS:
                return self._gen_str_contains(config)
            case OperationType.STR_CONCAT:
                return self._gen_str_concat(config)
            case OperationType.DT_EXTRACT:
                return self._gen_dt_extract(config)
            case OperationType.DT_TRUNCATE:
                return self._gen_dt_truncate(config)
            case OperationType.DT_OFFSET:
                return self._gen_dt_offset(config)
            case OperationType.FILL_NULL:
                return self._gen_fill_null(config)
            case OperationType.DROP_NULLS:
                return self._gen_drop_nulls(config)
            case OperationType.WHEN_THEN:
                return self._gen_when_then(config)
            case OperationType.WINDOW:
                return self._gen_window(config)
            case OperationType.ROLLING:
                return self._gen_rolling(config)
            case OperationType.ARITHMETIC:
                return f"df[{self._repr(config['output_column'])}] = {config['expression']}"
            case OperationType.EXPLODE:
                return f"df = df.explode({self._repr(config['column'])}).reset_index(drop=True)"
            case OperationType.FLATTEN:
                return self._gen_flatten(config)
            case _:
                return f"# Unknown operation: {op.type}"

    def _repr(self, value: Any) -> str:
        """Get a proper Python repr for a value."""
        return repr(value)

    def _gen_filter(self, config: dict) -> str:
        """Generate filter code."""
        col = config["column"]
        op = config["operator"]
        value = config.get("value")
        value2 = config.get("value2")

        op_map = {
            "eq": f"df[{self._repr(col)}] == {self._repr(value)}",
            "ne": f"df[{self._repr(col)}] != {self._repr(value)}",
            "gt": f"df[{self._repr(col)}] > {self._repr(value)}",
            "gte": f"df[{self._repr(col)}] >= {self._repr(value)}",
            "lt": f"df[{self._repr(col)}] < {self._repr(value)}",
            "lte": f"df[{self._repr(col)}] <= {self._repr(value)}",
            "in": f"df[{self._repr(col)}].isin({self._repr(value)})",
            "not_in": f"~df[{self._repr(col)}].isin({self._repr(value)})",
            "contains": f"df[{self._repr(col)}].astype(str).str.contains({self._repr(value)}, regex=False, na=False)",
            "not_contains": f"~df[{self._repr(col)}].astype(str).str.contains({self._repr(value)}, regex=False, na=False)",
            "starts_with": f"df[{self._repr(col)}].astype(str).str.startswith({self._repr(value)}, na=False)",
            "ends_with": f"df[{self._repr(col)}].astype(str).str.endswith({self._repr(value)}, na=False)",
            "regex": f"df[{self._repr(col)}].astype(str).str.contains({self._repr(value)}, regex=True, na=False)",
            "is_null": f"df[{self._repr(col)}].isna()",
            "is_not_null": f"df[{self._repr(col)}].notna()",
            "between": f"(df[{self._repr(col)}] >= {self._repr(value)}) & (df[{self._repr(col)}] <= {self._repr(value2)})",
        }

        expr = op_map.get(op, f"# Unknown operator: {op}")
        return f"df = df[{expr}].reset_index(drop=True)"

    def _gen_select(self, config: dict) -> str:
        """Generate select code."""
        cols = config["columns"]
        return f"df = df[{self._repr(cols)}]"

    def _gen_sample(self, config: dict) -> str:
        """Generate sample code."""
        if config.get("n"):
            seed_arg = f", random_state={config['seed']}" if config.get("seed") else ""
            return f"df = df.sample(n={config['n']}{seed_arg}).reset_index(drop=True)"
        else:
            seed_arg = f", random_state={config['seed']}" if config.get("seed") else ""
            return f"df = df.sample(frac={config.get('fraction', 0.1)}{seed_arg}).reset_index(drop=True)"

    def _gen_unique(self, config: dict) -> str:
        """Generate unique code."""
        subset = config.get("columns")
        keep = config.get("keep", "first")
        keep_val = {"first": "first", "last": "last", "any": "first", "none": False}.get(keep, "first")
        if subset:
            return f"df = df.drop_duplicates(subset={self._repr(subset)}, keep={self._repr(keep_val)}).reset_index(drop=True)"
        return f"df = df.drop_duplicates(keep={self._repr(keep_val)}).reset_index(drop=True)"

    def _gen_cast(self, config: dict) -> str:
        """Generate cast code."""
        col = config["column"]
        dtype = config["dtype"]
        dtype_map = {
            "string": "str",
            "int32": "'int32'",
            "int64": "'int64'",
            "float32": "'float32'",
            "float64": "'float64'",
            "boolean": "'boolean'",
            "date": "# Date casting",
            "datetime": "# Datetime casting",
        }
        pd_dtype = dtype_map.get(dtype, "str")
        if dtype in ("date", "datetime"):
            return f"df[{self._repr(col)}] = pd.to_datetime(df[{self._repr(col)}])"
        return f"df[{self._repr(col)}] = df[{self._repr(col)}].astype({pd_dtype})"

    def _gen_sort(self, config: dict) -> str:
        """Generate sort code."""
        cols = config["columns"]
        desc = config.get("descending", False)
        nulls_last = config.get("nulls_last", True)

        if isinstance(desc, bool):
            ascending = [not desc] * len(cols)
        else:
            ascending = [not d for d in desc]

        na_pos = "last" if nulls_last else "first"
        return f"df = df.sort_values(by={self._repr(cols)}, ascending={ascending}, na_position={self._repr(na_pos)}).reset_index(drop=True)"

    def _gen_top_k(self, config: dict) -> str:
        """Generate top_k code."""
        k = config["k"]
        col = config["column"]
        desc = config.get("descending", True)
        if desc:
            return f"df = df.nlargest({k}, {self._repr(col)}).reset_index(drop=True)"
        else:
            return f"df = df.nsmallest({k}, {self._repr(col)}).reset_index(drop=True)"

    def _gen_group_by(self, config: dict) -> str:
        """Generate group_by code."""
        group_cols = config["group_columns"]
        aggs = config["aggregations"]

        lines = []
        agg_dict = {}

        for agg in aggs:
            col = agg["column"]
            func = agg["function"]
            alias = agg.get("alias", f"{col}_{func}")

            func_map = {
                "sum": "sum",
                "mean": "mean",
                "min": "min",
                "max": "max",
                "count": "count",
                "first": "first",
                "last": "last",
                "std": "std",
                "var": "var",
                "n_unique": "nunique",
                "list": "list",
                "median": "median",
            }
            pandas_func = func_map.get(func, "count")

            if col not in agg_dict:
                agg_dict[col] = []
            agg_dict[col].append((alias, pandas_func))

        # Build aggregation code
        agg_strs = []
        rename_map = {}
        for col, funcs in agg_dict.items():
            for alias, func in funcs:
                if func == "list":
                    agg_strs.append(f"{self._repr(alias)}: ({self._repr(col)}, list)")
                else:
                    agg_strs.append(f"{self._repr(alias)}: ({self._repr(col)}, {self._repr(func)})")

        agg_code = "{" + ", ".join(agg_strs) + "}"
        return f"df = df.groupby({self._repr(group_cols)}, as_index=False).agg(**{agg_code})"

    def _gen_pivot(self, config: dict) -> str:
        """Generate pivot code."""
        on = config["on"]
        index = config["index"]
        values = config["values"]
        agg = config.get("aggregate", "sum")
        return f"df = df.pivot_table(index={self._repr(index)}, columns={self._repr(on)}, values={self._repr(values)}, aggfunc={self._repr(agg)}).reset_index()"

    def _gen_unpivot(self, config: dict) -> str:
        """Generate unpivot code."""
        on = config["on"]
        index = config.get("index")
        var_name = config.get("variable_name", "variable")
        val_name = config.get("value_name", "value")
        return f"df = df.melt(id_vars={self._repr(index)}, value_vars={self._repr(on)}, var_name={self._repr(var_name)}, value_name={self._repr(val_name)})"

    def _gen_join(self, config: dict) -> str:
        """Generate join code."""
        right_table = config["right_table"]
        left_on = config["left_on"]
        right_on = config["right_on"]
        how = config.get("how", "inner")
        suffix = config.get("suffix", "_right")

        join_map = {
            "inner": "inner",
            "left": "left",
            "right": "right",
            "outer": "outer",
            "semi": "# semi join",
            "anti": "# anti join",
        }
        how_str = join_map.get(how, "inner")

        lines = [
            f"# Load right table",
            f"right_table = catalog.load_table({self._repr(right_table)})",
            f"right_df = right_table.scan().to_pandas()",
        ]

        if how == "semi":
            lines.append(f"df = df.merge(right_df[{self._repr(right_on)}].drop_duplicates(), left_on={self._repr(left_on)}, right_on={self._repr(right_on)}, how='inner')")
        elif how == "anti":
            lines.append(f"df = df.merge(right_df[{self._repr(right_on)}].drop_duplicates(), left_on={self._repr(left_on)}, right_on={self._repr(right_on)}, how='left', indicator=True)")
            lines.append(f"df = df[df['_merge'] == 'left_only'].drop(columns=['_merge'])")
        else:
            lines.append(f"df = df.merge(right_df, left_on={self._repr(left_on)}, right_on={self._repr(right_on)}, how={self._repr(how_str)}, suffixes=('', {self._repr(suffix)}))")

        return "\n".join(lines)

    def _gen_concat(self, config: dict) -> str:
        """Generate concat code."""
        tables = config["tables"]
        how = config.get("how", "vertical")
        axis = 0 if how == "vertical" else 1

        lines = ["# Load tables to concatenate"]
        for i, t in enumerate(tables):
            lines.append(f"table_{i} = catalog.load_table({self._repr(t)})")
            lines.append(f"df_{i} = table_{i}.scan().to_pandas()")
        df_list = ", ".join([f"df_{i}" for i in range(len(tables))])
        lines.append(f"df = pd.concat([df, {df_list}], axis={axis}, ignore_index=True)")
        return "\n".join(lines)

    def _gen_str_op(self, config: dict, method: str) -> str:
        """Generate string operation code."""
        col = config["column"]
        output = config.get("output_column", col)
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].astype(str).{method}"

    def _gen_str_strip(self, config: dict) -> str:
        """Generate str.strip code."""
        col = config["column"]
        output = config.get("output_column", col)
        chars = config.get("characters")
        if chars:
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].astype(str).str.strip({self._repr(chars)})"
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].astype(str).str.strip()"

    def _gen_str_replace(self, config: dict) -> str:
        """Generate str.replace code."""
        col = config["column"]
        pattern = config["pattern"]
        replacement = config["replacement"]
        literal = config.get("literal", False)
        output = config.get("output_column", col)
        regex = "False" if literal else "True"
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].astype(str).str.replace({self._repr(pattern)}, {self._repr(replacement)}, regex={regex})"

    def _gen_str_extract(self, config: dict) -> str:
        """Generate str.extract code."""
        col = config["column"]
        pattern = config["pattern"]
        output = config.get("output_column", f"{col}_extracted")
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].astype(str).str.extract({self._repr(pattern)}, expand=False)"

    def _gen_str_split(self, config: dict) -> str:
        """Generate str.split code."""
        col = config["column"]
        separator = config["separator"]
        output = config.get("output_column", f"{col}_split")
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].astype(str).str.split({self._repr(separator)})"

    def _gen_str_contains(self, config: dict) -> str:
        """Generate str.contains code."""
        col = config["column"]
        pattern = config["pattern"]
        literal = config.get("literal", False)
        output = config.get("output_column", f"{col}_contains")
        regex = "False" if literal else "True"
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].astype(str).str.contains({self._repr(pattern)}, regex={regex}, na=False)"

    def _gen_str_concat(self, config: dict) -> str:
        """Generate str concat code."""
        cols = config["columns"]
        sep = config.get("separator", "")
        output = config["output_column"]

        if len(cols) == 1:
            return f"df[{self._repr(output)}] = df[{self._repr(cols[0])}].astype(str)"

        first_col = cols[0]
        rest_cols = cols[1:]
        rest_list = ", ".join([f"df[{self._repr(c)}].astype(str)" for c in rest_cols])

        if sep:
            return f"df[{self._repr(output)}] = df[{self._repr(first_col)}].astype(str).str.cat([{rest_list}], sep={self._repr(sep)})"
        return f"df[{self._repr(output)}] = df[{self._repr(first_col)}].astype(str).str.cat([{rest_list}])"

    def _gen_dt_extract(self, config: dict) -> str:
        """Generate datetime extract code."""
        col = config["column"]
        component = config["component"]
        output = config.get("output_column", f"{col}_{component}")

        comp_map = {
            "year": "dt.year",
            "month": "dt.month",
            "day": "dt.day",
            "hour": "dt.hour",
            "minute": "dt.minute",
            "second": "dt.second",
            "weekday": "dt.weekday",
            "week": "dt.isocalendar().week",
            "day_of_year": "dt.dayofyear",
            "quarter": "dt.quarter",
        }
        method = comp_map.get(component, "dt.year")
        return f"df[{self._repr(output)}] = pd.to_datetime(df[{self._repr(col)}]).{method}"

    def _gen_dt_truncate(self, config: dict) -> str:
        """Generate datetime truncate code."""
        col = config["column"]
        every = config["every"]
        output = config.get("output_column", col)

        # Map Polars duration to pandas freq
        freq_map = {
            "1d": "D",
            "1h": "h",
            "1m": "min",
            "1s": "s",
            "1w": "W",
            "1mo": "ME",
        }
        freq = freq_map.get(every, every)
        return f"df[{self._repr(output)}] = pd.to_datetime(df[{self._repr(col)}]).dt.floor({self._repr(freq)})"

    def _gen_dt_offset(self, config: dict) -> str:
        """Generate datetime offset code."""
        col = config["column"]
        offset = config["offset"]
        output = config.get("output_column", col)
        return f"df[{self._repr(output)}] = pd.to_datetime(df[{self._repr(col)}]) + pd.DateOffset({offset})"

    def _gen_fill_null(self, config: dict) -> str:
        """Generate fill_null code."""
        col = config["column"]
        strategy = config.get("strategy", "value")
        value = config.get("value")
        output = config.get("output_column", col)

        if strategy == "value":
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].fillna({self._repr(value)})"
        elif strategy == "forward":
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].ffill()"
        elif strategy == "backward":
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].bfill()"
        elif strategy == "mean":
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].fillna(df[{self._repr(col)}].mean())"
        elif strategy == "min":
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].fillna(df[{self._repr(col)}].min())"
        elif strategy == "max":
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].fillna(df[{self._repr(col)}].max())"
        elif strategy == "zero":
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].fillna(0)"
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].fillna({self._repr(value)})"

    def _gen_drop_nulls(self, config: dict) -> str:
        """Generate drop_nulls code."""
        cols = config.get("columns")
        if cols:
            return f"df = df.dropna(subset={self._repr(cols)}).reset_index(drop=True)"
        return "df = df.dropna().reset_index(drop=True)"

    def _gen_when_then(self, config: dict) -> str:
        """Generate when-then code using np.select."""
        cases = config["cases"]
        otherwise = config.get("otherwise")
        output = config["output_column"]

        lines = []
        conditions = []
        choices = []

        for case in cases:
            conditions.append(case["when"])
            choices.append(self._repr(case["then"]))

        conditions_str = "[" + ", ".join(conditions) + "]"
        choices_str = "[" + ", ".join(choices) + "]"

        default = self._repr(otherwise) if otherwise is not None else "None"
        lines.append(f"conditions = {conditions_str}")
        lines.append(f"choices = {choices_str}")
        lines.append(f"df[{self._repr(output)}] = np.select(conditions, choices, default={default})")
        return "\n".join(lines)

    def _gen_window(self, config: dict) -> str:
        """Generate window function code."""
        col = config["column"]
        func = config["function"]
        partition_by = config.get("partition_by")
        output = config["output_column"]

        func_map = {
            "sum": "sum",
            "mean": "mean",
            "min": "min",
            "max": "max",
            "count": "count",
            "rank": "rank(method='min')",
            "dense_rank": "rank(method='dense')",
            "row_number": "cumcount() + 1",
        }
        pandas_func = func_map.get(func, "count")

        if partition_by:
            if func in ("rank", "dense_rank", "row_number"):
                return f"df[{self._repr(output)}] = df.groupby({self._repr(partition_by)})[{self._repr(col)}].{pandas_func}"
            return f"df[{self._repr(output)}] = df.groupby({self._repr(partition_by)})[{self._repr(col)}].transform({self._repr(pandas_func)})"
        else:
            if func in ("rank", "dense_rank"):
                return f"df[{self._repr(output)}] = df[{self._repr(col)}].{pandas_func}"
            elif func == "row_number":
                return f"df[{self._repr(output)}] = range(1, len(df) + 1)"
            return f"df[{self._repr(output)}] = df[{self._repr(col)}].{pandas_func}()"

    def _gen_rolling(self, config: dict) -> str:
        """Generate rolling function code."""
        col = config["column"]
        func = config["function"]
        window_size = config["window_size"]
        min_periods = config.get("min_periods")
        center = config.get("center", False)
        output = config["output_column"]

        func_map = {
            "sum": "sum",
            "mean": "mean",
            "min": "min",
            "max": "max",
            "std": "std",
            "var": "var",
        }
        func_name = func_map.get(func, "mean")

        min_arg = f", min_periods={min_periods}" if min_periods else ""
        center_arg = f", center={center}" if center else ""
        return f"df[{self._repr(output)}] = df[{self._repr(col)}].rolling({window_size}{min_arg}{center_arg}).{func_name}()"

    def _gen_flatten(self, config: dict) -> str:
        """Generate flatten/unnest code."""
        col = config["column"]
        lines = [
            f"# Flatten nested column {self._repr(col)}",
            f"if df[{self._repr(col)}].apply(lambda x: isinstance(x, dict)).any():",
            f"    flattened = pd.json_normalize(df[{self._repr(col)}])",
            f"    df = df.drop(columns=[{self._repr(col)}])",
            f"    df = pd.concat([df, flattened], axis=1)",
        ]
        return "\n".join(lines)
