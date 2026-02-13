"""Metric expression parser for Domain Modeling module.

Parses metric DSL expressions and converts them to SQL. Supports:
- Aggregations: SUM, COUNT, AVG, MIN, MAX, COUNT DISTINCT
- Math operators: +, -, *, /
- Functions: ROUND, ABS, NULLIF, COALESCE
- Filters: WHERE clause (converted to FILTER)
- Metric references: ${metric_name}
- Column references: alias.column
"""

import re
import logging
from dataclasses import dataclass
from typing import Optional

from models.domain_modeling import (
    Metric,
    MetricValidationResult,
    TableLink,
)

logger = logging.getLogger(__name__)


# ============================================================================
# Token patterns
# ============================================================================

# Metric reference pattern: ${metric_name}
METRIC_REF_PATTERN = re.compile(r"\$\{([a-z][a-z0-9_]*)\}")

# Column reference pattern: alias.column
COLUMN_REF_PATTERN = re.compile(r"\b([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)\b")

# Aggregation functions
AGGREGATION_PATTERN = re.compile(
    r"\b(SUM|COUNT|AVG|MIN|MAX|COUNT\s+DISTINCT)\s*\(",
    re.IGNORECASE
)

# WHERE clause for filtering
WHERE_PATTERN = re.compile(r"\bWHERE\s+(.+?)(?=\)|$)", re.IGNORECASE | re.DOTALL)

# Function patterns
FUNCTION_PATTERN = re.compile(r"\b(ROUND|ABS|NULLIF|COALESCE|CASE)\s*\(", re.IGNORECASE)


@dataclass
class ParseResult:
    """Result of parsing a metric expression."""

    sql: str
    valid: bool
    errors: list[str]
    warnings: list[str]
    referenced_columns: list[str]
    referenced_metrics: list[str]


class MetricExpressionParser:
    """Parser for metric DSL expressions."""

    def __init__(
        self,
        table_links: list[TableLink],
        metrics: list[Metric],
    ):
        """Initialize the parser.

        Args:
            table_links: Available table links for column resolution
            metrics: Available metrics for reference resolution
        """
        self.table_aliases = {tl.alias: tl for tl in table_links}
        self.metrics = {m.name: m for m in metrics}
        self._resolved_metrics: set[str] = set()  # For cycle detection

    def parse(self, expression: str, current_metric_name: Optional[str] = None) -> ParseResult:
        """Parse a metric expression and convert to SQL.

        Args:
            expression: The metric expression (e.g., "SUM(orders.amount)")
            current_metric_name: Name of the current metric (for cycle detection)

        Returns:
            ParseResult with SQL and validation info
        """
        errors: list[str] = []
        warnings: list[str] = []
        referenced_columns: list[str] = []
        referenced_metrics: list[str] = []

        # Reset cycle detection for new parse
        if current_metric_name:
            self._resolved_metrics = {current_metric_name}
        else:
            self._resolved_metrics = set()

        sql = expression.strip()

        # Validate and collect column references
        for match in COLUMN_REF_PATTERN.finditer(sql):
            alias, column = match.groups()
            if alias not in self.table_aliases:
                errors.append(f"Unknown table alias '{alias}'")
            else:
                referenced_columns.append(f"{alias}.{column}")

        # Resolve metric references
        for match in METRIC_REF_PATTERN.finditer(sql):
            metric_name = match.group(1)
            if metric_name not in self.metrics:
                errors.append(f"Unknown metric '{metric_name}'")
            else:
                referenced_metrics.append(metric_name)

                # Check for cycles
                if metric_name in self._resolved_metrics:
                    errors.append(f"Circular reference detected: metric '{metric_name}' references itself")
                else:
                    self._resolved_metrics.add(metric_name)

        # If there are errors, return early
        if errors:
            return ParseResult(
                sql="",
                valid=False,
                errors=errors,
                warnings=warnings,
                referenced_columns=referenced_columns,
                referenced_metrics=referenced_metrics,
            )

        # Convert expression to SQL
        try:
            sql = self._convert_to_sql(sql)
        except Exception as e:
            errors.append(f"Failed to convert expression: {str(e)}")
            return ParseResult(
                sql="",
                valid=False,
                errors=errors,
                warnings=warnings,
                referenced_columns=referenced_columns,
                referenced_metrics=referenced_metrics,
            )

        # Add warnings for potential issues
        if "DISTINCT" in sql.upper() and "COUNT" not in sql.upper():
            warnings.append("DISTINCT without COUNT may have unexpected behavior")

        return ParseResult(
            sql=sql,
            valid=True,
            errors=errors,
            warnings=warnings,
            referenced_columns=referenced_columns,
            referenced_metrics=referenced_metrics,
        )

    def _convert_to_sql(self, expression: str) -> str:
        """Convert a metric expression to SQL.

        Args:
            expression: The metric expression

        Returns:
            SQL expression string
        """
        sql = expression

        # 1. Resolve metric references first (innermost to outermost)
        sql = self._resolve_metric_references(sql)

        # 2. Convert WHERE clauses to FILTER
        sql = self._convert_where_to_filter(sql)

        return sql

    def _resolve_metric_references(self, sql: str) -> str:
        """Replace ${metric_name} with the metric's SQL expression.

        Args:
            sql: SQL string with metric references

        Returns:
            SQL with metric references resolved
        """
        def replace_metric(match: re.Match) -> str:
            metric_name = match.group(1)
            metric = self.metrics.get(metric_name)
            if not metric:
                return match.group(0)  # Return unchanged if not found

            # Recursively parse the referenced metric's expression
            # (cycle detection happens in parse())
            inner_result = self.parse(metric.expression, metric_name)
            if inner_result.valid:
                return f"({inner_result.sql})"
            else:
                # Return the raw expression if parsing failed
                return f"({metric.expression})"

        # Keep replacing until no more metric references
        prev_sql = ""
        max_iterations = 10  # Prevent infinite loops
        iterations = 0

        while sql != prev_sql and iterations < max_iterations:
            prev_sql = sql
            sql = METRIC_REF_PATTERN.sub(replace_metric, sql)
            iterations += 1

        return sql

    def _convert_where_to_filter(self, sql: str) -> str:
        """Convert WHERE clauses to SQL FILTER syntax.

        Example:
            SUM(orders.amount) WHERE orders.status = 'completed'
            ->
            SUM(orders.amount) FILTER (WHERE orders.status = 'completed')

        Args:
            sql: SQL string with WHERE clauses

        Returns:
            SQL with FILTER syntax
        """
        # Pattern: aggregation(expression) WHERE condition
        # This is a simplified conversion - more complex cases may need additional handling

        def replace_where(match: re.Match) -> str:
            condition = match.group(1).strip()
            return f" FILTER (WHERE {condition})"

        # Find aggregation functions followed by WHERE
        result = []
        i = 0
        paren_depth = 0
        in_aggregation = False
        agg_start = -1

        while i < len(sql):
            # Check for aggregation function start
            if not in_aggregation:
                agg_match = AGGREGATION_PATTERN.match(sql[i:])
                if agg_match:
                    in_aggregation = True
                    agg_start = i
                    paren_depth = 0
                    i += agg_match.end() - 1  # -1 because we'll add 1 at end

            elif sql[i] == '(':
                paren_depth += 1
            elif sql[i] == ')':
                paren_depth -= 1
                if paren_depth == 0:
                    # End of aggregation - check for WHERE
                    end_of_agg = i + 1
                    remaining = sql[end_of_agg:].strip()

                    where_match = re.match(r"^\s*WHERE\s+(.+?)(?=\s*$|\s*\)|,|\s+(?:AND|OR)\s+\$)", remaining, re.IGNORECASE)
                    if where_match:
                        condition = where_match.group(1).strip()
                        # Remove any trailing parentheses that are part of outer expressions
                        condition = self._balance_condition(condition)
                        result.append(sql[agg_start:end_of_agg])
                        result.append(f" FILTER (WHERE {condition})")
                        i = end_of_agg + where_match.end()
                        in_aggregation = False
                        agg_start = -1
                        continue
                    else:
                        result.append(sql[agg_start:end_of_agg])
                        in_aggregation = False
                        agg_start = -1
                        i = end_of_agg
                        continue

            if not in_aggregation and agg_start == -1:
                result.append(sql[i])

            i += 1

        # Handle any remaining content
        if in_aggregation and agg_start != -1:
            result.append(sql[agg_start:])

        return ''.join(result)

    def _balance_condition(self, condition: str) -> str:
        """Balance parentheses in a condition string.

        Args:
            condition: The condition string

        Returns:
            Balanced condition string
        """
        open_count = condition.count('(')
        close_count = condition.count(')')

        # If more close parens, trim from end
        if close_count > open_count:
            excess = close_count - open_count
            for _ in range(excess):
                if condition.rstrip().endswith(')'):
                    condition = condition.rstrip()[:-1]

        return condition.strip()

    def validate(self, expression: str, current_metric_name: Optional[str] = None) -> MetricValidationResult:
        """Validate a metric expression.

        Args:
            expression: The metric expression to validate
            current_metric_name: Name of the current metric (for cycle detection)

        Returns:
            MetricValidationResult with validation details
        """
        result = self.parse(expression, current_metric_name)

        return MetricValidationResult(
            valid=result.valid,
            sql=result.sql if result.valid else None,
            errors=result.errors,
            warnings=result.warnings,
            referenced_columns=result.referenced_columns,
            referenced_metrics=result.referenced_metrics,
        )


# ============================================================================
# Utility functions
# ============================================================================


def parse_metric_expression(
    expression: str,
    table_links: list[TableLink],
    metrics: list[Metric],
    current_metric_name: Optional[str] = None,
) -> ParseResult:
    """Parse a metric expression using a new parser instance.

    Args:
        expression: The metric expression
        table_links: Available table links
        metrics: Available metrics
        current_metric_name: Name of current metric for cycle detection

    Returns:
        ParseResult with SQL and validation info
    """
    parser = MetricExpressionParser(table_links, metrics)
    return parser.parse(expression, current_metric_name)


def validate_metric_expression(
    expression: str,
    table_links: list[TableLink],
    metrics: list[Metric],
    current_metric_name: Optional[str] = None,
) -> MetricValidationResult:
    """Validate a metric expression.

    Args:
        expression: The metric expression
        table_links: Available table links
        metrics: Available metrics
        current_metric_name: Name of current metric for cycle detection

    Returns:
        MetricValidationResult with validation details
    """
    parser = MetricExpressionParser(table_links, metrics)
    return parser.validate(expression, current_metric_name)
