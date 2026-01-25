"""Repository for BI (Business Intelligence) module database operations."""

import json
import logging
from contextlib import contextmanager
from typing import Any, Generator, Optional
from uuid import UUID

import psycopg2
from psycopg2.extras import RealDictCursor

from models.bi import (
    Chart,
    ChartCreate,
    ChartUpdate,
    Dashboard,
    DashboardCreate,
    DashboardSettings,
    DashboardSummary,
    DashboardUpdate,
    DashboardVersion,
    FilterConfig,
    LayoutConfig,
    Template,
)

logger = logging.getLogger(__name__)


class BiRepository:
    """Repository for BI dashboard and chart CRUD operations."""

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string (e.g., postgresql://user:pass@host:port/db)
        """
        self._connection_string = connection_string

    @contextmanager
    def _get_cursor(self) -> Generator[RealDictCursor, None, None]:
        """Get a database cursor with automatic connection management."""
        conn = None
        try:
            conn = psycopg2.connect(self._connection_string)
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            yield cursor
            conn.commit()
        except Exception as e:
            if conn:
                conn.rollback()
            logger.error(f"Database error: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _save_version(
        self,
        cursor: RealDictCursor,
        dashboard_id: UUID,
        version: int,
        name: str,
        description: Optional[str],
        layout: list[dict],
        settings: dict,
        global_filters: list[dict],
        change_type: str,
        changed_by: str = "system",
        change_reason: Optional[str] = None,
        previous_layout: Optional[list[dict]] = None,
        previous_settings: Optional[dict] = None,
    ) -> None:
        """Save a dashboard version to history."""
        cursor.execute(
            """
            INSERT INTO bi_dashboard_versions (
                dashboard_id, version, name, description, layout, settings,
                global_filters, change_type, changed_by, change_reason,
                previous_layout, previous_settings
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(dashboard_id),
                version,
                name,
                description,
                json.dumps(layout),
                json.dumps(settings),
                json.dumps(global_filters),
                change_type,
                changed_by,
                change_reason,
                json.dumps(previous_layout) if previous_layout else None,
                json.dumps(previous_settings) if previous_settings else None,
            ),
        )

    # =========================================================================
    # Dashboard CRUD
    # =========================================================================

    def create_dashboard(
        self,
        dashboard: DashboardCreate,
        owner_id: str,
    ) -> Dashboard:
        """Create a new dashboard."""
        with self._get_cursor() as cursor:
            # If template_id is provided, get template config
            layout = []
            settings = dashboard.settings or DashboardSettings()
            global_filters: list[FilterConfig] = []

            if dashboard.template_id:
                cursor.execute(
                    "SELECT dashboard_config FROM bi_templates WHERE id = %s AND is_active = TRUE",
                    (str(dashboard.template_id),),
                )
                template_row = cursor.fetchone()
                if template_row:
                    template_config = template_row["dashboard_config"]
                    if isinstance(template_config, str):
                        template_config = json.loads(template_config)
                    # Extract layout and settings from template
                    if "settings" in template_config:
                        template_settings = template_config["settings"]
                        settings = DashboardSettings(
                            refresh_interval=template_settings.get("refreshInterval", 0),
                            theme=template_settings.get("theme", "system"),
                        )
                    # Increment template usage
                    cursor.execute(
                        "UPDATE bi_templates SET usage_count = usage_count + 1 WHERE id = %s",
                        (str(dashboard.template_id),),
                    )

            cursor.execute(
                """
                INSERT INTO bi_dashboards (name, description, owner_id, layout, settings, global_filters, is_public, template_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, owner_id, layout, settings, global_filters,
                          is_template, is_public, template_id, version, created_at, updated_at
                """,
                (
                    dashboard.name,
                    dashboard.description,
                    owner_id,
                    json.dumps(layout),
                    json.dumps(settings.model_dump()),
                    json.dumps([f.model_dump() for f in global_filters]),
                    dashboard.is_public,
                    str(dashboard.template_id) if dashboard.template_id else None,
                ),
            )
            row = cursor.fetchone()

            # Save initial version
            self._save_version(
                cursor,
                row["id"],
                row["version"],
                row["name"],
                row["description"],
                row["layout"],
                row["settings"],
                row["global_filters"],
                "create",
                owner_id,
            )

            return self._row_to_dashboard(row)

    def get_dashboard(self, dashboard_id: UUID) -> Optional[Dashboard]:
        """Get a dashboard by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, owner_id, layout, settings, global_filters,
                       is_template, is_public, template_id, version, created_at, updated_at
                FROM bi_dashboards
                WHERE id = %s
                """,
                (str(dashboard_id),),
            )
            row = cursor.fetchone()
            return self._row_to_dashboard(row) if row else None

    def list_dashboards(
        self,
        owner_id: Optional[str] = None,
        include_templates: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DashboardSummary], int]:
        """List dashboards with optional filtering.

        Shows dashboards that are:
        - Owned by the current user (if owner_id provided)
        - OR public (is_public = TRUE)
        """
        with self._get_cursor() as cursor:
            # Build WHERE clause
            conditions = []
            params: list[Any] = []

            # Show user's own dashboards OR public dashboards
            if owner_id:
                conditions.append("(d.owner_id = %s OR d.is_public = TRUE)")
                params.append(owner_id)
            else:
                # If no owner_id, only show public dashboards
                conditions.append("d.is_public = TRUE")

            if not include_templates:
                conditions.append("d.is_template = FALSE")

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) FROM bi_dashboards d {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            # Get paginated results with chart count
            params.extend([limit, offset])
            cursor.execute(
                f"""
                SELECT d.id, d.name, d.description, d.owner_id, d.is_template, d.is_public,
                       d.version, d.created_at, d.updated_at,
                       (SELECT COUNT(*) FROM bi_charts c WHERE c.dashboard_id = d.id) as chart_count
                FROM bi_dashboards d
                {where_clause}
                ORDER BY d.updated_at DESC
                LIMIT %s OFFSET %s
                """,
                params,
            )
            rows = cursor.fetchall()

            dashboards = [
                DashboardSummary(
                    id=row["id"],
                    name=row["name"],
                    description=row["description"],
                    owner_id=row["owner_id"],
                    chart_count=row["chart_count"],
                    is_template=row["is_template"],
                    is_public=row["is_public"],
                    version=row["version"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in rows
            ]

            return dashboards, total

    def update_dashboard(
        self,
        dashboard_id: UUID,
        update: DashboardUpdate,
        changed_by: str = "system",
    ) -> Optional[Dashboard]:
        """Update a dashboard."""
        with self._get_cursor() as cursor:
            # Get current dashboard for version history
            cursor.execute(
                """
                SELECT id, name, description, owner_id, layout, settings, global_filters,
                       is_template, is_public, template_id, version, created_at, updated_at
                FROM bi_dashboards
                WHERE id = %s
                """,
                (str(dashboard_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None

            # Build update
            new_name = update.name if update.name is not None else current["name"]
            new_description = update.description if update.description is not None else current["description"]
            new_layout = update.layout if update.layout is not None else current["layout"]
            new_settings = update.settings.model_dump() if update.settings is not None else current["settings"]
            new_filters = (
                [f.model_dump() for f in update.global_filters]
                if update.global_filters is not None
                else current["global_filters"]
            )
            new_is_public = update.is_public if update.is_public is not None else current["is_public"]

            cursor.execute(
                """
                UPDATE bi_dashboards
                SET name = %s, description = %s, layout = %s, settings = %s, global_filters = %s, is_public = %s
                WHERE id = %s
                RETURNING id, name, description, owner_id, layout, settings, global_filters,
                          is_template, is_public, template_id, version, created_at, updated_at
                """,
                (
                    new_name,
                    new_description,
                    json.dumps(new_layout),
                    json.dumps(new_settings),
                    json.dumps(new_filters),
                    new_is_public,
                    str(dashboard_id),
                ),
            )
            row = cursor.fetchone()

            # Save version if layout or settings changed
            if (
                update.layout is not None
                or update.settings is not None
                or update.global_filters is not None
            ):
                self._save_version(
                    cursor,
                    row["id"],
                    row["version"],
                    row["name"],
                    row["description"],
                    row["layout"],
                    row["settings"],
                    row["global_filters"],
                    "update",
                    changed_by,
                    previous_layout=current["layout"],
                    previous_settings=current["settings"],
                )

            return self._row_to_dashboard(row)

    def delete_dashboard(self, dashboard_id: UUID) -> bool:
        """Delete a dashboard and all its charts."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM bi_dashboards WHERE id = %s RETURNING id",
                (str(dashboard_id),),
            )
            return cursor.fetchone() is not None

    def duplicate_dashboard(
        self,
        dashboard_id: UUID,
        new_name: Optional[str],
        owner_id: str,
    ) -> Optional[Dashboard]:
        """Duplicate a dashboard with all its charts."""
        with self._get_cursor() as cursor:
            # Get source dashboard
            cursor.execute(
                """
                SELECT name, description, layout, settings, global_filters, is_public
                FROM bi_dashboards
                WHERE id = %s
                """,
                (str(dashboard_id),),
            )
            source = cursor.fetchone()
            if not source:
                return None

            # Create new dashboard (copy is private by default)
            name = new_name or f"Copy of {source['name']}"
            cursor.execute(
                """
                INSERT INTO bi_dashboards (name, description, owner_id, layout, settings, global_filters, is_public)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, owner_id, layout, settings, global_filters,
                          is_template, is_public, template_id, version, created_at, updated_at
                """,
                (
                    name,
                    source["description"],
                    owner_id,
                    json.dumps(source["layout"]),
                    json.dumps(source["settings"]),
                    json.dumps(source["global_filters"]),
                    False,  # Copies start as private
                ),
            )
            new_dashboard = cursor.fetchone()

            # Copy all charts
            cursor.execute(
                """
                SELECT name, description, chart_type, data_source, chart_config,
                       layout_config, filters, drill_down, cache_ttl
                FROM bi_charts
                WHERE dashboard_id = %s
                """,
                (str(dashboard_id),),
            )
            charts = cursor.fetchall()

            for chart in charts:
                cursor.execute(
                    """
                    INSERT INTO bi_charts (
                        dashboard_id, name, description, chart_type, data_source,
                        chart_config, layout_config, filters, drill_down, cache_ttl
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(new_dashboard["id"]),
                        chart["name"],
                        chart["description"],
                        chart["chart_type"],
                        json.dumps(chart["data_source"]),
                        json.dumps(chart["chart_config"]),
                        json.dumps(chart["layout_config"]),
                        json.dumps(chart["filters"]),
                        json.dumps(chart["drill_down"]) if chart["drill_down"] else None,
                        chart["cache_ttl"],
                    ),
                )

            # Save initial version
            self._save_version(
                cursor,
                new_dashboard["id"],
                new_dashboard["version"],
                new_dashboard["name"],
                new_dashboard["description"],
                new_dashboard["layout"],
                new_dashboard["settings"],
                new_dashboard["global_filters"],
                "create",
                owner_id,
                f"Duplicated from dashboard {dashboard_id}",
            )

            return self._row_to_dashboard(new_dashboard)

    # =========================================================================
    # Dashboard Versions
    # =========================================================================

    def get_dashboard_versions(
        self,
        dashboard_id: UUID,
        limit: int = 50,
    ) -> list[DashboardVersion]:
        """Get version history for a dashboard."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dashboard_id, version, name, description, layout, settings,
                       global_filters, change_type, changed_by, changed_at, change_reason,
                       previous_layout, previous_settings
                FROM bi_dashboard_versions
                WHERE dashboard_id = %s
                ORDER BY version DESC
                LIMIT %s
                """,
                (str(dashboard_id), limit),
            )
            rows = cursor.fetchall()

            return [
                DashboardVersion(
                    id=row["id"],
                    dashboard_id=row["dashboard_id"],
                    version=row["version"],
                    name=row["name"],
                    description=row["description"],
                    layout=row["layout"] if isinstance(row["layout"], list) else [],
                    settings=row["settings"] if isinstance(row["settings"], dict) else {},
                    global_filters=row["global_filters"] if isinstance(row["global_filters"], list) else [],
                    change_type=row["change_type"],
                    changed_by=row["changed_by"],
                    changed_at=row["changed_at"],
                    change_reason=row["change_reason"],
                    previous_layout=row["previous_layout"],
                    previous_settings=row["previous_settings"],
                )
                for row in rows
            ]

    def restore_dashboard_version(
        self,
        dashboard_id: UUID,
        version: int,
        changed_by: str = "system",
        reason: Optional[str] = None,
    ) -> Optional[Dashboard]:
        """Restore a dashboard to a specific version."""
        with self._get_cursor() as cursor:
            # Get target version
            cursor.execute(
                """
                SELECT layout, settings, global_filters
                FROM bi_dashboard_versions
                WHERE dashboard_id = %s AND version = %s
                """,
                (str(dashboard_id), version),
            )
            target = cursor.fetchone()
            if not target:
                return None

            # Get current state for history
            cursor.execute(
                "SELECT layout, settings FROM bi_dashboards WHERE id = %s",
                (str(dashboard_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None

            # Update dashboard
            cursor.execute(
                """
                UPDATE bi_dashboards
                SET layout = %s, settings = %s, global_filters = %s
                WHERE id = %s
                RETURNING id, name, description, owner_id, layout, settings, global_filters,
                          is_template, is_public, template_id, version, created_at, updated_at
                """,
                (
                    json.dumps(target["layout"]),
                    json.dumps(target["settings"]),
                    json.dumps(target["global_filters"]),
                    str(dashboard_id),
                ),
            )
            row = cursor.fetchone()

            # Save restore version
            self._save_version(
                cursor,
                row["id"],
                row["version"],
                row["name"],
                row["description"],
                row["layout"],
                row["settings"],
                row["global_filters"],
                "restore",
                changed_by,
                reason or f"Restored to version {version}",
                current["layout"],
                current["settings"],
            )

            return self._row_to_dashboard(row)

    # =========================================================================
    # Chart CRUD
    # =========================================================================

    def create_chart(
        self,
        dashboard_id: UUID,
        chart: ChartCreate,
    ) -> Chart:
        """Create a new chart."""
        with self._get_cursor() as cursor:
            data_source = chart.data_source.model_dump()
            chart_config = chart.chart_config.model_dump() if chart.chart_config else {}
            layout_config = chart.layout_config.model_dump() if chart.layout_config else LayoutConfig().model_dump()
            filters = [f.model_dump() for f in chart.filters] if chart.filters else []

            cursor.execute(
                """
                INSERT INTO bi_charts (
                    dashboard_id, name, description, chart_type, data_source,
                    chart_config, layout_config, filters, cache_ttl
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, dashboard_id, name, description, chart_type, data_source,
                          chart_config, layout_config, filters, drill_down, cache_ttl,
                          version, created_at, updated_at
                """,
                (
                    str(dashboard_id),
                    chart.name,
                    chart.description,
                    chart.chart_type.value,
                    json.dumps(data_source),
                    json.dumps(chart_config),
                    json.dumps(layout_config),
                    json.dumps(filters),
                    chart.cache_ttl,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_chart(row)

    def get_chart(self, chart_id: UUID) -> Optional[Chart]:
        """Get a chart by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dashboard_id, name, description, chart_type, data_source,
                       chart_config, layout_config, filters, drill_down, cache_ttl,
                       version, created_at, updated_at
                FROM bi_charts
                WHERE id = %s
                """,
                (str(chart_id),),
            )
            row = cursor.fetchone()
            return self._row_to_chart(row) if row else None

    def list_charts(self, dashboard_id: UUID) -> list[Chart]:
        """List all charts in a dashboard."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dashboard_id, name, description, chart_type, data_source,
                       chart_config, layout_config, filters, drill_down, cache_ttl,
                       version, created_at, updated_at
                FROM bi_charts
                WHERE dashboard_id = %s
                ORDER BY created_at
                """,
                (str(dashboard_id),),
            )
            rows = cursor.fetchall()
            return [self._row_to_chart(row) for row in rows]

    def update_chart(
        self,
        chart_id: UUID,
        update: ChartUpdate,
    ) -> Optional[Chart]:
        """Update a chart."""
        with self._get_cursor() as cursor:
            # Get current chart
            cursor.execute(
                """
                SELECT id, dashboard_id, name, description, chart_type, data_source,
                       chart_config, layout_config, filters, drill_down, cache_ttl,
                       version, created_at, updated_at
                FROM bi_charts
                WHERE id = %s
                """,
                (str(chart_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None

            # Build updates
            new_name = update.name if update.name is not None else current["name"]
            new_description = update.description if update.description is not None else current["description"]
            new_chart_type = update.chart_type.value if update.chart_type is not None else current["chart_type"]
            new_data_source = (
                update.data_source.model_dump()
                if update.data_source is not None
                else current["data_source"]
            )
            new_chart_config = (
                update.chart_config.model_dump()
                if update.chart_config is not None
                else current["chart_config"]
            )
            new_layout_config = (
                update.layout_config.model_dump()
                if update.layout_config is not None
                else current["layout_config"]
            )
            new_filters = (
                [f.model_dump() for f in update.filters]
                if update.filters is not None
                else current["filters"]
            )
            new_cache_ttl = update.cache_ttl if update.cache_ttl is not None else current["cache_ttl"]

            cursor.execute(
                """
                UPDATE bi_charts
                SET name = %s, description = %s, chart_type = %s, data_source = %s,
                    chart_config = %s, layout_config = %s, filters = %s, cache_ttl = %s
                WHERE id = %s
                RETURNING id, dashboard_id, name, description, chart_type, data_source,
                          chart_config, layout_config, filters, drill_down, cache_ttl,
                          version, created_at, updated_at
                """,
                (
                    new_name,
                    new_description,
                    new_chart_type,
                    json.dumps(new_data_source),
                    json.dumps(new_chart_config),
                    json.dumps(new_layout_config),
                    json.dumps(new_filters),
                    new_cache_ttl,
                    str(chart_id),
                ),
            )
            row = cursor.fetchone()
            return self._row_to_chart(row)

    def delete_chart(self, chart_id: UUID) -> bool:
        """Delete a chart."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM bi_charts WHERE id = %s RETURNING id",
                (str(chart_id),),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Templates
    # =========================================================================

    def list_templates(
        self,
        category: Optional[str] = None,
        tags: Optional[list[str]] = None,
    ) -> list[Template]:
        """List available templates."""
        with self._get_cursor() as cursor:
            conditions = ["is_active = TRUE"]
            params: list[Any] = []

            if category:
                conditions.append("category = %s")
                params.append(category)

            if tags:
                conditions.append("tags && %s")
                params.append(tags)

            where_clause = f"WHERE {' AND '.join(conditions)}"

            cursor.execute(
                f"""
                SELECT id, name, description, category, thumbnail_url, dashboard_config,
                       tags, is_active, usage_count, created_at, updated_at
                FROM bi_templates
                {where_clause}
                ORDER BY usage_count DESC, name
                """,
                params,
            )
            rows = cursor.fetchall()

            return [
                Template(
                    id=row["id"],
                    name=row["name"],
                    description=row["description"],
                    category=row["category"],
                    thumbnail_url=row["thumbnail_url"],
                    dashboard_config=row["dashboard_config"],
                    tags=row["tags"] or [],
                    is_active=row["is_active"],
                    usage_count=row["usage_count"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in rows
            ]

    def get_template(self, template_id: UUID) -> Optional[Template]:
        """Get a template by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, description, category, thumbnail_url, dashboard_config,
                       tags, is_active, usage_count, created_at, updated_at
                FROM bi_templates
                WHERE id = %s
                """,
                (str(template_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return Template(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                category=row["category"],
                thumbnail_url=row["thumbnail_url"],
                dashboard_config=row["dashboard_config"],
                tags=row["tags"] or [],
                is_active=row["is_active"],
                usage_count=row["usage_count"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _row_to_dashboard(self, row: dict) -> Dashboard:
        """Convert a database row to a Dashboard model."""
        settings_data = row["settings"]
        if isinstance(settings_data, str):
            settings_data = json.loads(settings_data)

        global_filters_data = row["global_filters"]
        if isinstance(global_filters_data, str):
            global_filters_data = json.loads(global_filters_data)

        layout_data = row["layout"]
        if isinstance(layout_data, str):
            layout_data = json.loads(layout_data)

        return Dashboard(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            owner_id=row["owner_id"],
            layout=layout_data if isinstance(layout_data, list) else [],
            settings=DashboardSettings(**settings_data) if isinstance(settings_data, dict) else DashboardSettings(),
            global_filters=[FilterConfig(**f) for f in global_filters_data] if global_filters_data else [],
            is_template=row["is_template"],
            is_public=row["is_public"],
            template_id=row["template_id"],
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_chart(self, row: dict) -> Chart:
        """Convert a database row to a Chart model."""
        data_source = row["data_source"]
        if isinstance(data_source, str):
            data_source = json.loads(data_source)

        chart_config = row["chart_config"]
        if isinstance(chart_config, str):
            chart_config = json.loads(chart_config)

        layout_config = row["layout_config"]
        if isinstance(layout_config, str):
            layout_config = json.loads(layout_config)

        filters_data = row["filters"]
        if isinstance(filters_data, str):
            filters_data = json.loads(filters_data)

        drill_down = row["drill_down"]
        if isinstance(drill_down, str):
            drill_down = json.loads(drill_down)

        return Chart(
            id=row["id"],
            dashboard_id=row["dashboard_id"],
            name=row["name"],
            description=row["description"],
            chart_type=row["chart_type"],
            data_source=data_source if isinstance(data_source, dict) else {},
            chart_config=chart_config if isinstance(chart_config, dict) else {},
            layout_config=LayoutConfig(**layout_config) if isinstance(layout_config, dict) else LayoutConfig(),
            filters=[FilterConfig(**f) for f in filters_data] if filters_data else [],
            drill_down=drill_down,
            cache_ttl=row["cache_ttl"],
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # =========================================================================
    # Utility
    # =========================================================================

    def health_check(self) -> bool:
        """Check if database is accessible."""
        try:
            with self._get_cursor() as cursor:
                cursor.execute("SELECT 1")
                return True
        except Exception:
            return False
