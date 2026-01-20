"""
Jupyter kernel manager using jupyter_client.

Manages IPython kernel lifecycle with ZMQ communication channels:
- Shell: Execute requests (code execution)
- IOPub: Outputs (stdout, stderr, results, display_data)
- Stdin: Input requests (not used in Phase 1)
- Control: Interrupt, shutdown
"""

import asyncio
import logging
import os
import queue
from datetime import datetime
from typing import Any, Callable, Optional

from jupyter_client import KernelManager
from jupyter_client.session import Session

logger = logging.getLogger(__name__)


class CatalystKernelManager:
    """
    Manages Jupyter kernel lifecycle using jupyter_client.

    Provides async interface for code execution, interrupt, restart,
    and code completion.
    """

    def __init__(self, kernel_name: str = "python3"):
        self.kernel_name = kernel_name
        self.km: Optional[KernelManager] = None
        self.kc = None  # KernelClient
        self.state = "disconnected"
        self.execution_count = 0
        self.last_activity: Optional[datetime] = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        """Start the Jupyter kernel."""
        async with self._lock:
            if self.state != "disconnected":
                logger.warning("Kernel already started")
                return

            self.state = "starting"
            logger.info(f"Starting {self.kernel_name} kernel...")

            try:
                # Create kernel manager
                self.km = KernelManager(kernel_name=self.kernel_name)

                # Configure kernel environment
                env = os.environ.copy()
                env.update({
                    "CATALYST_S3_ENDPOINT": os.getenv("S3_ENDPOINT", ""),
                    "CATALYST_S3_ACCESS_KEY": os.getenv("S3_ACCESS_KEY", ""),
                    "CATALYST_S3_SECRET_KEY": os.getenv("S3_SECRET_KEY", ""),
                    "CATALYST_S3_BUCKET": os.getenv("S3_BUCKET", ""),
                    "CATALOG_DB_PATH": os.getenv("CATALOG_DB_PATH", "/data/catalog.db"),
                    "POLARS_RTCOMPAT": "1",
                })

                # Start kernel process
                self.km.start_kernel(
                    extra_arguments=["--matplotlib=inline"],
                    env=env
                )

                # Connect client to kernel
                self.kc = self.km.client()
                self.kc.start_channels()

                # Wait for kernel to be ready
                self.kc.wait_for_ready(timeout=60)

                # Initialize Catalyst environment
                await self._setup_catalyst_environment()

                self.state = "idle"
                self.last_activity = datetime.utcnow()
                logger.info("Kernel started successfully")

            except Exception as e:
                self.state = "error"
                logger.error(f"Failed to start kernel: {e}")
                raise

    async def _setup_catalyst_environment(self) -> None:
        """Pre-load Catalyst utilities into kernel namespace."""
        setup_code = '''
# =============================================================================
# Catalyst Notebook Environment
# =============================================================================
import warnings
warnings.filterwarnings('ignore')

import polars as pl
import pyarrow as pa
import numpy as np
import pandas as pd

# Try to import optional packages (visualization)
try:
    import matplotlib
    matplotlib.use('agg')
    import matplotlib.pyplot as plt
    plt.style.use('dark_background')
except ImportError:
    plt = None

try:
    import seaborn as sns
    sns.set_theme(style="darkgrid")
except ImportError:
    sns = None

try:
    import duckdb
except ImportError:
    duckdb = None

# =============================================================================
# Catalyst Data Access Helpers
# =============================================================================

def load_table(table_id: str) -> pl.DataFrame:
    """
    Load an Iceberg table as a Polars DataFrame.

    Args:
        table_id: Table identifier (e.g., 'baseball.bronze.batting')

    Returns:
        Polars DataFrame with table data

    Example:
        df = load_table("baseball.bronze.batting")
        df.head()
    """
    import requests
    import os

    api_url = os.getenv("CATALYST_API_URL", "http://localhost:8000")

    # Use the query endpoint to get data
    response = requests.post(
        f"{api_url}/query/sql",
        json={"sql": f"SELECT * FROM {table_id}"},
        timeout=120
    )
    response.raise_for_status()
    data = response.json()

    return pl.DataFrame(data.get("data", {}))


def query_sql(sql: str) -> pl.DataFrame:
    """
    Execute SQL query via DuckDB and return as Polars DataFrame.

    Args:
        sql: SQL query string

    Returns:
        Polars DataFrame with query results

    Example:
        df = query_sql("SELECT * FROM baseball.bronze.batting WHERE year_id > 2000")
    """
    import requests
    import os

    api_url = os.getenv("CATALYST_API_URL", "http://localhost:8000")

    response = requests.post(
        f"{api_url}/query/sql",
        json={"sql": sql},
        timeout=120
    )
    response.raise_for_status()
    data = response.json()

    return pl.DataFrame(data.get("data", {}))


def save_table(df: pl.DataFrame, table_id: str, mode: str = "overwrite") -> dict:
    """
    Save a Polars DataFrame to an Iceberg table.

    Args:
        df: Polars DataFrame to save
        table_id: Target table identifier (e.g., 'mydb.silver.processed')
        mode: 'overwrite' or 'append'

    Returns:
        dict with operation result

    Example:
        result = save_table(df, "analytics.gold.summary", mode="overwrite")
    """
    import requests
    import os

    api_url = os.getenv("CATALYST_API_URL", "http://localhost:8000")

    response = requests.post(
        f"{api_url}/notebook/save-table",
        json={
            "table_id": table_id,
            "data": df.to_dict(as_series=False),
            "mode": mode
        },
        timeout=120
    )
    response.raise_for_status()
    return response.json()


def list_tables() -> pl.DataFrame:
    """
    List all available tables in the catalog.

    Returns:
        Polars DataFrame with table information

    Example:
        tables = list_tables()
        tables.filter(pl.col("namespace").str.contains("baseball"))
    """
    import requests
    import os

    api_url = os.getenv("CATALYST_API_URL", "http://localhost:8000")

    response = requests.get(f"{api_url}/tables", timeout=30)
    response.raise_for_status()
    data = response.json()

    if isinstance(data, list):
        return pl.DataFrame({"table": data})
    return pl.DataFrame(data)


# Set API URL from environment
import os
os.environ.setdefault("CATALYST_API_URL", "http://localhost:8000")

print("\\n" + "="*60)
print("Catalyst Notebook Environment Ready")
print("="*60)
print("\\nAvailable functions:")
print("  load_table(table_id)  - Load Iceberg table as DataFrame")
print("  query_sql(sql)        - Execute SQL and return DataFrame")
print("  save_table(df, id)    - Save DataFrame to Iceberg table")
print("  list_tables()         - List all available tables")
print("\\nLibraries loaded:")
print("  polars (pl), pandas (pd), numpy (np)" + (", matplotlib (plt)" if plt else ""))
print("="*60 + "\\n")
'''
        # Execute setup silently
        await self._execute_silent(setup_code)

    async def _execute_silent(self, code: str) -> None:
        """Execute code without capturing output."""
        if not self.kc:
            return

        msg_id = self.kc.execute(code, silent=True, store_history=False)

        # Wait for execution to complete
        while True:
            try:
                msg = self.kc.get_iopub_msg(timeout=30)
                if msg["header"]["msg_type"] == "status":
                    if msg["content"]["execution_state"] == "idle":
                        break
            except queue.Empty:
                break

    async def execute(
        self,
        code: str,
        silent: bool = False,
        output_callback: Optional[Callable[[dict], None]] = None
    ) -> dict[str, Any]:
        """
        Execute code in the kernel.

        Args:
            code: Python code to execute
            silent: If True, don't increment execution count or store history
            output_callback: Optional callback for streaming outputs

        Returns:
            dict with status, execution_count, and outputs
        """
        if self.state == "disconnected":
            raise RuntimeError("Kernel not started")

        async with self._lock:
            self.state = "busy"
            self.last_activity = datetime.utcnow()

            try:
                msg_id = self.kc.execute(code, silent=silent, store_history=not silent)
                outputs: list[dict] = []

                # Collect outputs from IOPub channel
                while True:
                    try:
                        msg = self.kc.get_iopub_msg(timeout=60)
                    except queue.Empty:
                        logger.warning("Timeout waiting for kernel response")
                        break

                    msg_type = msg["header"]["msg_type"]
                    content = msg["content"]
                    parent_msg_id = msg.get("parent_header", {}).get("msg_id")

                    # Skip messages not for our request
                    if parent_msg_id != msg_id:
                        continue

                    if msg_type == "status":
                        if content["execution_state"] == "idle":
                            break

                    elif msg_type == "stream":
                        output = {
                            "output_type": "stream",
                            "name": content["name"],
                            "text": content["text"]
                        }
                        outputs.append(output)
                        if output_callback:
                            await self._call_callback(output_callback, output)

                    elif msg_type == "execute_result":
                        if not silent:
                            self.execution_count = content["execution_count"]
                        output = {
                            "output_type": "execute_result",
                            "execution_count": content["execution_count"],
                            "data": content["data"],
                            "metadata": content.get("metadata", {})
                        }
                        outputs.append(output)
                        if output_callback:
                            await self._call_callback(output_callback, output)

                    elif msg_type == "display_data":
                        output = {
                            "output_type": "display_data",
                            "data": content["data"],
                            "metadata": content.get("metadata", {})
                        }
                        outputs.append(output)
                        if output_callback:
                            await self._call_callback(output_callback, output)

                    elif msg_type == "error":
                        output = {
                            "output_type": "error",
                            "ename": content["ename"],
                            "evalue": content["evalue"],
                            "traceback": content["traceback"]
                        }
                        outputs.append(output)
                        if output_callback:
                            await self._call_callback(output_callback, output)

                # Get execute reply for status
                status = "ok"
                try:
                    # Wait for the execute_reply that matches our msg_id
                    while True:
                        reply = self.kc.get_shell_msg(timeout=30)
                        parent_msg_id = reply.get("parent_header", {}).get("msg_id")
                        if parent_msg_id == msg_id:
                            status = reply["content"]["status"]
                            if not silent and "execution_count" in reply["content"]:
                                self.execution_count = reply["content"]["execution_count"]
                            break
                except queue.Empty:
                    # Timeout - check if we got any error outputs
                    if any(o.get("output_type") == "error" for o in outputs):
                        status = "error"
                    else:
                        status = "ok"

                return {
                    "status": status,
                    "execution_count": self.execution_count,
                    "outputs": outputs
                }

            finally:
                self.state = "idle"
                self.last_activity = datetime.utcnow()

    async def _call_callback(self, callback: Callable, data: dict) -> None:
        """Call callback, handling both sync and async callbacks."""
        if asyncio.iscoroutinefunction(callback):
            await callback(data)
        else:
            callback(data)

    async def interrupt(self) -> None:
        """Interrupt the currently running code."""
        if self.km and self.km.is_alive():
            logger.info("Interrupting kernel...")
            self.km.interrupt_kernel()
            self.state = "idle"

    async def restart(self) -> None:
        """Restart the kernel and reinitialize environment."""
        async with self._lock:
            if self.km:
                logger.info("Restarting kernel...")
                self.km.restart_kernel(now=True)
                self.kc.wait_for_ready(timeout=60)
                await self._setup_catalyst_environment()
                self.execution_count = 0
                self.state = "idle"
                self.last_activity = datetime.utcnow()
                logger.info("Kernel restarted successfully")

    async def shutdown(self) -> None:
        """Shutdown the kernel."""
        async with self._lock:
            if self.kc:
                self.kc.stop_channels()
            if self.km:
                self.km.shutdown_kernel(now=True)
            self.state = "disconnected"
            logger.info("Kernel shut down")

    async def complete(self, code: str, cursor_pos: int) -> dict[str, Any]:
        """Get code completions at cursor position."""
        if not self.kc:
            return {"matches": [], "cursor_start": cursor_pos, "cursor_end": cursor_pos}

        try:
            msg_id = self.kc.complete(code, cursor_pos)
            reply = self.kc.get_shell_msg(timeout=5)

            if reply["content"]["status"] == "ok":
                return {
                    "matches": reply["content"]["matches"],
                    "cursor_start": reply["content"]["cursor_start"],
                    "cursor_end": reply["content"]["cursor_end"]
                }
        except (queue.Empty, KeyError) as e:
            logger.warning(f"Completion failed: {e}")

        return {"matches": [], "cursor_start": cursor_pos, "cursor_end": cursor_pos}

    async def inspect(self, code: str, cursor_pos: int) -> Optional[dict[str, Any]]:
        """Get inspection/documentation at cursor position."""
        if not self.kc:
            return None

        try:
            msg_id = self.kc.inspect(code, cursor_pos)
            reply = self.kc.get_shell_msg(timeout=5)

            if reply["content"]["status"] == "ok" and reply["content"]["found"]:
                return reply["content"]["data"]
        except (queue.Empty, KeyError) as e:
            logger.warning(f"Inspection failed: {e}")

        return None

    def get_status(self) -> dict[str, Any]:
        """Get current kernel status."""
        return {
            "state": self.state,
            "execution_count": self.execution_count,
            "kernel_alive": self.km.is_alive() if self.km else False,
            "last_activity": self.last_activity.isoformat() if self.last_activity else None
        }

    def is_alive(self) -> bool:
        """Check if kernel is alive."""
        return self.km.is_alive() if self.km else False


# =============================================================================
# Singleton Kernel Instance
# =============================================================================

_kernel: Optional[CatalystKernelManager] = None
_kernel_lock = asyncio.Lock()


async def get_kernel() -> CatalystKernelManager:
    """Get or create the kernel singleton."""
    global _kernel

    async with _kernel_lock:
        if _kernel is None:
            _kernel = CatalystKernelManager()
            await _kernel.start()
        elif not _kernel.is_alive():
            # Kernel died, restart it
            logger.warning("Kernel died, restarting...")
            await _kernel.start()

    return _kernel


async def shutdown_kernel() -> None:
    """Shutdown the global kernel instance."""
    global _kernel

    async with _kernel_lock:
        if _kernel:
            await _kernel.shutdown()
            _kernel = None
