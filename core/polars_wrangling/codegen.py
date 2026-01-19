"""Generate executable Python code from wrangling operations."""

from typing import Any

from models.wrangling import Operation, OperationType


class CodeGenerator:
    """Generates Python/Polars code from operations."""

    def __init__(self, source_table: str):
        self.source_table = source_table

    def generate(self, operations: list[Operation]) -> str:
        """Generate complete Python code for a pipeline."""
        lines = [
            "import polars as pl",
            "from pyiceberg.catalog import load_catalog",
            "",
            "# Load catalog and source table",
            "catalog = load_catalog('catalyst')",
            f"table = catalog.load_table('{self.source_table}')",
            "df = pl.from_arrow(table.scan().to_arrow())",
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
                return f"df = df.tail({config.get('n', 10)})"
            case OperationType.SLICE:
                return f"df = df.slice({config.get('offset', 0)}, {config.get('length', 100)})"
            case OperationType.SAMPLE:
                return self._gen_sample(config)
            case OperationType.UNIQUE:
                return self._gen_unique(config)
            case OperationType.RENAME:
                return f"df = df.rename({self._repr(config['mapping'])})"
            case OperationType.DROP:
                return f"df = df.drop({self._repr(config['columns'])})"
            case OperationType.CAST:
                return self._gen_cast(config)
            case OperationType.WITH_COLUMN:
                return f"df = df.with_columns({config['expression']}.alias({self._repr(config['name'])}))"
            case OperationType.REORDER:
                return f"df = df.select({self._repr(config['columns'])})"
            case OperationType.SORT:
                return self._gen_sort(config)
            case OperationType.TOP_K:
                return f"df = df.top_k({config['k']}, by={self._repr(config['column'])}, descending={config.get('descending', True)})"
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
                return self._gen_str_op(config, "str.to_lowercase()")
            case OperationType.STR_UPPER:
                return self._gen_str_op(config, "str.to_uppercase()")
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
                return f"df = df.with_columns(({config['expression']}).alias({self._repr(config['output_column'])}))"
            case OperationType.EXPLODE:
                return f"df = df.explode({self._repr(config['column'])})"
            case OperationType.FLATTEN:
                return f"df = df.unnest({self._repr(config['column'])})"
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
            "eq": f"pl.col({self._repr(col)}) == {self._repr(value)}",
            "ne": f"pl.col({self._repr(col)}) != {self._repr(value)}",
            "gt": f"pl.col({self._repr(col)}) > {self._repr(value)}",
            "gte": f"pl.col({self._repr(col)}) >= {self._repr(value)}",
            "lt": f"pl.col({self._repr(col)}) < {self._repr(value)}",
            "lte": f"pl.col({self._repr(col)}) <= {self._repr(value)}",
            "in": f"pl.col({self._repr(col)}).is_in({self._repr(value)})",
            "not_in": f"~pl.col({self._repr(col)}).is_in({self._repr(value)})",
            "contains": f"pl.col({self._repr(col)}).str.contains({self._repr(value)}, literal=True)",
            "not_contains": f"~pl.col({self._repr(col)}).str.contains({self._repr(value)}, literal=True)",
            "starts_with": f"pl.col({self._repr(col)}).str.starts_with({self._repr(value)})",
            "ends_with": f"pl.col({self._repr(col)}).str.ends_with({self._repr(value)})",
            "regex": f"pl.col({self._repr(col)}).str.contains({self._repr(value)})",
            "is_null": f"pl.col({self._repr(col)}).is_null()",
            "is_not_null": f"pl.col({self._repr(col)}).is_not_null()",
            "between": f"(pl.col({self._repr(col)}) >= {self._repr(value)}) & (pl.col({self._repr(col)}) <= {self._repr(value2)})",
        }

        expr = op_map.get(op, f"# Unknown operator: {op}")
        return f"df = df.filter({expr})"

    def _gen_select(self, config: dict) -> str:
        """Generate select code."""
        cols = config["columns"]
        return f"df = df.select({self._repr(cols)})"

    def _gen_sample(self, config: dict) -> str:
        """Generate sample code."""
        if config.get("n"):
            seed_arg = f", seed={config['seed']}" if config.get("seed") else ""
            return f"df = df.sample(n={config['n']}{seed_arg})"
        else:
            seed_arg = f", seed={config['seed']}" if config.get("seed") else ""
            return f"df = df.sample(fraction={config.get('fraction', 0.1)}{seed_arg})"

    def _gen_unique(self, config: dict) -> str:
        """Generate unique code."""
        subset = config.get("columns")
        keep = config.get("keep", "first")
        if subset:
            return f"df = df.unique(subset={self._repr(subset)}, keep={self._repr(keep)})"
        return f"df = df.unique(keep={self._repr(keep)})"

    def _gen_cast(self, config: dict) -> str:
        """Generate cast code."""
        col = config["column"]
        dtype = config["dtype"]
        dtype_map = {
            "string": "pl.Utf8",
            "int32": "pl.Int32",
            "int64": "pl.Int64",
            "float32": "pl.Float32",
            "float64": "pl.Float64",
            "boolean": "pl.Boolean",
            "date": "pl.Date",
            "datetime": "pl.Datetime",
        }
        pl_dtype = dtype_map.get(dtype, "pl.Utf8")
        return f"df = df.with_columns(pl.col({self._repr(col)}).cast({pl_dtype}))"

    def _gen_sort(self, config: dict) -> str:
        """Generate sort code."""
        cols = config["columns"]
        desc = config.get("descending", False)
        nulls_last = config.get("nulls_last", True)
        return f"df = df.sort({self._repr(cols)}, descending={self._repr(desc)}, nulls_last={nulls_last})"

    def _gen_group_by(self, config: dict) -> str:
        """Generate group_by code."""
        group_cols = config["group_columns"]
        aggs = config["aggregations"]

        agg_exprs = []
        for agg in aggs:
            col = agg["column"]
            func = agg["function"]
            alias = agg.get("alias", f"{col}_{func}")

            func_map = {
                "sum": "sum()",
                "mean": "mean()",
                "min": "min()",
                "max": "max()",
                "count": "count()",
                "first": "first()",
                "last": "last()",
                "std": "std()",
                "var": "var()",
                "n_unique": "n_unique()",
                "list": "implode()",
                "median": "median()",
            }
            func_call = func_map.get(func, "count()")
            agg_exprs.append(f"pl.col({self._repr(col)}).{func_call}.alias({self._repr(alias)})")

        aggs_str = ",\n        ".join(agg_exprs)
        return f"df = df.group_by({self._repr(group_cols)}).agg([\n        {aggs_str}\n    ])"

    def _gen_pivot(self, config: dict) -> str:
        """Generate pivot code."""
        on = config["on"]
        index = config["index"]
        values = config["values"]
        agg = config.get("aggregate", "sum")
        return f"df = df.pivot(on={self._repr(on)}, index={self._repr(index)}, values={self._repr(values)}, aggregate_function={self._repr(agg)})"

    def _gen_unpivot(self, config: dict) -> str:
        """Generate unpivot code."""
        on = config["on"]
        index = config.get("index")
        var_name = config.get("variable_name", "variable")
        val_name = config.get("value_name", "value")
        index_arg = f", index={self._repr(index)}" if index else ""
        return f"df = df.unpivot(on={self._repr(on)}{index_arg}, variable_name={self._repr(var_name)}, value_name={self._repr(val_name)})"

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
            "outer": "full",
            "semi": "semi",
            "anti": "anti",
        }
        how_str = join_map.get(how, "inner")

        return f"""# Load right table
right_table = catalog.load_table({self._repr(right_table)})
right_df = pl.from_arrow(right_table.scan().to_arrow())
df = df.join(right_df, left_on={self._repr(left_on)}, right_on={self._repr(right_on)}, how={self._repr(how_str)}, suffix={self._repr(suffix)})"""

    def _gen_concat(self, config: dict) -> str:
        """Generate concat code."""
        tables = config["tables"]
        how = config.get("how", "vertical")
        lines = ["# Load tables to concatenate"]
        for i, t in enumerate(tables):
            lines.append(f"table_{i} = catalog.load_table({self._repr(t)})")
            lines.append(f"df_{i} = pl.from_arrow(table_{i}.scan().to_arrow())")
        df_list = ", ".join([f"df_{i}" for i in range(len(tables))])
        lines.append(f"df = pl.concat([df, {df_list}], how={self._repr(how)})")
        return "\n".join(lines)

    def _gen_str_op(self, config: dict, method: str) -> str:
        """Generate string operation code."""
        col = config["column"]
        output = config.get("output_column", col)
        return f"df = df.with_columns(pl.col({self._repr(col)}).{method}.alias({self._repr(output)}))"

    def _gen_str_strip(self, config: dict) -> str:
        """Generate str.strip code."""
        col = config["column"]
        output = config.get("output_column", col)
        chars = config.get("characters")
        if chars:
            return f"df = df.with_columns(pl.col({self._repr(col)}).str.strip_chars({self._repr(chars)}).alias({self._repr(output)}))"
        return f"df = df.with_columns(pl.col({self._repr(col)}).str.strip_chars().alias({self._repr(output)}))"

    def _gen_str_replace(self, config: dict) -> str:
        """Generate str.replace code."""
        col = config["column"]
        pattern = config["pattern"]
        replacement = config["replacement"]
        literal = config.get("literal", False)
        output = config.get("output_column", col)
        return f"df = df.with_columns(pl.col({self._repr(col)}).str.replace_all({self._repr(pattern)}, {self._repr(replacement)}, literal={literal}).alias({self._repr(output)}))"

    def _gen_str_extract(self, config: dict) -> str:
        """Generate str.extract code."""
        col = config["column"]
        pattern = config["pattern"]
        group_idx = config.get("group_index", 1)
        output = config.get("output_column", f"{col}_extracted")
        return f"df = df.with_columns(pl.col({self._repr(col)}).str.extract({self._repr(pattern)}, {group_idx}).alias({self._repr(output)}))"

    def _gen_str_split(self, config: dict) -> str:
        """Generate str.split code."""
        col = config["column"]
        separator = config["separator"]
        output = config.get("output_column", f"{col}_split")
        return f"df = df.with_columns(pl.col({self._repr(col)}).str.split({self._repr(separator)}).alias({self._repr(output)}))"

    def _gen_str_contains(self, config: dict) -> str:
        """Generate str.contains code."""
        col = config["column"]
        pattern = config["pattern"]
        literal = config.get("literal", False)
        output = config.get("output_column", f"{col}_contains")
        return f"df = df.with_columns(pl.col({self._repr(col)}).str.contains({self._repr(pattern)}, literal={literal}).alias({self._repr(output)}))"

    def _gen_str_concat(self, config: dict) -> str:
        """Generate str concat code."""
        cols = config["columns"]
        sep = config.get("separator", "")
        output = config["output_column"]
        cols_str = ", ".join([f"pl.col({self._repr(c)}).cast(pl.Utf8)" for c in cols])
        if sep:
            return f"df = df.with_columns(pl.concat_str([{cols_str}], separator={self._repr(sep)}).alias({self._repr(output)}))"
        return f"df = df.with_columns(pl.concat_str([{cols_str}]).alias({self._repr(output)}))"

    def _gen_dt_extract(self, config: dict) -> str:
        """Generate datetime extract code."""
        col = config["column"]
        component = config["component"]
        output = config.get("output_column", f"{col}_{component}")

        comp_map = {
            "year": "dt.year()",
            "month": "dt.month()",
            "day": "dt.day()",
            "hour": "dt.hour()",
            "minute": "dt.minute()",
            "second": "dt.second()",
            "weekday": "dt.weekday()",
            "week": "dt.week()",
            "day_of_year": "dt.ordinal_day()",
            "quarter": "dt.quarter()",
        }
        method = comp_map.get(component, "dt.year()")
        return f"df = df.with_columns(pl.col({self._repr(col)}).{method}.alias({self._repr(output)}))"

    def _gen_dt_truncate(self, config: dict) -> str:
        """Generate datetime truncate code."""
        col = config["column"]
        every = config["every"]
        output = config.get("output_column", col)
        return f"df = df.with_columns(pl.col({self._repr(col)}).dt.truncate({self._repr(every)}).alias({self._repr(output)}))"

    def _gen_dt_offset(self, config: dict) -> str:
        """Generate datetime offset code."""
        col = config["column"]
        offset = config["offset"]
        output = config.get("output_column", col)
        return f"df = df.with_columns(pl.col({self._repr(col)}).dt.offset_by({self._repr(offset)}).alias({self._repr(output)}))"

    def _gen_fill_null(self, config: dict) -> str:
        """Generate fill_null code."""
        col = config["column"]
        strategy = config.get("strategy", "value")
        value = config.get("value")
        output = config.get("output_column", col)

        if strategy == "value":
            return f"df = df.with_columns(pl.col({self._repr(col)}).fill_null({self._repr(value)}).alias({self._repr(output)}))"
        elif strategy == "forward":
            return f"df = df.with_columns(pl.col({self._repr(col)}).forward_fill().alias({self._repr(output)}))"
        elif strategy == "backward":
            return f"df = df.with_columns(pl.col({self._repr(col)}).backward_fill().alias({self._repr(output)}))"
        elif strategy == "mean":
            return f"df = df.with_columns(pl.col({self._repr(col)}).fill_null(pl.col({self._repr(col)}).mean()).alias({self._repr(output)}))"
        elif strategy == "min":
            return f"df = df.with_columns(pl.col({self._repr(col)}).fill_null(pl.col({self._repr(col)}).min()).alias({self._repr(output)}))"
        elif strategy == "max":
            return f"df = df.with_columns(pl.col({self._repr(col)}).fill_null(pl.col({self._repr(col)}).max()).alias({self._repr(output)}))"
        elif strategy == "zero":
            return f"df = df.with_columns(pl.col({self._repr(col)}).fill_null(0).alias({self._repr(output)}))"
        return f"df = df.with_columns(pl.col({self._repr(col)}).fill_null({self._repr(value)}).alias({self._repr(output)}))"

    def _gen_drop_nulls(self, config: dict) -> str:
        """Generate drop_nulls code."""
        cols = config.get("columns")
        if cols:
            return f"df = df.drop_nulls(subset={self._repr(cols)})"
        return "df = df.drop_nulls()"

    def _gen_when_then(self, config: dict) -> str:
        """Generate when-then code."""
        cases = config["cases"]
        otherwise = config.get("otherwise")
        output = config["output_column"]

        lines = []
        first = cases[0]
        lines.append(f"expr = pl.when({first['when']}).then({self._repr(first['then'])})")

        for case in cases[1:]:
            lines.append(f"expr = expr.when({case['when']}).then({self._repr(case['then'])})")

        if otherwise is not None:
            lines.append(f"expr = expr.otherwise({self._repr(otherwise)})")
        else:
            lines.append("expr = expr.otherwise(None)")

        lines.append(f"df = df.with_columns(expr.alias({self._repr(output)}))")
        return "\n".join(lines)

    def _gen_window(self, config: dict) -> str:
        """Generate window function code."""
        col = config["column"]
        func = config["function"]
        partition_by = config.get("partition_by")
        output = config["output_column"]

        func_map = {
            "sum": "sum()",
            "mean": "mean()",
            "min": "min()",
            "max": "max()",
            "count": "count()",
            "rank": "rank()",
            "dense_rank": "rank(method='dense')",
            "row_number": "# row_number requires special handling",
        }
        func_call = func_map.get(func, "count()")

        if partition_by:
            return f"df = df.with_columns(pl.col({self._repr(col)}).{func_call}.over({self._repr(partition_by)}).alias({self._repr(output)}))"
        return f"df = df.with_columns(pl.col({self._repr(col)}).{func_call}.alias({self._repr(output)}))"

    def _gen_rolling(self, config: dict) -> str:
        """Generate rolling function code."""
        col = config["column"]
        func = config["function"]
        window_size = config["window_size"]
        min_periods = config.get("min_periods")
        center = config.get("center", False)
        output = config["output_column"]

        func_map = {
            "sum": "rolling_sum",
            "mean": "rolling_mean",
            "min": "rolling_min",
            "max": "rolling_max",
            "std": "rolling_std",
            "var": "rolling_var",
        }
        func_name = func_map.get(func, "rolling_mean")

        min_arg = f", min_periods={min_periods}" if min_periods else ""
        center_arg = f", center={center}" if center else ""
        return f"df = df.with_columns(pl.col({self._repr(col)}).{func_name}({window_size}{min_arg}{center_arg}).alias({self._repr(output)}))"
