"""
Notebook file management.

Handles CRUD operations for notebook files stored in /data/notebooks.
"""

import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from models.notebook import (
    CreateFolderRequest,
    CreateNotebookRequest,
    FileListResponse,
    FolderInfo,
    Notebook,
    NotebookFileInfo,
    NotebookMetadata,
)

logger = logging.getLogger(__name__)

# Default notebooks directory - can be overridden via environment
NOTEBOOKS_ROOT = Path(os.getenv("NOTEBOOKS_PATH", "/data/notebooks"))


class NotebookFileManager:
    """Manages notebook files on disk."""

    def __init__(self, root_path: Optional[Path] = None):
        self.root = root_path or NOTEBOOKS_ROOT
        self._ensure_root_exists()

    def _ensure_root_exists(self) -> None:
        """Ensure the notebooks root directory exists."""
        self.root.mkdir(parents=True, exist_ok=True)

    def _generate_cell_id(self) -> str:
        """Generate a short random cell ID."""
        import random
        import string
        chars = string.ascii_lowercase + string.digits
        return ''.join(random.choice(chars) for _ in range(8))

    def _validate_path(self, path: str) -> Path:
        """
        Validate and normalize a path to prevent directory traversal.

        Args:
            path: Relative path from notebooks root

        Returns:
            Resolved absolute path

        Raises:
            ValueError: If path escapes the root directory
        """
        # Remove leading slashes and normalize
        clean_path = path.lstrip("/").replace("\\", "/")

        # Resolve the full path
        full_path = (self.root / clean_path).resolve()

        # Ensure it's within the root
        try:
            full_path.relative_to(self.root.resolve())
        except ValueError:
            raise ValueError(f"Path traversal attempt detected: {path}")

        return full_path

    def _get_relative_path(self, absolute_path: Path) -> str:
        """Get the relative path from the notebooks root."""
        return str(absolute_path.relative_to(self.root))

    def list_files(self, folder: str = "") -> FileListResponse:
        """
        List notebooks and folders in a directory.

        Args:
            folder: Relative folder path (empty for root)

        Returns:
            FileListResponse with items
        """
        folder_path = self._validate_path(folder)

        if not folder_path.exists():
            folder_path.mkdir(parents=True, exist_ok=True)

        items: list[NotebookFileInfo | FolderInfo] = []

        for entry in sorted(folder_path.iterdir()):
            if entry.name.startswith("."):
                continue  # Skip hidden files

            rel_path = self._get_relative_path(entry)

            if entry.is_dir():
                items.append(FolderInfo(
                    path=rel_path,
                    name=entry.name
                ))
            elif entry.suffix == ".ipynb":
                try:
                    stat = entry.stat()
                    notebook = self._read_notebook_metadata(entry)
                    items.append(NotebookFileInfo(
                        path=rel_path,
                        name=entry.stem,
                        size=stat.st_size,
                        modified_at=datetime.fromtimestamp(stat.st_mtime),
                        cell_count=len(notebook.get("cells", [])),
                        source_module=notebook.get("metadata", {}).get("source_module")
                    ))
                except Exception as e:
                    logger.warning(f"Failed to read notebook {entry}: {e}")

        return FileListResponse(path=folder, items=items)

    def _read_notebook_metadata(self, path: Path) -> dict[str, Any]:
        """Read just the metadata from a notebook file."""
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def get_notebook(self, path: str) -> Notebook:
        """
        Read a notebook file.

        Args:
            path: Relative path to the notebook

        Returns:
            Notebook model
        """
        file_path = self._validate_path(path)

        if not file_path.exists():
            raise FileNotFoundError(f"Notebook not found: {path}")

        if file_path.suffix != ".ipynb":
            raise ValueError(f"Invalid notebook file: {path}")

        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Convert to our model format
        metadata_data = data.get("metadata", {})

        # Handle custom Catalyst metadata
        catalyst_meta = metadata_data.get("catalyst", {})

        metadata = NotebookMetadata(
            name=file_path.stem,
            created_at=datetime.fromisoformat(catalyst_meta.get("created_at", datetime.utcnow().isoformat())),
            updated_at=datetime.fromisoformat(catalyst_meta.get("updated_at", datetime.utcnow().isoformat())),
            source_module=catalyst_meta.get("source_module"),
            source_table=catalyst_meta.get("source_table"),
            tags=catalyst_meta.get("tags", []),
            kernel_name=metadata_data.get("kernelspec", {}).get("name", "python3"),
            language_info=metadata_data.get("language_info", {})
        )

        return Notebook(
            nbformat=data.get("nbformat", 4),
            nbformat_minor=data.get("nbformat_minor", 5),
            metadata=metadata,
            cells=data.get("cells", [])
        )

    def save_notebook(self, path: str, notebook: Notebook) -> None:
        """
        Save a notebook to disk.

        Args:
            path: Relative path for the notebook
            notebook: Notebook model to save
        """
        file_path = self._validate_path(path)

        # Ensure parent directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)

        # Ensure .ipynb extension
        if file_path.suffix != ".ipynb":
            file_path = file_path.with_suffix(".ipynb")

        # Update the updated_at timestamp
        notebook.metadata.updated_at = datetime.utcnow()

        # Convert to Jupyter-compatible format
        data = {
            "nbformat": notebook.nbformat,
            "nbformat_minor": notebook.nbformat_minor,
            "metadata": {
                "kernelspec": {
                    "name": notebook.metadata.kernel_name,
                    "display_name": "Python 3",
                    "language": "python"
                },
                "language_info": notebook.metadata.language_info,
                "catalyst": {
                    "created_at": notebook.metadata.created_at.isoformat(),
                    "updated_at": notebook.metadata.updated_at.isoformat(),
                    "source_module": notebook.metadata.source_module,
                    "source_table": notebook.metadata.source_table,
                    "tags": notebook.metadata.tags
                }
            },
            "cells": notebook.cells
        }

        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        logger.info(f"Saved notebook: {path}")

    def create_notebook(self, request: CreateNotebookRequest) -> tuple[str, Notebook]:
        """
        Create a new empty notebook.

        Args:
            request: Notebook creation parameters

        Returns:
            Tuple of (path, notebook)
        """
        # Build the file path
        folder = request.folder.strip("/") if request.folder else ""
        name = request.name.replace(".ipynb", "")

        if folder:
            path = f"{folder}/{name}.ipynb"
        else:
            path = f"{name}.ipynb"

        file_path = self._validate_path(path)

        # Check if file already exists
        if file_path.exists():
            raise FileExistsError(f"Notebook already exists: {path}")

        # Create the notebook
        metadata = NotebookMetadata(
            name=name,
            source_module=request.source_module,
            source_table=request.source_table
        )

        # Create starter cell with sample code
        starter_code = '''# Welcome to Catalyst Notebook
# This notebook has access to the Catalyst data platform.

# Available helper functions:
# - load_table("database.schema.table") -> Returns a Polars DataFrame
# - query_sql("SELECT * FROM ...") -> Execute SQL and return DataFrame
# - save_table(df, "database.schema.table") -> Save DataFrame to catalog

# Example: List available tables
import duckdb

# Connect to the catalog and list tables
con = duckdb.connect()

# Query data from a table (replace with your table name)
# df = query_sql("SELECT * FROM database.schema.table LIMIT 10")
# df

# Or load directly as a Polars DataFrame
# import polars as pl
# df = load_table("database.schema.table")
# df.head()
'''

        starter_cell = {
            "id": self._generate_cell_id(),
            "cell_type": "code",
            "source": starter_code,
            "execution_count": None,
            "outputs": []
        }

        notebook = Notebook(metadata=metadata, cells=[starter_cell])

        # Save it
        self.save_notebook(path, notebook)

        return path, notebook

    def delete_notebook(self, path: str) -> None:
        """
        Delete a notebook file.

        Args:
            path: Relative path to the notebook
        """
        file_path = self._validate_path(path)

        if not file_path.exists():
            raise FileNotFoundError(f"Notebook not found: {path}")

        if file_path.is_dir():
            raise ValueError(f"Cannot delete directory with this method: {path}")

        file_path.unlink()
        logger.info(f"Deleted notebook: {path}")

    def rename_notebook(self, path: str, new_name: str) -> str:
        """
        Rename a notebook.

        Args:
            path: Current relative path
            new_name: New name (without path or extension)

        Returns:
            New relative path
        """
        file_path = self._validate_path(path)

        if not file_path.exists():
            raise FileNotFoundError(f"Notebook not found: {path}")

        # Build new path in same directory
        new_name = new_name.replace(".ipynb", "")
        new_path = file_path.parent / f"{new_name}.ipynb"

        if new_path.exists():
            raise FileExistsError(f"Notebook already exists: {new_name}")

        # Rename the file
        file_path.rename(new_path)

        # Update the notebook metadata
        notebook = self.get_notebook(self._get_relative_path(new_path))
        notebook.metadata.name = new_name
        self.save_notebook(self._get_relative_path(new_path), notebook)

        return self._get_relative_path(new_path)

    def create_folder(self, request: CreateFolderRequest) -> str:
        """
        Create a new folder.

        Args:
            request: Folder creation parameters

        Returns:
            Relative path to the created folder
        """
        parent = request.parent.strip("/") if request.parent else ""
        name = request.name.strip("/")

        if parent:
            path = f"{parent}/{name}"
        else:
            path = name

        folder_path = self._validate_path(path)

        if folder_path.exists():
            raise FileExistsError(f"Folder already exists: {path}")

        folder_path.mkdir(parents=True)
        logger.info(f"Created folder: {path}")

        return path

    def delete_folder(self, path: str) -> None:
        """
        Delete a folder (must be empty or use recursive=True).

        Args:
            path: Relative path to the folder
        """
        folder_path = self._validate_path(path)

        if not folder_path.exists():
            raise FileNotFoundError(f"Folder not found: {path}")

        if not folder_path.is_dir():
            raise ValueError(f"Not a folder: {path}")

        # Check if empty
        if any(folder_path.iterdir()):
            raise ValueError(f"Folder is not empty: {path}")

        folder_path.rmdir()
        logger.info(f"Deleted folder: {path}")

    def search_notebooks(self, query: str) -> list[NotebookFileInfo]:
        """
        Search notebooks by name.

        Args:
            query: Search query (case-insensitive substring match)

        Returns:
            List of matching notebooks
        """
        results = []
        query_lower = query.lower()

        for notebook_path in self.root.rglob("*.ipynb"):
            if notebook_path.name.startswith("."):
                continue

            if query_lower in notebook_path.stem.lower():
                try:
                    stat = notebook_path.stat()
                    data = self._read_notebook_metadata(notebook_path)
                    results.append(NotebookFileInfo(
                        path=self._get_relative_path(notebook_path),
                        name=notebook_path.stem,
                        size=stat.st_size,
                        modified_at=datetime.fromtimestamp(stat.st_mtime),
                        cell_count=len(data.get("cells", [])),
                        source_module=data.get("metadata", {}).get("catalyst", {}).get("source_module")
                    ))
                except Exception as e:
                    logger.warning(f"Failed to read notebook {notebook_path}: {e}")

        # Sort by modified time, newest first
        results.sort(key=lambda x: x.modified_at, reverse=True)

        return results

    def export_to_python(self, path: str) -> str:
        """
        Export a notebook to a Python script.

        Args:
            path: Relative path to the notebook

        Returns:
            Python script content
        """
        notebook = self.get_notebook(path)

        lines = [
            "#!/usr/bin/env python3",
            f"# Exported from: {path}",
            f"# Generated: {datetime.utcnow().isoformat()}",
            "",
        ]

        for cell in notebook.cells:
            if cell.get("cell_type") == "code":
                source = cell.get("source", "")
                if isinstance(source, list):
                    source = "".join(source)
                lines.append(source)
                lines.append("")
            elif cell.get("cell_type") == "markdown":
                source = cell.get("source", "")
                if isinstance(source, list):
                    source = "".join(source)
                # Convert markdown to comments
                for line in source.split("\n"):
                    lines.append(f"# {line}")
                lines.append("")

        return "\n".join(lines)


# Singleton instance
_file_manager: Optional[NotebookFileManager] = None


def get_file_manager() -> NotebookFileManager:
    """Get or create the file manager singleton."""
    global _file_manager
    if _file_manager is None:
        _file_manager = NotebookFileManager()
    return _file_manager
