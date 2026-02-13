"""SQL View Generator for Domain Modeling module.

Generates Iceberg View SQL from entity definitions, including:
- FROM clause with table joins
- SELECT clause with fields and metrics
- GROUP BY clause for dimension fields
"""

import logging
from dataclasses import dataclass
from typing import Optional

from core.metric_expression_parser import MetricExpressionParser
from models.domain_modeling import (
    Entity,
    Field,
    GeneratedSql,
    JoinType,
    Metric,
    Relationship,
    TableLink,
    TableRole,
)

logger = logging.getLogger(__name__)


@dataclass
class SchemaField:
    """Field in generated view schema."""

    name: str
    type: str
    description: Optional[str] = None
    is_metric: bool = False


class ViewSqlGenerator:
    """Generator for entity view SQL."""

    def __init__(
        self,
        entity: Entity,
        table_links: list[TableLink],
        relationships: list[Relationship],
        fields: list[Field],
        metrics: list[Metric],
        catalog: str,
        namespace: str,
    ):
        """Initialize the generator.

        Args:
            entity: The entity to generate SQL for
            table_links: Linked tables
            relationships: Table relationships
            fields: Entity fields
            metrics: Entity metrics
            catalog: Target catalog for the view
            namespace: Target namespace for the view
        """
        self.entity = entity
        self.table_links = {tl.id: tl for tl in table_links}
        self.table_links_by_alias = {tl.alias: tl for tl in table_links}
        self.relationships = relationships
        self.fields = [f for f in fields if f.is_visible]
        self.metrics = metrics
        self.catalog = catalog
        self.namespace = namespace

        # Find primary table
        self.primary_table: Optional[TableLink] = None
        for tl in table_links:
            if tl.role == TableRole.PRIMARY:
                self.primary_table = tl
                break

        # If no primary table marked, use the one referenced in entity
        if not self.primary_table and entity.primary_table_id:
            self.primary_table = self.table_links.get(entity.primary_table_id)

        # If still none, use first table
        if not self.primary_table and table_links:
            self.primary_table = table_links[0]

        # Initialize metric parser
        self.metric_parser = MetricExpressionParser(table_links, metrics)

    def generate(self) -> GeneratedSql:
        """Generate complete SQL for the entity view.

        Returns:
            GeneratedSql with SQL statement and schema
        """
        if not self.primary_table:
            return GeneratedSql(
                entity_id=self.entity.id,
                entity_name=self.entity.name,
                view_identifier=f"{self.catalog}.{self.namespace}.{self.entity.name}",
                sql="-- No tables linked to entity",
                schema_=[],
            )

        # Build SQL components
        select_clause = self._build_select_clause()
        from_clause = self._build_from_clause()
        group_by_clause = self._build_group_by_clause()

        # Combine into full SQL
        sql_parts = [
            "SELECT",
            select_clause,
            "",
            from_clause,
        ]

        if group_by_clause:
            sql_parts.extend(["", group_by_clause])

        sql = "\n".join(sql_parts)

        # Build schema
        schema = self._build_schema()

        return GeneratedSql(
            entity_id=self.entity.id,
            entity_name=self.entity.name,
            view_identifier=f"{self.catalog}.{self.namespace}.{self.entity.name}",
            sql=sql,
            schema_=[s.__dict__ for s in schema],
        )

    def _build_select_clause(self) -> str:
        """Build the SELECT clause with fields and metrics.

        Returns:
            SELECT clause string (without SELECT keyword)
        """
        columns = []

        # Add visible fields
        for field in self.fields:
            if field.expression:
                # Computed field - use expression directly
                col = f"    {field.expression} AS {field.name}"
                columns.append(col)
            elif field.source_table_id and field.source_column:
                # Regular column field
                table_link = self.table_links.get(field.source_table_id)
                if not table_link:
                    continue
                alias = table_link.alias
                col = f"    {alias}.{field.source_column} AS {field.name}"
                columns.append(col)

        # Add metrics
        for metric in self.metrics:
            result = self.metric_parser.parse(metric.expression, metric.name)
            if result.valid:
                col = f"    {result.sql} AS {metric.name}"
                columns.append(col)
            else:
                # Add as comment if invalid
                errors = ", ".join(result.errors)
                columns.append(f"    -- Invalid metric {metric.name}: {errors}")

        if not columns:
            columns.append("    *")

        return ",\n".join(columns)

    def _build_from_clause(self) -> str:
        """Build the FROM clause with JOINs.

        Returns:
            FROM clause string
        """
        if not self.primary_table:
            return "FROM dual"

        # Start with primary table
        parts = [f"FROM {self.primary_table.table_identifier} AS {self.primary_table.alias}"]

        # Build join order based on relationships
        joined_tables = {self.primary_table.id}
        remaining_relationships = list(self.relationships)

        # Keep adding joins until all relationships are processed
        max_iterations = len(remaining_relationships) + 1
        iterations = 0

        while remaining_relationships and iterations < max_iterations:
            iterations += 1
            added = False

            for rel in remaining_relationships[:]:
                source_tl = self.table_links.get(rel.source_table_id)
                target_tl = self.table_links.get(rel.target_table_id)

                if not source_tl or not target_tl:
                    remaining_relationships.remove(rel)
                    continue

                # Check if we can add this join (one side already joined)
                if source_tl.id in joined_tables and target_tl.id not in joined_tables:
                    # Join target to source
                    join_sql = self._build_join(rel, source_tl, target_tl, target_is_new=True)
                    parts.append(join_sql)
                    joined_tables.add(target_tl.id)
                    remaining_relationships.remove(rel)
                    added = True
                elif target_tl.id in joined_tables and source_tl.id not in joined_tables:
                    # Join source to target
                    join_sql = self._build_join(rel, source_tl, target_tl, target_is_new=False)
                    parts.append(join_sql)
                    joined_tables.add(source_tl.id)
                    remaining_relationships.remove(rel)
                    added = True

            if not added and remaining_relationships:
                # No progress made - might have disconnected tables
                break

        # Add any unjoined tables with CROSS JOIN (warning situation)
        for tl_id, tl in self.table_links.items():
            if tl_id not in joined_tables:
                logger.warning(f"Table {tl.alias} has no relationships, using CROSS JOIN")
                parts.append(f"CROSS JOIN {tl.table_identifier} AS {tl.alias}")

        return "\n".join(parts)

    def _build_join(
        self,
        rel: Relationship,
        source_tl: TableLink,
        target_tl: TableLink,
        target_is_new: bool,
    ) -> str:
        """Build a JOIN clause for a relationship.

        Args:
            rel: The relationship
            source_tl: Source table link
            target_tl: Target table link
            target_is_new: If True, target is the table being joined

        Returns:
            JOIN clause string
        """
        # Determine join type SQL
        join_type_sql = {
            JoinType.INNER: "INNER JOIN",
            JoinType.LEFT: "LEFT JOIN",
            JoinType.RIGHT: "RIGHT JOIN",
            JoinType.FULL: "FULL OUTER JOIN",
        }.get(rel.join_type, "LEFT JOIN")

        # Build ON clause
        on_conditions = []
        for src_col, tgt_col in zip(rel.source_columns, rel.target_columns):
            on_conditions.append(f"{source_tl.alias}.{src_col} = {target_tl.alias}.{tgt_col}")

        on_clause = " AND ".join(on_conditions)

        if target_is_new:
            return f"{join_type_sql} {target_tl.table_identifier} AS {target_tl.alias} ON {on_clause}"
        else:
            return f"{join_type_sql} {source_tl.table_identifier} AS {source_tl.alias} ON {on_clause}"

    def _build_group_by_clause(self) -> str:
        """Build the GROUP BY clause for dimension fields.

        Returns:
            GROUP BY clause string, or empty string if no aggregation needed
        """
        # Check if we have any metrics with aggregations
        has_aggregations = any(
            any(agg in m.expression.upper() for agg in ["SUM(", "COUNT(", "AVG(", "MIN(", "MAX("])
            for m in self.metrics
        )

        if not has_aggregations:
            return ""

        # Get all non-aggregated fields (dimensions)
        dimension_columns = []
        for field in self.fields:
            if field.expression:
                # For computed fields, only include in GROUP BY if it's a dimension
                # and doesn't contain aggregation functions
                expr_upper = field.expression.upper()
                has_agg = any(agg in expr_upper for agg in ["SUM(", "COUNT(", "AVG(", "MIN(", "MAX("])
                if field.is_dimension and not has_agg:
                    dimension_columns.append(field.expression)
            elif field.source_table_id and field.source_column:
                table_link = self.table_links.get(field.source_table_id)
                if table_link:
                    dimension_columns.append(f"{table_link.alias}.{field.source_column}")

        if not dimension_columns:
            return ""

        return f"GROUP BY {', '.join(dimension_columns)}"

    def _build_schema(self) -> list[SchemaField]:
        """Build the schema definition for the generated view.

        Returns:
            List of SchemaField objects
        """
        schema = []

        # Add fields
        for field in self.fields:
            schema.append(SchemaField(
                name=field.name,
                type=field.data_type,
                description=field.description,
                is_metric=False,
            ))

        # Add metrics
        for metric in self.metrics:
            schema.append(SchemaField(
                name=metric.name,
                type=metric.data_type,
                description=metric.description,
                is_metric=True,
            ))

        return schema


# ============================================================================
# Utility functions
# ============================================================================


def generate_entity_sql(
    entity: Entity,
    table_links: list[TableLink],
    relationships: list[Relationship],
    fields: list[Field],
    metrics: list[Metric],
    catalog: str,
    namespace: str,
) -> GeneratedSql:
    """Generate SQL for an entity view.

    Args:
        entity: The entity
        table_links: Linked tables
        relationships: Table relationships
        fields: Entity fields
        metrics: Entity metrics
        catalog: Target catalog
        namespace: Target namespace

    Returns:
        GeneratedSql with SQL and schema
    """
    generator = ViewSqlGenerator(
        entity=entity,
        table_links=table_links,
        relationships=relationships,
        fields=fields,
        metrics=metrics,
        catalog=catalog,
        namespace=namespace,
    )
    return generator.generate()


def validate_generated_sql(sql: str) -> tuple[bool, Optional[str]]:
    """Validate generated SQL by attempting to describe it with DuckDB.

    Args:
        sql: The SQL to validate

    Returns:
        Tuple of (is_valid, error_message)
    """
    import duckdb

    try:
        con = duckdb.connect(":memory:")
        # Try to describe the query (this validates syntax without executing)
        con.execute(f"DESCRIBE ({sql} LIMIT 0)")
        con.close()
        return True, None
    except Exception as e:
        return False, str(e)
