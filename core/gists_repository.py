"""Repository for Gists module database operations."""

import json
import logging
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Generator, Optional
from uuid import UUID

import psycopg2
from psycopg2.extras import RealDictCursor

from models.gists import (
    ChangeType,
    Gist,
    GistCreate,
    GistGroupAccess,
    GistLanguage,
    GistListFilters,
    GistListResponse,
    GistSummary,
    GistTag,
    GistUpdate,
    GistVersion,
    GistVisibility,
    TagSuggestion,
)

logger = logging.getLogger(__name__)


class GistsRepository:
    """Repository for Gist CRUD operations."""

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string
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

    # =========================================================================
    # Gist CRUD
    # =========================================================================

    def create_gist(
        self,
        gist: GistCreate,
        owner_id: UUID,
    ) -> Gist:
        """Create a new gist with tags and group access."""
        with self._get_cursor() as cursor:
            # Create the gist with file data
            cursor.execute(
                """
                INSERT INTO gists (title, description, language, content, owner_id, visibility)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, title, description, language, content, owner_id, visibility,
                          fork_of, version, view_count, created_at, updated_at
                """,
                (
                    gist.title,
                    gist.description,
                    gist.language.value,
                    gist.content,
                    str(owner_id),
                    gist.visibility.value,
                ),
            )
            gist_row = cursor.fetchone()
            gist_id = gist_row["id"]

            # Create or get tags and associate them
            tags = self._create_and_associate_tags(cursor, gist_id, gist.tags)

            # Add group access if visibility is group
            groups = []
            if gist.visibility == GistVisibility.GROUP and gist.group_ids:
                groups = self._set_group_access(cursor, gist_id, gist.group_ids, owner_id)

            # Save initial version
            self._save_version(
                cursor,
                gist_id,
                1,
                gist.title,
                gist.description,
                gist.language.value,
                gist.content,
                ChangeType.CREATE,
                owner_id,
            )

            # Get owner info
            owner_name, owner_email = self._get_user_info(cursor, owner_id)

            return Gist(
                id=gist_row["id"],
                title=gist_row["title"],
                description=gist_row["description"],
                language=GistLanguage(gist_row["language"]),
                content=gist_row["content"],
                owner_id=gist_row["owner_id"],
                owner_name=owner_name,
                owner_email=owner_email,
                visibility=GistVisibility(gist_row["visibility"]),
                groups=groups,
                is_starred=False,
                star_count=0,
                fork_of=gist_row["fork_of"],
                version=gist_row["version"],
                view_count=gist_row["view_count"],
                tags=tags,
                created_at=gist_row["created_at"],
                updated_at=gist_row["updated_at"],
            )

    def get_gist(
        self,
        gist_id: UUID,
        user_id: Optional[UUID] = None,
        increment_view: bool = False,
    ) -> Optional[Gist]:
        """Get a gist by ID with visibility check."""
        with self._get_cursor() as cursor:
            # Get gist
            cursor.execute(
                """
                SELECT g.id, g.title, g.description, g.language, g.content,
                       g.owner_id, g.visibility, g.fork_of, g.version, g.view_count,
                       g.created_at, g.updated_at,
                       u.display_name as owner_name, u.email as owner_email
                FROM gists g
                LEFT JOIN users u ON u.id = g.owner_id
                WHERE g.id = %s
                """,
                (str(gist_id),),
            )
            gist_row = cursor.fetchone()
            if not gist_row:
                return None

            # Check visibility
            if user_id and not self._can_view_gist(cursor, user_id, gist_row):
                return None

            # Increment view count if requested
            if increment_view and user_id and str(user_id) != str(gist_row["owner_id"]):
                cursor.execute(
                    "UPDATE gists SET view_count = view_count + 1 WHERE id = %s",
                    (str(gist_id),),
                )
                gist_row["view_count"] += 1

            # Get tags
            tags = self._get_gist_tags(cursor, gist_id)

            # Get group access
            groups = self._get_group_access(cursor, gist_id)

            # Check if starred by user
            is_starred = False
            if user_id:
                cursor.execute(
                    "SELECT 1 FROM gist_stars WHERE user_id = %s AND gist_id = %s",
                    (str(user_id), str(gist_id)),
                )
                is_starred = cursor.fetchone() is not None

            # Get star count
            cursor.execute(
                "SELECT COUNT(*) FROM gist_stars WHERE gist_id = %s",
                (str(gist_id),),
            )
            star_count = cursor.fetchone()["count"]

            return Gist(
                id=gist_row["id"],
                title=gist_row["title"],
                description=gist_row["description"],
                language=GistLanguage(gist_row["language"]),
                content=gist_row["content"],
                owner_id=gist_row["owner_id"],
                owner_name=gist_row["owner_name"],
                owner_email=gist_row["owner_email"],
                visibility=GistVisibility(gist_row["visibility"]),
                groups=groups,
                is_starred=is_starred,
                star_count=star_count,
                fork_of=gist_row["fork_of"],
                version=gist_row["version"],
                view_count=gist_row["view_count"],
                tags=tags,
                created_at=gist_row["created_at"],
                updated_at=gist_row["updated_at"],
            )

    def list_gists(
        self,
        filters: GistListFilters,
        user_id: UUID,
    ) -> GistListResponse:
        """List gists with filters."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list[Any] = []

            # Scope filtering
            if filters.scope == "my":
                conditions.append("g.owner_id = %s")
                params.append(str(user_id))
            elif filters.scope == "starred":
                conditions.append("EXISTS (SELECT 1 FROM gist_stars gs WHERE gs.gist_id = g.id AND gs.user_id = %s)")
                params.append(str(user_id))
            elif filters.scope == "group":
                if filters.group_ids:
                    # Filter by specific groups
                    conditions.append("""
                        g.visibility = 'group' AND EXISTS (
                            SELECT 1 FROM gist_group_access gga
                            WHERE gga.gist_id = g.id AND gga.group_id = ANY(%s)
                        )
                    """)
                    params.append([str(gid) for gid in filters.group_ids])
                else:
                    # All groups the user is a member of
                    conditions.append("""
                        g.visibility = 'group' AND EXISTS (
                            SELECT 1 FROM gist_group_access gga
                            JOIN user_groups ug ON ug.group_id = gga.group_id
                            WHERE gga.gist_id = g.id AND ug.user_id = %s
                        )
                    """)
                    params.append(str(user_id))
            elif filters.scope == "public":
                conditions.append("g.visibility = 'public'")

            # Tag filtering
            if filters.tags:
                conditions.append("""
                    EXISTS (
                        SELECT 1 FROM gist_tag_associations gta
                        JOIN gist_tags gt ON gt.id = gta.tag_id
                        WHERE gta.gist_id = g.id AND gt.name = ANY(%s)
                    )
                """)
                params.append(filters.tags)

            # Language filtering
            if filters.language:
                conditions.append("g.language = %s")
                params.append(filters.language.value)

            # Search filtering
            if filters.search:
                conditions.append("""
                    to_tsvector('english', coalesce(g.title, '') || ' ' || coalesce(g.description, '') || ' ' || coalesce(g.content, ''))
                    @@ plainto_tsquery('english', %s)
                """)
                params.append(filters.search)

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            # Sorting
            sort_column = {
                "updated": "g.updated_at",
                "created": "g.created_at",
                "title": "g.title",
                "stars": "(SELECT COUNT(*) FROM gist_stars gs WHERE gs.gist_id = g.id)",
            }.get(filters.sort_by, "g.updated_at")
            sort_order = "DESC" if filters.sort_order == "desc" else "ASC"

            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) FROM gists g {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            # Get paginated results
            offset = (filters.page - 1) * filters.limit
            query_params = params + [filters.limit, offset]

            cursor.execute(
                f"""
                SELECT g.id, g.title, g.description, g.language, g.owner_id, g.visibility,
                       g.fork_of, g.version, g.view_count, g.created_at, g.updated_at,
                       u.display_name as owner_name, u.email as owner_email,
                       (SELECT COUNT(*) FROM gist_stars gs WHERE gs.gist_id = g.id) as star_count,
                       EXISTS (SELECT 1 FROM gist_stars gs WHERE gs.gist_id = g.id AND gs.user_id = %s) as is_starred
                FROM gists g
                LEFT JOIN users u ON u.id = g.owner_id
                {where_clause}
                ORDER BY {sort_column} {sort_order}
                LIMIT %s OFFSET %s
                """,
                [str(user_id)] + query_params,
            )
            rows = cursor.fetchall()

            gists = []
            for row in rows:
                tags = self._get_gist_tags(cursor, row["id"])
                gists.append(
                    GistSummary(
                        id=row["id"],
                        title=row["title"],
                        description=row["description"],
                        language=GistLanguage(row["language"]),
                        owner_id=row["owner_id"],
                        owner_name=row["owner_name"],
                        owner_email=row["owner_email"],
                        visibility=GistVisibility(row["visibility"]),
                        is_starred=row["is_starred"],
                        star_count=row["star_count"],
                        fork_of=row["fork_of"],
                        version=row["version"],
                        view_count=row["view_count"],
                        tags=tags,
                        created_at=row["created_at"],
                        updated_at=row["updated_at"],
                    )
                )

            return GistListResponse(
                gists=gists,
                total=total,
                page=filters.page,
                limit=filters.limit,
                has_more=(filters.page * filters.limit) < total,
            )

    def update_gist(
        self,
        gist_id: UUID,
        update: GistUpdate,
        user_id: UUID,
    ) -> Optional[Gist]:
        """Update a gist."""
        with self._get_cursor() as cursor:
            # Get current gist and verify ownership
            cursor.execute(
                """SELECT owner_id, title, description, language, content, visibility, version
                FROM gists WHERE id = %s""",
                (str(gist_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None
            if str(current["owner_id"]) != str(user_id):
                return None

            # Build update values
            new_title = update.title if update.title is not None else current["title"]
            new_description = update.description if update.description is not None else current["description"]
            new_language = update.language.value if update.language is not None else current["language"]
            new_content = update.content if update.content is not None else current["content"]
            new_visibility = update.visibility.value if update.visibility is not None else current["visibility"]

            # Update gist
            cursor.execute(
                """
                UPDATE gists
                SET title = %s, description = %s, language = %s, content = %s, visibility = %s
                WHERE id = %s
                RETURNING id, title, description, language, content, owner_id, visibility,
                          fork_of, version, view_count, created_at, updated_at
                """,
                (new_title, new_description, new_language, new_content, new_visibility, str(gist_id)),
            )
            gist_row = cursor.fetchone()

            # Update tags if provided
            if update.tags is not None:
                # Remove existing associations
                cursor.execute(
                    "DELETE FROM gist_tag_associations WHERE gist_id = %s",
                    (str(gist_id),),
                )
                # Create new associations
                self._create_and_associate_tags(cursor, gist_id, update.tags)

            # Update group access if provided
            if update.group_ids is not None:
                self._set_group_access(cursor, gist_id, update.group_ids, user_id)

            # Save version
            self._save_version(
                cursor,
                gist_id,
                gist_row["version"],
                new_title,
                new_description,
                new_language,
                new_content,
                ChangeType.UPDATE,
                user_id,
                update.change_reason,
            )

            # Get remaining data
            tags = self._get_gist_tags(cursor, gist_id)
            groups = self._get_group_access(cursor, gist_id)
            owner_name, owner_email = self._get_user_info(cursor, user_id)

            # Check star status
            cursor.execute(
                "SELECT 1 FROM gist_stars WHERE user_id = %s AND gist_id = %s",
                (str(user_id), str(gist_id)),
            )
            is_starred = cursor.fetchone() is not None

            cursor.execute(
                "SELECT COUNT(*) FROM gist_stars WHERE gist_id = %s",
                (str(gist_id),),
            )
            star_count = cursor.fetchone()["count"]

            return Gist(
                id=gist_row["id"],
                title=gist_row["title"],
                description=gist_row["description"],
                language=GistLanguage(gist_row["language"]),
                content=gist_row["content"],
                owner_id=gist_row["owner_id"],
                owner_name=owner_name,
                owner_email=owner_email,
                visibility=GistVisibility(gist_row["visibility"]),
                groups=groups,
                is_starred=is_starred,
                star_count=star_count,
                fork_of=gist_row["fork_of"],
                version=gist_row["version"],
                view_count=gist_row["view_count"],
                tags=tags,
                created_at=gist_row["created_at"],
                updated_at=gist_row["updated_at"],
            )

    def delete_gist(self, gist_id: UUID, user_id: UUID) -> bool:
        """Delete a gist (owner only)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM gists WHERE id = %s AND owner_id = %s RETURNING id",
                (str(gist_id), str(user_id)),
            )
            return cursor.fetchone() is not None

    def is_owner(self, gist_id: UUID, user_id: UUID) -> bool:
        """Check if user is the owner of a gist."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM gists WHERE id = %s AND owner_id = %s",
                (str(gist_id), str(user_id)),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Star Operations
    # =========================================================================

    def star_gist(self, gist_id: UUID, user_id: UUID) -> bool:
        """Star a gist."""
        with self._get_cursor() as cursor:
            try:
                cursor.execute(
                    """
                    INSERT INTO gist_stars (user_id, gist_id)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (str(user_id), str(gist_id)),
                )
                return True
            except Exception:
                return False

    def unstar_gist(self, gist_id: UUID, user_id: UUID) -> bool:
        """Unstar a gist."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM gist_stars WHERE user_id = %s AND gist_id = %s RETURNING user_id",
                (str(user_id), str(gist_id)),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Version History
    # =========================================================================

    def get_versions(
        self,
        gist_id: UUID,
        limit: int = 50,
    ) -> list[GistVersion]:
        """Get version history for a gist."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT gv.id, gv.gist_id, gv.version, gv.title, gv.description,
                       gv.language, gv.content,
                       gv.change_type, gv.changed_by, gv.changed_at, gv.change_reason,
                       u.display_name as changed_by_name
                FROM gist_versions gv
                LEFT JOIN users u ON u.id = gv.changed_by
                WHERE gv.gist_id = %s
                ORDER BY gv.version DESC
                LIMIT %s
                """,
                (str(gist_id), limit),
            )
            rows = cursor.fetchall()

            return [
                GistVersion(
                    id=row["id"],
                    gist_id=row["gist_id"],
                    version=row["version"],
                    title=row["title"],
                    description=row["description"],
                    language=GistLanguage(row["language"]),
                    content=row["content"],
                    change_type=ChangeType(row["change_type"]),
                    changed_by=row["changed_by"],
                    changed_by_name=row["changed_by_name"],
                    changed_at=row["changed_at"],
                    change_reason=row["change_reason"],
                )
                for row in rows
            ]

    def restore_version(
        self,
        gist_id: UUID,
        version: int,
        user_id: UUID,
        reason: Optional[str] = None,
    ) -> Optional[Gist]:
        """Restore a gist to a specific version."""
        with self._get_cursor() as cursor:
            # Verify ownership
            cursor.execute(
                "SELECT owner_id FROM gists WHERE id = %s",
                (str(gist_id),),
            )
            gist = cursor.fetchone()
            if not gist or str(gist["owner_id"]) != str(user_id):
                return None

            # Get target version
            cursor.execute(
                """SELECT title, description, language, content
                FROM gist_versions WHERE gist_id = %s AND version = %s""",
                (str(gist_id), version),
            )
            target = cursor.fetchone()
            if not target:
                return None

            # Update gist with version data
            cursor.execute(
                """
                UPDATE gists
                SET title = %s, description = %s, language = %s, content = %s
                WHERE id = %s
                RETURNING version
                """,
                (target["title"], target["description"],
                 target["language"], target["content"], str(gist_id)),
            )
            new_version = cursor.fetchone()["version"]

            # Save restore version
            self._save_version(
                cursor,
                gist_id,
                new_version,
                target["title"],
                target["description"],
                target["language"],
                target["content"],
                ChangeType.RESTORE,
                user_id,
                reason or f"Restored to version {version}",
            )

            # Return updated gist
            return self.get_gist(gist_id, user_id)

    # =========================================================================
    # Tag Operations
    # =========================================================================

    def get_tag_suggestions(
        self,
        prefix: str,
        limit: int = 10,
    ) -> list[TagSuggestion]:
        """Get tag suggestions based on prefix."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT name, usage_count
                FROM gist_tags
                WHERE name LIKE %s
                ORDER BY usage_count DESC, name
                LIMIT %s
                """,
                (f"{prefix.lower()}%", limit),
            )
            return [
                TagSuggestion(name=row["name"], usage_count=row["usage_count"])
                for row in cursor.fetchall()
            ]

    def get_popular_tags(self, limit: int = 20) -> list[TagSuggestion]:
        """Get most popular tags."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT name, usage_count
                FROM gist_tags
                WHERE usage_count > 0
                ORDER BY usage_count DESC, name
                LIMIT %s
                """,
                (limit,),
            )
            return [
                TagSuggestion(name=row["name"], usage_count=row["usage_count"])
                for row in cursor.fetchall()
            ]

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _can_view_gist(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
        gist_row: dict,
    ) -> bool:
        """Check if user can view a gist."""
        # Owner can always view
        if str(gist_row["owner_id"]) == str(user_id):
            return True

        visibility = gist_row["visibility"]

        if visibility == "public":
            return True
        elif visibility == "group":
            cursor.execute(
                """
                SELECT 1 FROM gist_group_access gga
                JOIN user_groups ug ON ug.group_id = gga.group_id
                WHERE gga.gist_id = %s AND ug.user_id = %s
                LIMIT 1
                """,
                (str(gist_row["id"]), str(user_id)),
            )
            return cursor.fetchone() is not None
        else:
            return False

    def _get_user_info(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
    ) -> tuple[Optional[str], Optional[str]]:
        """Get user display name and email."""
        cursor.execute(
            "SELECT display_name, email FROM users WHERE id = %s",
            (str(user_id),),
        )
        row = cursor.fetchone()
        if row:
            return row["display_name"], row["email"]
        return None, None

    def _get_gist_tags(
        self,
        cursor: RealDictCursor,
        gist_id: UUID,
    ) -> list[GistTag]:
        """Get tags for a gist."""
        cursor.execute(
            """
            SELECT gt.id, gt.name, gt.usage_count
            FROM gist_tags gt
            JOIN gist_tag_associations gta ON gta.tag_id = gt.id
            WHERE gta.gist_id = %s
            ORDER BY gt.name
            """,
            (str(gist_id),),
        )
        return [
            GistTag(id=row["id"], name=row["name"], usage_count=row["usage_count"])
            for row in cursor.fetchall()
        ]

    def _get_group_access(
        self,
        cursor: RealDictCursor,
        gist_id: UUID,
    ) -> list[GistGroupAccess]:
        """Get groups with access to a gist."""
        cursor.execute(
            """
            SELECT gga.group_id, g.name as group_name, gga.granted_at, gga.granted_by
            FROM gist_group_access gga
            JOIN groups g ON g.id = gga.group_id
            WHERE gga.gist_id = %s
            ORDER BY g.name
            """,
            (str(gist_id),),
        )
        return [
            GistGroupAccess(
                group_id=row["group_id"],
                group_name=row["group_name"],
                granted_at=row["granted_at"],
                granted_by=row["granted_by"],
            )
            for row in cursor.fetchall()
        ]

    def _create_and_associate_tags(
        self,
        cursor: RealDictCursor,
        gist_id: UUID,
        tag_names: list[str],
    ) -> list[GistTag]:
        """Create tags if needed and associate them with a gist."""
        tags = []
        for name in tag_names:
            name = name.lower().strip()
            if not name:
                continue

            # Insert or get tag
            cursor.execute(
                """
                INSERT INTO gist_tags (name)
                VALUES (%s)
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                RETURNING id, name, usage_count
                """,
                (name,),
            )
            tag_row = cursor.fetchone()

            # Create association
            cursor.execute(
                """
                INSERT INTO gist_tag_associations (gist_id, tag_id)
                VALUES (%s, %s)
                ON CONFLICT DO NOTHING
                """,
                (str(gist_id), str(tag_row["id"])),
            )

            tags.append(
                GistTag(
                    id=tag_row["id"],
                    name=tag_row["name"],
                    usage_count=tag_row["usage_count"],
                )
            )

        return tags

    def _set_group_access(
        self,
        cursor: RealDictCursor,
        gist_id: UUID,
        group_ids: list[UUID],
        granted_by: UUID,
    ) -> list[GistGroupAccess]:
        """Set group access for a gist (replaces existing)."""
        # Remove existing access
        cursor.execute(
            "DELETE FROM gist_group_access WHERE gist_id = %s",
            (str(gist_id),),
        )

        # Add new access
        for group_id in group_ids:
            cursor.execute(
                """
                INSERT INTO gist_group_access (gist_id, group_id, granted_by)
                VALUES (%s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (str(gist_id), str(group_id), str(granted_by)),
            )

        return self._get_group_access(cursor, gist_id)

    def _save_version(
        self,
        cursor: RealDictCursor,
        gist_id: UUID,
        version: int,
        title: str,
        description: Optional[str],
        language: str,
        content: str,
        change_type: ChangeType,
        changed_by: UUID,
        change_reason: Optional[str] = None,
    ) -> None:
        """Save a gist version to history."""
        cursor.execute(
            """
            INSERT INTO gist_versions (gist_id, version, title, description, language, content,
                                       change_type, changed_by, change_reason)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (gist_id, version) DO UPDATE
            SET title = EXCLUDED.title, description = EXCLUDED.description,
                language = EXCLUDED.language, content = EXCLUDED.content,
                change_type = EXCLUDED.change_type, changed_by = EXCLUDED.changed_by,
                change_reason = EXCLUDED.change_reason
            """,
            (
                str(gist_id),
                version,
                title,
                description,
                language,
                content,
                change_type.value,
                str(changed_by),
                change_reason,
            ),
        )

    # =========================================================================
    # Health Check
    # =========================================================================

    def health_check(self) -> bool:
        """Check if database is accessible."""
        try:
            with self._get_cursor() as cursor:
                cursor.execute("SELECT 1")
                return True
        except Exception:
            return False
