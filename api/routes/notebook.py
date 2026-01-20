"""Notebook API endpoints."""

import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse

from api.notebook.file_manager import get_file_manager, NotebookFileManager
from api.notebook.kernel_manager import get_kernel, shutdown_kernel
from core.catalog import Catalog
from models.notebook import (
    CompleteRequest,
    CompleteResponse,
    CreateFolderRequest,
    CreateNotebookRequest,
    ExecuteRequest,
    ExecuteResponse,
    ExportScriptResponse,
    FileListResponse,
    KernelStatus,
    Notebook,
    NotebookFileInfo,
    NotebookMetadata,
    RenameNotebookRequest,
    SaveTableRequest,
    SendToNotebookRequest,
    SendToNotebookResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/notebook", tags=["Notebook"])

_catalog: Optional[Catalog] = None


def set_catalog(catalog: Catalog) -> None:
    """Set the catalog instance."""
    global _catalog
    _catalog = catalog


def get_catalog() -> Catalog:
    """Get the catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog


# =============================================================================
# File Management Endpoints
# =============================================================================


@router.get("/files", response_model=FileListResponse)
def list_files(folder: str = Query("", description="Folder path")) -> FileListResponse:
    """List notebooks and folders in a directory."""
    try:
        fm = get_file_manager()
        return fm.list_files(folder)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to list files: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/files/{path:path}", response_model=Notebook)
def get_notebook(path: str) -> Notebook:
    """Get a notebook by path."""
    try:
        fm = get_file_manager()
        return fm.get_notebook(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Notebook not found: {path}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to get notebook: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/files", response_model=dict)
def create_notebook(request: CreateNotebookRequest) -> dict:
    """Create a new notebook."""
    try:
        fm = get_file_manager()
        path, notebook = fm.create_notebook(request)
        return {"path": path, "message": "Notebook created successfully"}
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to create notebook: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/files/{path:path}")
def save_notebook(path: str, notebook: Notebook) -> dict:
    """Save a notebook."""
    try:
        fm = get_file_manager()
        fm.save_notebook(path, notebook)
        return {"message": "Notebook saved successfully"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to save notebook: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/files/{path:path}")
def delete_notebook(path: str) -> dict:
    """Delete a notebook."""
    try:
        fm = get_file_manager()
        fm.delete_notebook(path)
        return {"message": "Notebook deleted successfully"}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Notebook not found: {path}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to delete notebook: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/files/{path:path}/rename")
def rename_notebook(path: str, request: RenameNotebookRequest) -> dict:
    """Rename a notebook."""
    try:
        fm = get_file_manager()
        new_path = fm.rename_notebook(path, request.new_name)
        return {"path": new_path, "message": "Notebook renamed successfully"}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Notebook not found: {path}")
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to rename notebook: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/folders")
def create_folder(request: CreateFolderRequest) -> dict:
    """Create a new folder."""
    try:
        fm = get_file_manager()
        path = fm.create_folder(request)
        return {"path": path, "message": "Folder created successfully"}
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to create folder: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/folders/{path:path}")
def delete_folder(path: str) -> dict:
    """Delete a folder (must be empty)."""
    try:
        fm = get_file_manager()
        fm.delete_folder(path)
        return {"message": "Folder deleted successfully"}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Folder not found: {path}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to delete folder: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/search", response_model=list[NotebookFileInfo])
def search_notebooks(q: str = Query(..., min_length=1, description="Search query")) -> list[NotebookFileInfo]:
    """Search notebooks by name."""
    try:
        fm = get_file_manager()
        return fm.search_notebooks(q)
    except Exception as e:
        logger.error(f"Failed to search notebooks: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/export/{path:path}", response_class=PlainTextResponse)
def export_notebook(path: str) -> str:
    """Export a notebook as a Python script."""
    try:
        fm = get_file_manager()
        return fm.export_to_python(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Notebook not found: {path}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to export notebook: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# =============================================================================
# Kernel Endpoints
# =============================================================================


@router.get("/kernel/status", response_model=KernelStatus)
async def get_kernel_status() -> KernelStatus:
    """Get current kernel status."""
    try:
        kernel = await get_kernel()
        status = kernel.get_status()
        return KernelStatus(
            state=status["state"],
            execution_count=status["execution_count"],
            kernel_alive=status["kernel_alive"],
            last_activity=datetime.fromisoformat(status["last_activity"]) if status["last_activity"] else None
        )
    except Exception as e:
        logger.error(f"Failed to get kernel status: {e}")
        return KernelStatus(
            state="error",
            execution_count=0,
            kernel_alive=False
        )


@router.post("/kernel/execute", response_model=ExecuteResponse)
async def execute_code(request: ExecuteRequest) -> ExecuteResponse:
    """Execute code in the kernel (non-streaming)."""
    try:
        kernel = await get_kernel()
        result = await kernel.execute(request.code)
        return ExecuteResponse(
            cell_id=request.cell_id,
            status=result["status"],
            execution_count=result["execution_count"],
            outputs=result["outputs"]
        )
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to execute code: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/kernel/interrupt")
async def interrupt_kernel() -> dict:
    """Interrupt current execution."""
    try:
        kernel = await get_kernel()
        await kernel.interrupt()
        return {"status": "ok", "message": "Kernel interrupted"}
    except Exception as e:
        logger.error(f"Failed to interrupt kernel: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/kernel/restart")
async def restart_kernel() -> dict:
    """Restart the kernel."""
    try:
        kernel = await get_kernel()
        await kernel.restart()
        status = kernel.get_status()
        return {"status": "ok", "message": "Kernel restarted", **status}
    except Exception as e:
        logger.error(f"Failed to restart kernel: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/kernel/complete", response_model=CompleteResponse)
async def complete_code(request: CompleteRequest) -> CompleteResponse:
    """Get code completions."""
    try:
        kernel = await get_kernel()
        result = await kernel.complete(request.code, request.cursor_pos)
        return CompleteResponse(
            matches=result["matches"],
            cursor_start=result["cursor_start"],
            cursor_end=result["cursor_end"]
        )
    except Exception as e:
        logger.error(f"Failed to get completions: {e}")
        return CompleteResponse(
            matches=[],
            cursor_start=request.cursor_pos,
            cursor_end=request.cursor_pos
        )


@router.websocket("/kernel/ws")
async def kernel_websocket(websocket: WebSocket):
    """
    WebSocket for real-time code execution with streaming outputs.

    Message Types (Client → Server):
    - execute: {type: "execute", cell_id: string, code: string}
    - interrupt: {type: "interrupt"}
    - restart: {type: "restart"}
    - complete: {type: "complete", code: string, cursor_pos: number}
    - status: {type: "status"}

    Message Types (Server → Client):
    - execute_input: {type: "execute_input", cell_id, execution_count}
    - stream: {type: "stream", cell_id, name, text}
    - execute_result: {type: "execute_result", cell_id, execution_count, data}
    - display_data: {type: "display_data", cell_id, data}
    - error: {type: "error", cell_id, ename, evalue, traceback}
    - execute_reply: {type: "execute_reply", cell_id, status, execution_count}
    - status: {type: "status", state, execution_count, kernel_alive}
    - complete_reply: {type: "complete_reply", matches, cursor_start, cursor_end}
    """
    await websocket.accept()
    logger.info("WebSocket connection accepted")

    try:
        kernel = await get_kernel()

        # Send initial status
        await websocket.send_json({
            "type": "status",
            **kernel.get_status()
        })

        while True:
            try:
                message = await websocket.receive_json()
            except Exception as e:
                logger.error(f"Failed to receive message: {e}")
                break

            msg_type = message.get("type")

            if msg_type == "execute":
                cell_id = message.get("cell_id", str(uuid.uuid4())[:8])
                code = message.get("code", "")

                # Send execution started
                await websocket.send_json({
                    "type": "execute_input",
                    "cell_id": cell_id,
                    "execution_count": kernel.execution_count + 1
                })

                # Stream outputs as they arrive
                async def output_callback(output: dict):
                    await websocket.send_json({
                        **output,
                        "cell_id": cell_id
                    })

                try:
                    result = await kernel.execute(code, output_callback=output_callback)

                    # Send final reply
                    await websocket.send_json({
                        "type": "execute_reply",
                        "cell_id": cell_id,
                        "status": result["status"],
                        "execution_count": result["execution_count"]
                    })
                except Exception as e:
                    await websocket.send_json({
                        "type": "error",
                        "cell_id": cell_id,
                        "ename": type(e).__name__,
                        "evalue": str(e),
                        "traceback": []
                    })

            elif msg_type == "interrupt":
                await kernel.interrupt()
                await websocket.send_json({"type": "interrupt_reply", "status": "ok"})

            elif msg_type == "restart":
                await kernel.restart()
                await websocket.send_json({
                    "type": "restart_reply",
                    "status": "ok",
                    **kernel.get_status()
                })

            elif msg_type == "complete":
                result = await kernel.complete(
                    message.get("code", ""),
                    message.get("cursor_pos", 0)
                )
                await websocket.send_json({
                    "type": "complete_reply",
                    **result
                })

            elif msg_type == "status":
                await websocket.send_json({
                    "type": "status",
                    **kernel.get_status()
                })

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        try:
            await websocket.send_json({
                "type": "error",
                "ename": type(e).__name__,
                "evalue": str(e),
                "traceback": []
            })
        except Exception:
            pass


# =============================================================================
# Integration Endpoints
# =============================================================================


@router.post("/send", response_model=SendToNotebookResponse)
def send_to_notebook(request: SendToNotebookRequest) -> SendToNotebookResponse:
    """
    Send code from another module to a notebook.

    Creates a new notebook or adds to an existing one.
    """
    fm = get_file_manager()

    try:
        if request.new_notebook:
            # Create new notebook
            create_req = CreateNotebookRequest(
                name=request.new_notebook.name,
                folder=request.new_notebook.folder,
                source_module=request.source_module,
                source_table=request.source_table
            )
            path, notebook = fm.create_notebook(create_req)
        elif request.notebook_path:
            # Use existing notebook
            path = request.notebook_path
            notebook = fm.get_notebook(path)
        else:
            raise ValueError("Must specify either new_notebook or notebook_path")

        # Build the code to add
        code_parts = []

        if request.include_context and request.source_table:
            code_parts.append(f"# Source: {request.source_module} module")
            code_parts.append(f"# Table: {request.source_table}")
            code_parts.append("")

        code_parts.append(request.code)
        full_code = "\n".join(code_parts)

        # Create a new code cell
        cell_id = str(uuid.uuid4())[:8]
        new_cell = {
            "id": cell_id,
            "cell_type": "code",
            "source": full_code,
            "metadata": {
                "source_module": request.source_module,
                "source_table": request.source_table
            },
            "execution_count": None,
            "outputs": []
        }

        # Add the cell to the notebook
        notebook.cells.append(new_cell)

        # Save the notebook
        fm.save_notebook(path, notebook)

        return SendToNotebookResponse(
            notebook_path=path,
            cell_id=cell_id,
            message=f"Code added to notebook: {path}"
        )

    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to send to notebook: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/templates")
def list_templates() -> list[dict]:
    """List available code templates."""
    return [
        {
            "id": "load_table",
            "name": "Load Table",
            "description": "Load an Iceberg table as a DataFrame",
            "code": 'df = load_table("database.schema.table")\ndf.head()'
        },
        {
            "id": "query_sql",
            "name": "SQL Query",
            "description": "Execute a SQL query",
            "code": 'sql = """\nSELECT *\nFROM database.schema.table\nWHERE column > 100\nLIMIT 1000\n"""\n\ndf = query_sql(sql)\ndf.head()'
        },
        {
            "id": "polars_filter",
            "name": "Polars Filter",
            "description": "Filter a DataFrame with Polars",
            "code": '# Filter rows\nfiltered = df.filter(\n    (pl.col("column1") > 100) &\n    (pl.col("column2").is_not_null())\n)\nfiltered.head()'
        },
        {
            "id": "polars_groupby",
            "name": "Polars Group By",
            "description": "Group by and aggregate",
            "code": '# Group by and aggregate\nresult = df.group_by("category").agg([\n    pl.col("value").sum().alias("total"),\n    pl.col("value").mean().alias("average"),\n    pl.len().alias("count")\n])\nresult'
        },
        {
            "id": "matplotlib_chart",
            "name": "Matplotlib Chart",
            "description": "Create a basic chart",
            "code": 'import matplotlib.pyplot as plt\n\n# Create a figure\nfig, ax = plt.subplots(figsize=(10, 6))\n\n# Plot data\nax.bar(df["category"].to_list(), df["value"].to_list())\n\n# Customize\nax.set_xlabel("Category")\nax.set_ylabel("Value")\nax.set_title("Chart Title")\n\nplt.tight_layout()\nplt.show()'
        },
        {
            "id": "save_table",
            "name": "Save Table",
            "description": "Save DataFrame to Iceberg table",
            "code": '# Save to a new table\nresult = save_table(\n    df,\n    "database.schema.new_table",\n    mode="overwrite"  # or "append"\n)\nprint(f"Saved {result}")'
        }
    ]


@router.get("/templates/{template_id}")
def get_template(template_id: str) -> dict:
    """Get a specific template."""
    templates = {t["id"]: t for t in list_templates()}
    if template_id not in templates:
        raise HTTPException(status_code=404, detail=f"Template not found: {template_id}")
    return templates[template_id]


# =============================================================================
# Data Integration Endpoints
# =============================================================================


@router.post("/save-table")
async def save_dataframe_to_table(request: SaveTableRequest) -> dict:
    """
    Save a DataFrame (from notebook) to an Iceberg table.

    This endpoint is called from within notebooks via the save_table() helper.
    """
    import polars as pl
    import pyarrow as pa

    try:
        catalog = get_catalog()

        # Convert data dict to Polars DataFrame
        df = pl.DataFrame(request.data)

        # Convert to PyArrow
        arrow_table = df.to_arrow()

        # Parse table identifier
        parts = request.table_id.split(".")
        if len(parts) != 3:
            raise ValueError(f"Invalid table identifier: {request.table_id}. Expected format: database.schema.table")

        namespace = f"{parts[0]}.{parts[1]}"
        table_name = parts[2]

        # Check if table exists
        try:
            table = catalog.get_table(request.table_id)

            if request.mode == "overwrite":
                table.overwrite(arrow_table)
            else:
                table.append(arrow_table)

            return {
                "status": "ok",
                "message": f"{'Overwrote' if request.mode == 'overwrite' else 'Appended to'} table {request.table_id}",
                "row_count": len(df)
            }

        except Exception:
            # Table doesn't exist, create it
            catalog.create_table_from_arrow(namespace, table_name, arrow_table)

            return {
                "status": "ok",
                "message": f"Created table {request.table_id}",
                "row_count": len(df)
            }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to save table: {e}")
        raise HTTPException(status_code=500, detail=str(e))
