"""Namespace management endpoints."""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.catalog import Catalog
from models import Catalog as CatalogModel, Namespace, Quality

router = APIRouter(prefix="/namespaces", tags=["Namespaces"])

# Global catalog instance
_catalog: Optional[Catalog] = None


def get_catalog() -> Catalog:
    """Get or create the catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog


def set_catalog(catalog: Catalog) -> None:
    """Set the catalog instance (for dependency injection)."""
    global _catalog
    _catalog = catalog


class CatalogDefinition(BaseModel):
    """Catalog definition for API requests."""
    name: str
    description: Optional[str] = None


class NamespaceDefinition(BaseModel):
    """Namespace definition for API requests."""
    name: str
    quality: str = "bronze"  # bronze, silver, gold
    description: Optional[str] = None


class CreateNamespaceRequest(BaseModel):
    """Request to create a namespace."""
    catalog: CatalogDefinition
    namespace: NamespaceDefinition


@router.get("")
def list_namespaces():
    """List all namespaces."""
    catalog = get_catalog()
    return {"namespaces": catalog.list_namespaces()}


@router.post("")
def create_namespace(request: CreateNamespaceRequest):
    """Create a new namespace (catalog.namespace)."""
    catalog = get_catalog()

    try:
        catalog_model = CatalogModel(name=request.catalog.name, description=request.catalog.description)
        quality = Quality(request.namespace.quality)
        namespace_model = Namespace(
            name=request.namespace.name,
            quality=quality,
            description=request.namespace.description,
        )
        namespace = catalog.create_namespace_from_models(catalog_model, namespace_model)
        return {"namespace": namespace}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
