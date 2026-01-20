"""Pydantic models for the Notebook module."""

from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field
import uuid


# =============================================================================
# Cell Output Models
# =============================================================================

class OutputData(BaseModel):
    """MIME-type keyed output data."""
    text_plain: Optional[str] = Field(None, serialization_alias="text/plain")
    text_html: Optional[str] = Field(None, serialization_alias="text/html")
    application_json: Optional[Any] = Field(None, serialization_alias="application/json")
    image_png: Optional[str] = Field(None, serialization_alias="image/png")
    image_svg: Optional[str] = Field(None, serialization_alias="image/svg+xml")

    class Config:
        populate_by_name = True


class StreamOutput(BaseModel):
    """Stream output (stdout/stderr)."""
    output_type: Literal["stream"] = "stream"
    name: Literal["stdout", "stderr"]
    text: str


class ExecuteResultOutput(BaseModel):
    """Execution result output."""
    output_type: Literal["execute_result"] = "execute_result"
    execution_count: int
    data: dict[str, Any]
    metadata: dict[str, Any] = Field(default_factory=dict)


class DisplayDataOutput(BaseModel):
    """Display data output (images, HTML, etc.)."""
    output_type: Literal["display_data"] = "display_data"
    data: dict[str, Any]
    metadata: dict[str, Any] = Field(default_factory=dict)


class ErrorOutput(BaseModel):
    """Error output with traceback."""
    output_type: Literal["error"] = "error"
    ename: str
    evalue: str
    traceback: list[str]


CellOutput = StreamOutput | ExecuteResultOutput | DisplayDataOutput | ErrorOutput


# =============================================================================
# Cell Models
# =============================================================================

class CodeCell(BaseModel):
    """A code cell in the notebook."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    cell_type: Literal["code"] = "code"
    source: str = ""
    execution_count: Optional[int] = None
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MarkdownCell(BaseModel):
    """A markdown cell in the notebook."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    cell_type: Literal["markdown"] = "markdown"
    source: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


Cell = CodeCell | MarkdownCell


# =============================================================================
# Notebook Models
# =============================================================================

class NotebookMetadata(BaseModel):
    """Notebook metadata."""
    name: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    source_module: Optional[Literal["wrangling", "query", "bi"]] = None
    source_table: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    kernel_name: str = "python3"
    language_info: dict[str, Any] = Field(default_factory=lambda: {
        "name": "python",
        "version": "3.11",
        "mimetype": "text/x-python",
        "file_extension": ".py"
    })


class Notebook(BaseModel):
    """A Jupyter-compatible notebook."""
    nbformat: int = 4
    nbformat_minor: int = 5
    metadata: NotebookMetadata
    cells: list[dict[str, Any]] = Field(default_factory=list)


# =============================================================================
# File Browser Models
# =============================================================================

class NotebookFileInfo(BaseModel):
    """Information about a notebook file."""
    path: str
    name: str
    size: int
    modified_at: datetime
    cell_count: int = 0
    source_module: Optional[str] = None


class FolderInfo(BaseModel):
    """Information about a folder."""
    path: str
    name: str
    is_folder: Literal[True] = True


class FileListResponse(BaseModel):
    """Response for file listing."""
    path: str
    items: list[NotebookFileInfo | FolderInfo]


# =============================================================================
# Kernel Models
# =============================================================================

class KernelStatus(BaseModel):
    """Kernel status information."""
    state: Literal["idle", "busy", "starting", "error", "disconnected"]
    execution_count: int
    kernel_alive: bool
    last_activity: Optional[datetime] = None


class ExecuteRequest(BaseModel):
    """Request to execute code."""
    cell_id: str
    code: str


class ExecuteResponse(BaseModel):
    """Response from code execution."""
    cell_id: str
    status: Literal["ok", "error", "aborted"]
    execution_count: int
    outputs: list[dict[str, Any]]


class CompleteRequest(BaseModel):
    """Request for code completion."""
    code: str
    cursor_pos: int


class CompleteResponse(BaseModel):
    """Response with code completions."""
    matches: list[str]
    cursor_start: int
    cursor_end: int


# =============================================================================
# Integration Models
# =============================================================================

class NewNotebookConfig(BaseModel):
    """Configuration for creating a new notebook."""
    name: str
    folder: str = ""


class SendToNotebookRequest(BaseModel):
    """Request to send code to a notebook."""
    code: str
    source_module: Literal["wrangling", "query", "bi"]
    source_table: Optional[str] = None
    notebook_path: Optional[str] = None  # If adding to existing
    new_notebook: Optional[NewNotebookConfig] = None
    include_context: bool = True
    open_after: bool = True


class SendToNotebookResponse(BaseModel):
    """Response after sending code to notebook."""
    notebook_path: str
    cell_id: str
    message: str


# =============================================================================
# API Request/Response Models
# =============================================================================

class CreateNotebookRequest(BaseModel):
    """Request to create a new notebook."""
    name: str
    folder: str = ""
    source_module: Optional[Literal["wrangling", "query", "bi"]] = None
    source_table: Optional[str] = None


class RenameNotebookRequest(BaseModel):
    """Request to rename a notebook."""
    new_name: str


class CreateFolderRequest(BaseModel):
    """Request to create a folder."""
    name: str
    parent: str = ""


class SaveTableRequest(BaseModel):
    """Request to save DataFrame to Iceberg table."""
    table_id: str
    data: dict[str, list[Any]]
    mode: Literal["overwrite", "append"] = "overwrite"


class ExportScriptResponse(BaseModel):
    """Response with exported Python script."""
    script: str
    filename: str
