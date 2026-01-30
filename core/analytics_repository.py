"""Repository for Analytics module database operations."""

import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any, Optional
from uuid import UUID

import bcrypt
from psycopg2.extras import RealDictCursor

from core.base_repository import BaseRepository
from models.analytics import (
    AnalyticsEventType,
    CacheEntry,
    DashboardAccessLevel,
    DashboardPermission,
    ShareAccessType,
    ShareLink,
    UsageLogEntry,
)

logger = logging.getLogger(__name__)


class AnalyticsRepository(BaseRepository):
    """Repository for analytics module database operations."""

    # =========================================================================
    # Cache Entry Operations
    # =========================================================================

    def create_cache_entry(
        self,
        query_hash: str,
        expires_at: datetime,
        dashboard_id: Optional[UUID] = None,
        chart_id: Optional[UUID] = None,
        table_identifiers: Optional[list[str]] = None,
        data_size_bytes: Optional[int] = None,
    ) -> CacheEntry:
        """Create a cache entry record."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO analytics_cache_entries (
                    query_hash, dashboard_id, chart_id, table_identifiers,
                    expires_at, data_size_bytes
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (query_hash) DO UPDATE SET
                    expires_at = EXCLUDED.expires_at,
                    data_size_bytes = EXCLUDED.data_size_bytes
                RETURNING id, query_hash, dashboard_id, chart_id, table_identifiers,
                          created_at, expires_at, hit_count, last_hit_at, data_size_bytes
                """,
                (
                    query_hash,
                    str(dashboard_id) if dashboard_id else None,
                    str(chart_id) if chart_id else None,
                    json.dumps(table_identifiers or []),
                    expires_at,
                    data_size_bytes,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_cache_entry(row)

    def get_cache_entry(self, query_hash: str) -> Optional[CacheEntry]:
        """Get a cache entry by query hash."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, query_hash, dashboard_id, chart_id, table_identifiers,
                       created_at, expires_at, hit_count, last_hit_at, data_size_bytes
                FROM analytics_cache_entries
                WHERE query_hash = %s
                """,
                (query_hash,),
            )
            row = cursor.fetchone()
            return self._row_to_cache_entry(row) if row else None

    def increment_cache_hit(self, query_hash: str) -> None:
        """Increment hit count for a cache entry."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT increment_cache_hit_count(%s)",
                (query_hash,),
            )

    def delete_cache_entries_by_tables(self, tables: list[str]) -> int:
        """Delete cache entries that reference specific tables."""
        if not tables:
            return 0

        with self._get_cursor() as cursor:
            # Build query to find entries with overlapping table_identifiers
            cursor.execute(
                """
                DELETE FROM analytics_cache_entries
                WHERE table_identifiers ?| %s
                RETURNING id
                """,
                (tables,),
            )
            return cursor.rowcount

    def delete_cache_entries_by_dashboard(self, dashboard_id: UUID) -> int:
        """Delete cache entries for a dashboard."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM analytics_cache_entries WHERE dashboard_id = %s",
                (str(dashboard_id),),
            )
            return cursor.rowcount

    def delete_cache_entries_by_chart(self, chart_id: UUID) -> int:
        """Delete cache entries for a chart."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM analytics_cache_entries WHERE chart_id = %s",
                (str(chart_id),),
            )
            return cursor.rowcount

    def delete_all_cache_entries(self) -> int:
        """Delete all cache entries."""
        with self._get_cursor() as cursor:
            cursor.execute("DELETE FROM analytics_cache_entries")
            return cursor.rowcount

    def delete_expired_cache_entries(self) -> int:
        """Delete expired cache entries."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM analytics_cache_entries WHERE expires_at < NOW()"
            )
            return cursor.rowcount

    def get_cache_stats(self) -> dict[str, Any]:
        """Get cache statistics."""
        with self._get_cursor() as cursor:
            # Total stats
            cursor.execute(
                """
                SELECT
                    COUNT(*) as total_entries,
                    COALESCE(SUM(data_size_bytes), 0) as total_size_bytes,
                    COALESCE(SUM(hit_count), 0) as total_hits
                FROM analytics_cache_entries
                """
            )
            stats = cursor.fetchone()

            # By dashboard
            cursor.execute(
                """
                SELECT dashboard_id::TEXT, COUNT(*) as count
                FROM analytics_cache_entries
                WHERE dashboard_id IS NOT NULL
                GROUP BY dashboard_id
                """
            )
            by_dashboard = {row["dashboard_id"]: row["count"] for row in cursor.fetchall()}

            # By chart
            cursor.execute(
                """
                SELECT chart_id::TEXT, COUNT(*) as count
                FROM analytics_cache_entries
                WHERE chart_id IS NOT NULL
                GROUP BY chart_id
                """
            )
            by_chart = {row["chart_id"]: row["count"] for row in cursor.fetchall()}

            return {
                "total_entries": stats["total_entries"],
                "total_size_bytes": stats["total_size_bytes"],
                "total_hits": stats["total_hits"],
                "entries_by_dashboard": by_dashboard,
                "entries_by_chart": by_chart,
            }

    # =========================================================================
    # Share Link Operations
    # =========================================================================

    def create_share_link(
        self,
        dashboard_id: Optional[UUID] = None,
        chart_id: Optional[UUID] = None,
        access_type: ShareAccessType = ShareAccessType.VIEW,
        password: Optional[str] = None,
        expires_at: Optional[datetime] = None,
        allowed_filters: Optional[list[str]] = None,
        created_by: Optional[str] = None,
    ) -> ShareLink:
        """Create a new share link."""
        # Generate secure token
        token = secrets.token_urlsafe(32)

        # Hash password if provided
        password_hash = None
        if password:
            password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO analytics_share_links (
                    dashboard_id, chart_id, token, access_type,
                    password_hash, expires_at, allowed_filters, created_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, dashboard_id, chart_id, token, access_type,
                          password_hash IS NOT NULL as has_password,
                          expires_at, allowed_filters, view_count, created_by, created_at
                """,
                (
                    str(dashboard_id) if dashboard_id else None,
                    str(chart_id) if chart_id else None,
                    token,
                    access_type.value,
                    password_hash,
                    expires_at,
                    json.dumps(allowed_filters or []),
                    created_by,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_share_link(row)

    def get_share_link_by_token(self, token: str) -> Optional[ShareLink]:
        """Get a share link by token."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dashboard_id, chart_id, token, access_type,
                       password_hash IS NOT NULL as has_password,
                       expires_at, allowed_filters, view_count, created_by, created_at
                FROM analytics_share_links
                WHERE token = %s
                """,
                (token,),
            )
            row = cursor.fetchone()
            return self._row_to_share_link(row) if row else None

    def get_share_link_by_id(self, link_id: UUID) -> Optional[ShareLink]:
        """Get a share link by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dashboard_id, chart_id, token, access_type,
                       password_hash IS NOT NULL as has_password,
                       expires_at, allowed_filters, view_count, created_by, created_at
                FROM analytics_share_links
                WHERE id = %s
                """,
                (str(link_id),),
            )
            row = cursor.fetchone()
            return self._row_to_share_link(row) if row else None

    def verify_share_link_password(self, token: str, password: str) -> bool:
        """Verify password for a share link."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT password_hash FROM analytics_share_links WHERE token = %s",
                (token,),
            )
            row = cursor.fetchone()
            if not row or not row["password_hash"]:
                return False

            return bcrypt.checkpw(password.encode(), row["password_hash"].encode())

    def increment_share_view_count(self, token: str) -> None:
        """Increment view count for a share link."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT increment_share_view_count(%s)",
                (token,),
            )

    def list_share_links_for_dashboard(self, dashboard_id: UUID) -> list[ShareLink]:
        """List all share links for a dashboard."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dashboard_id, chart_id, token, access_type,
                       password_hash IS NOT NULL as has_password,
                       expires_at, allowed_filters, view_count, created_by, created_at
                FROM analytics_share_links
                WHERE dashboard_id = %s
                ORDER BY created_at DESC
                """,
                (str(dashboard_id),),
            )
            return [self._row_to_share_link(row) for row in cursor.fetchall()]

    def list_share_links_for_chart(self, chart_id: UUID) -> list[ShareLink]:
        """List all share links for a chart."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dashboard_id, chart_id, token, access_type,
                       password_hash IS NOT NULL as has_password,
                       expires_at, allowed_filters, view_count, created_by, created_at
                FROM analytics_share_links
                WHERE chart_id = %s
                ORDER BY created_at DESC
                """,
                (str(chart_id),),
            )
            return [self._row_to_share_link(row) for row in cursor.fetchall()]

    def delete_share_link(self, link_id: UUID) -> bool:
        """Delete a share link."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM analytics_share_links WHERE id = %s RETURNING id",
                (str(link_id),),
            )
            return cursor.fetchone() is not None

    def delete_expired_share_links(self) -> int:
        """Delete expired share links."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM analytics_share_links WHERE expires_at < NOW()"
            )
            return cursor.rowcount

    # =========================================================================
    # Dashboard Permission Operations
    # =========================================================================

    def get_dashboard_permissions(self, dashboard_id: UUID) -> list[DashboardPermission]:
        """Get all group permissions for a dashboard."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT dga.dashboard_id, dga.group_id, g.name as group_name,
                       dga.access_level, dga.granted_by, dga.granted_at
                FROM dashboard_group_access dga
                JOIN groups g ON g.id = dga.group_id
                WHERE dga.dashboard_id = %s
                ORDER BY g.name
                """,
                (str(dashboard_id),),
            )
            return [self._row_to_dashboard_permission(row) for row in cursor.fetchall()]

    def set_dashboard_permission(
        self,
        dashboard_id: UUID,
        group_id: UUID,
        access_level: DashboardAccessLevel,
        granted_by: Optional[str] = None,
    ) -> DashboardPermission:
        """Set or update a dashboard permission."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO dashboard_group_access (dashboard_id, group_id, access_level, granted_by)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (dashboard_id, group_id) DO UPDATE SET
                    access_level = EXCLUDED.access_level,
                    granted_by = EXCLUDED.granted_by,
                    granted_at = NOW()
                RETURNING dashboard_id, group_id, access_level, granted_by, granted_at
                """,
                (
                    str(dashboard_id),
                    str(group_id),
                    access_level.value,
                    granted_by,
                ),
            )
            row = cursor.fetchone()

            # Get group name
            cursor.execute("SELECT name FROM groups WHERE id = %s", (str(group_id),))
            group_row = cursor.fetchone()

            return DashboardPermission(
                dashboard_id=row["dashboard_id"],
                group_id=row["group_id"],
                group_name=group_row["name"] if group_row else None,
                access_level=DashboardAccessLevel(row["access_level"]),
                granted_by=row["granted_by"],
                granted_at=row["granted_at"],
            )

    def delete_dashboard_permission(self, dashboard_id: UUID, group_id: UUID) -> bool:
        """Remove a dashboard permission."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM dashboard_group_access
                WHERE dashboard_id = %s AND group_id = %s
                RETURNING dashboard_id
                """,
                (str(dashboard_id), str(group_id)),
            )
            return cursor.fetchone() is not None

    def set_dashboard_permissions(
        self,
        dashboard_id: UUID,
        permissions: list[dict[str, Any]],
        granted_by: Optional[str] = None,
    ) -> list[DashboardPermission]:
        """Replace all dashboard permissions."""
        with self._get_cursor() as cursor:
            # Delete existing permissions
            cursor.execute(
                "DELETE FROM dashboard_group_access WHERE dashboard_id = %s",
                (str(dashboard_id),),
            )

            # Insert new permissions
            result = []
            for perm in permissions:
                group_id = perm.get("group_id")
                access_level = perm.get("access_level", "reader")

                if group_id:
                    cursor.execute(
                        """
                        INSERT INTO dashboard_group_access (dashboard_id, group_id, access_level, granted_by)
                        VALUES (%s, %s, %s, %s)
                        RETURNING dashboard_id, group_id, access_level, granted_by, granted_at
                        """,
                        (
                            str(dashboard_id),
                            str(group_id),
                            access_level,
                            granted_by,
                        ),
                    )
                    row = cursor.fetchone()

                    # Get group name
                    cursor.execute("SELECT name FROM groups WHERE id = %s", (str(group_id),))
                    group_row = cursor.fetchone()

                    result.append(DashboardPermission(
                        dashboard_id=row["dashboard_id"],
                        group_id=row["group_id"],
                        group_name=group_row["name"] if group_row else None,
                        access_level=DashboardAccessLevel(row["access_level"]),
                        granted_by=row["granted_by"],
                        granted_at=row["granted_at"],
                    ))

            return result

    def check_dashboard_access(
        self,
        user_id: UUID,
        dashboard_id: UUID,
        required_level: DashboardAccessLevel = DashboardAccessLevel.READER,
    ) -> bool:
        """Check if user has access to dashboard."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT has_dashboard_access(%s, %s, %s)",
                (str(user_id), str(dashboard_id), required_level.value),
            )
            result = cursor.fetchone()
            return result["has_dashboard_access"] if result else False

    # =========================================================================
    # Usage Log Operations
    # =========================================================================

    def log_usage(
        self,
        event_type: AnalyticsEventType,
        dashboard_id: Optional[UUID] = None,
        chart_id: Optional[UUID] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> UsageLogEntry:
        """Log a usage event."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO analytics_usage_log (
                    event_type, dashboard_id, chart_id, user_id, session_id, metadata
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, event_type, dashboard_id, chart_id, user_id, session_id, metadata, created_at
                """,
                (
                    event_type.value,
                    str(dashboard_id) if dashboard_id else None,
                    str(chart_id) if chart_id else None,
                    user_id,
                    session_id,
                    json.dumps(metadata or {}),
                ),
            )
            row = cursor.fetchone()
            return self._row_to_usage_log(row)

    def get_usage_stats(
        self,
        period_start: datetime,
        period_end: datetime,
    ) -> dict[str, Any]:
        """Get usage statistics for a period."""
        with self._get_cursor() as cursor:
            # Total events
            cursor.execute(
                """
                SELECT COUNT(*) as total
                FROM analytics_usage_log
                WHERE created_at BETWEEN %s AND %s
                """,
                (period_start, period_end),
            )
            total = cursor.fetchone()["total"]

            # Events by type
            cursor.execute(
                """
                SELECT event_type, COUNT(*) as count
                FROM analytics_usage_log
                WHERE created_at BETWEEN %s AND %s
                GROUP BY event_type
                """,
                (period_start, period_end),
            )
            by_type = {row["event_type"]: row["count"] for row in cursor.fetchall()}

            # Top dashboards
            cursor.execute(
                """
                SELECT dashboard_id::TEXT, d.name, COUNT(*) as view_count
                FROM analytics_usage_log ul
                JOIN bi_dashboards d ON d.id = ul.dashboard_id
                WHERE ul.created_at BETWEEN %s AND %s
                  AND ul.dashboard_id IS NOT NULL
                GROUP BY dashboard_id, d.name
                ORDER BY view_count DESC
                LIMIT 10
                """,
                (period_start, period_end),
            )
            top_dashboards = [dict(row) for row in cursor.fetchall()]

            # Top charts
            cursor.execute(
                """
                SELECT chart_id::TEXT, c.name, COUNT(*) as view_count
                FROM analytics_usage_log ul
                JOIN bi_charts c ON c.id = ul.chart_id
                WHERE ul.created_at BETWEEN %s AND %s
                  AND ul.chart_id IS NOT NULL
                GROUP BY chart_id, c.name
                ORDER BY view_count DESC
                LIMIT 10
                """,
                (period_start, period_end),
            )
            top_charts = [dict(row) for row in cursor.fetchall()]

            return {
                "total_events": total,
                "events_by_type": by_type,
                "top_dashboards": top_dashboards,
                "top_charts": top_charts,
                "period_start": period_start,
                "period_end": period_end,
            }

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _row_to_cache_entry(self, row: dict) -> CacheEntry:
        """Convert a database row to CacheEntry model."""
        table_identifiers = row["table_identifiers"]
        if isinstance(table_identifiers, str):
            table_identifiers = json.loads(table_identifiers)

        return CacheEntry(
            id=row["id"],
            query_hash=row["query_hash"],
            dashboard_id=row["dashboard_id"],
            chart_id=row["chart_id"],
            table_identifiers=table_identifiers or [],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            hit_count=row["hit_count"],
            last_hit_at=row["last_hit_at"],
            data_size_bytes=row["data_size_bytes"],
        )

    def _row_to_share_link(self, row: dict) -> ShareLink:
        """Convert a database row to ShareLink model."""
        allowed_filters = row["allowed_filters"]
        if isinstance(allowed_filters, str):
            allowed_filters = json.loads(allowed_filters)

        return ShareLink(
            id=row["id"],
            dashboard_id=row["dashboard_id"],
            chart_id=row["chart_id"],
            token=row["token"],
            access_type=ShareAccessType(row["access_type"]),
            has_password=row["has_password"],
            expires_at=row["expires_at"],
            allowed_filters=allowed_filters or [],
            view_count=row["view_count"],
            created_by=row["created_by"],
            created_at=row["created_at"],
        )

    def _row_to_dashboard_permission(self, row: dict) -> DashboardPermission:
        """Convert a database row to DashboardPermission model."""
        return DashboardPermission(
            dashboard_id=row["dashboard_id"],
            group_id=row["group_id"],
            group_name=row.get("group_name"),
            access_level=DashboardAccessLevel(row["access_level"]),
            granted_by=row["granted_by"],
            granted_at=row["granted_at"],
        )

    def _row_to_usage_log(self, row: dict) -> UsageLogEntry:
        """Convert a database row to UsageLogEntry model."""
        metadata = row["metadata"]
        if isinstance(metadata, str):
            metadata = json.loads(metadata)

        return UsageLogEntry(
            id=row["id"],
            event_type=AnalyticsEventType(row["event_type"]),
            dashboard_id=row["dashboard_id"],
            chart_id=row["chart_id"],
            user_id=row["user_id"],
            session_id=row["session_id"],
            metadata=metadata or {},
            created_at=row["created_at"],
        )
