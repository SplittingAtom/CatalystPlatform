"""Unit tests for Dashboard Collections module."""

import pytest
from datetime import datetime
from uuid import UUID, uuid4
from unittest.mock import MagicMock, patch

from models.collections import (
    Collection,
    CollectionCreate,
    CollectionUpdate,
    CollectionSummary,
    CollectionItem,
    CollectionItemAdd,
    CollectionPermission,
    CollectionTreeNode,
    CollectionTreeResponse,
    MoveDashboardRequest,
    MoveCollectionRequest,
)
from models.analytics import DashboardAccessLevel


class TestCollectionModels:
    """Test Pydantic models for collections."""

    def test_collection_create_minimal(self):
        """Test creating a collection with minimal required fields."""
        create = CollectionCreate(name="Test Collection")
        assert create.name == "Test Collection"
        assert create.description is None
        assert create.icon == "folder"
        assert create.parent_id is None
        assert create.is_public is False
        assert create.position == 0

    def test_collection_create_full(self):
        """Test creating a collection with all fields."""
        parent_id = uuid4()
        create = CollectionCreate(
            name="Marketing Reports",
            description="All marketing dashboards",
            icon="briefcase",
            parent_id=parent_id,
            is_public=True,
            position=5,
        )
        assert create.name == "Marketing Reports"
        assert create.description == "All marketing dashboards"
        assert create.icon == "briefcase"
        assert create.parent_id == parent_id
        assert create.is_public is True
        assert create.position == 5

    def test_collection_create_name_validation(self):
        """Test that name is required and validated."""
        with pytest.raises(Exception):
            CollectionCreate(name="")

    def test_collection_update_optional_fields(self):
        """Test that all update fields are optional."""
        update = CollectionUpdate()
        assert update.name is None
        assert update.description is None
        assert update.icon is None
        assert update.parent_id is None
        assert update.is_public is None
        assert update.position is None

    def test_collection_update_partial(self):
        """Test partial update."""
        update = CollectionUpdate(name="New Name", is_public=True)
        assert update.name == "New Name"
        assert update.is_public is True
        assert update.description is None

    def test_collection_model(self):
        """Test Collection response model."""
        now = datetime.utcnow()
        collection = Collection(
            id=uuid4(),
            name="Test",
            description="Test collection",
            icon="folder",
            parent_id=None,
            owner_id=uuid4(),
            is_public=False,
            position=0,
            created_at=now,
            updated_at=now,
        )
        assert collection.name == "Test"
        assert collection.description == "Test collection"

    def test_collection_summary(self):
        """Test CollectionSummary model."""
        summary = CollectionSummary(
            id=uuid4(),
            name="Test",
            description=None,
            icon="folder",
            parent_id=None,
            is_public=True,
            dashboard_count=5,
            child_count=2,
            position=0,
        )
        assert summary.dashboard_count == 5
        assert summary.child_count == 2


class TestCollectionItemModels:
    """Test collection item models."""

    def test_collection_item_add(self):
        """Test adding dashboard to collection request."""
        dashboard_id = uuid4()
        add = CollectionItemAdd(dashboard_id=dashboard_id, position=3)
        assert add.dashboard_id == dashboard_id
        assert add.position == 3

    def test_collection_item_add_no_position(self):
        """Test adding dashboard without position."""
        dashboard_id = uuid4()
        add = CollectionItemAdd(dashboard_id=dashboard_id)
        assert add.dashboard_id == dashboard_id
        assert add.position is None

    def test_collection_item(self):
        """Test collection item response."""
        now = datetime.utcnow()
        item = CollectionItem(
            collection_id=uuid4(),
            dashboard_id=uuid4(),
            position=0,
            added_at=now,
            added_by=uuid4(),
            dashboard_name="Test Dashboard",
            dashboard_description="Test description",
        )
        assert item.position == 0
        assert item.dashboard_name == "Test Dashboard"


class TestCollectionPermissionModels:
    """Test collection permission models."""

    def test_collection_permission(self):
        """Test permission model."""
        now = datetime.utcnow()
        perm = CollectionPermission(
            collection_id=uuid4(),
            group_id=uuid4(),
            group_name="Analysts",
            access_level=DashboardAccessLevel.CONTRIBUTOR,
            granted_by=uuid4(),
            granted_at=now,
        )
        assert perm.group_name == "Analysts"
        assert perm.access_level == DashboardAccessLevel.CONTRIBUTOR


class TestCollectionTreeModels:
    """Test tree structure models."""

    def test_collection_tree_node(self):
        """Test tree node model."""
        node = CollectionTreeNode(
            id=uuid4(),
            name="Parent",
            description="Parent collection",
            icon="folder",
            is_public=True,
            dashboard_count=3,
            children=[],
            dashboards=[],
        )
        assert node.name == "Parent"
        assert node.dashboard_count == 3
        assert len(node.children) == 0

    def test_collection_tree_node_nested(self):
        """Test nested tree nodes."""
        child = CollectionTreeNode(
            id=uuid4(),
            name="Child",
            description=None,
            icon="folder",
            is_public=False,
            dashboard_count=1,
        )
        parent = CollectionTreeNode(
            id=uuid4(),
            name="Parent",
            description=None,
            icon="folder",
            is_public=True,
            dashboard_count=0,
            children=[child],
        )
        assert len(parent.children) == 1
        assert parent.children[0].name == "Child"

    def test_collection_tree_response(self):
        """Test tree response model."""
        response = CollectionTreeResponse(
            collections=[],
            uncategorized_dashboards=[],
        )
        assert len(response.collections) == 0
        assert len(response.uncategorized_dashboards) == 0


class TestMoveModels:
    """Test move request models."""

    def test_move_dashboard_request(self):
        """Test move dashboard request."""
        req = MoveDashboardRequest(
            dashboard_id=uuid4(),
            target_collection_id=uuid4(),
            position=2,
        )
        assert req.target_collection_id is not None
        assert req.position == 2

    def test_move_dashboard_to_uncategorized(self):
        """Test moving dashboard to uncategorized (no collection)."""
        req = MoveDashboardRequest(
            dashboard_id=uuid4(),
            target_collection_id=None,
        )
        assert req.target_collection_id is None

    def test_move_collection_request(self):
        """Test move collection request."""
        req = MoveCollectionRequest(
            target_parent_id=uuid4(),
            position=0,
        )
        assert req.target_parent_id is not None

    def test_move_collection_to_root(self):
        """Test moving collection to root level."""
        req = MoveCollectionRequest(target_parent_id=None)
        assert req.target_parent_id is None


class TestCollectionsRepository:
    """Test collections repository (mocked)."""

    @patch("core.collections_repository.CollectionsRepository._get_cursor")
    def test_create_collection(self, mock_cursor):
        """Test creating a collection via repository."""
        from core.collections_repository import CollectionsRepository

        # Mock the cursor context manager
        mock_ctx = MagicMock()
        mock_cursor.return_value.__enter__ = MagicMock(return_value=mock_ctx)
        mock_cursor.return_value.__exit__ = MagicMock(return_value=False)

        # Mock the database response
        now = datetime.utcnow()
        collection_id = uuid4()
        mock_ctx.fetchone.return_value = {
            "id": collection_id,
            "name": "Test Collection",
            "description": "Test",
            "icon": "folder",
            "parent_id": None,
            "owner_id": None,
            "is_public": False,
            "position": 0,
            "created_at": now,
            "updated_at": now,
        }

        repo = CollectionsRepository("postgresql://test:test@localhost/test")
        create = CollectionCreate(name="Test Collection", description="Test")
        result = repo.create_collection(create)

        assert result.id == collection_id
        assert result.name == "Test Collection"
        assert mock_ctx.execute.called

    @patch("core.collections_repository.CollectionsRepository._get_cursor")
    def test_get_collection(self, mock_cursor):
        """Test getting a collection by ID."""
        from core.collections_repository import CollectionsRepository

        mock_ctx = MagicMock()
        mock_cursor.return_value.__enter__ = MagicMock(return_value=mock_ctx)
        mock_cursor.return_value.__exit__ = MagicMock(return_value=False)

        now = datetime.utcnow()
        collection_id = uuid4()
        mock_ctx.fetchone.return_value = {
            "id": collection_id,
            "name": "Test",
            "description": None,
            "icon": "folder",
            "parent_id": None,
            "owner_id": None,
            "is_public": True,
            "position": 0,
            "created_at": now,
            "updated_at": now,
        }

        repo = CollectionsRepository("postgresql://test:test@localhost/test")
        result = repo.get_collection(collection_id)

        assert result is not None
        assert result.id == collection_id
        assert result.is_public is True

    @patch("core.collections_repository.CollectionsRepository._get_cursor")
    def test_get_collection_not_found(self, mock_cursor):
        """Test getting a non-existent collection."""
        from core.collections_repository import CollectionsRepository

        mock_ctx = MagicMock()
        mock_cursor.return_value.__enter__ = MagicMock(return_value=mock_ctx)
        mock_cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_ctx.fetchone.return_value = None

        repo = CollectionsRepository("postgresql://test:test@localhost/test")
        result = repo.get_collection(uuid4())

        assert result is None

    @patch("core.collections_repository.CollectionsRepository._get_cursor")
    def test_delete_collection(self, mock_cursor):
        """Test deleting a collection."""
        from core.collections_repository import CollectionsRepository

        mock_ctx = MagicMock()
        mock_cursor.return_value.__enter__ = MagicMock(return_value=mock_ctx)
        mock_cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_ctx.fetchone.return_value = {"id": uuid4()}

        repo = CollectionsRepository("postgresql://test:test@localhost/test")
        result = repo.delete_collection(uuid4())

        assert result is True

    @patch("core.collections_repository.CollectionsRepository._get_cursor")
    def test_delete_collection_not_found(self, mock_cursor):
        """Test deleting a non-existent collection."""
        from core.collections_repository import CollectionsRepository

        mock_ctx = MagicMock()
        mock_cursor.return_value.__enter__ = MagicMock(return_value=mock_ctx)
        mock_cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_ctx.fetchone.return_value = None

        repo = CollectionsRepository("postgresql://test:test@localhost/test")
        result = repo.delete_collection(uuid4())

        assert result is False
