"""Session management for Pandas wrangling with undo/redo support."""

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

from models.wrangling import Operation


@dataclass
class PandasHistoryEntry:
    """A single entry in the session history."""

    df: pd.DataFrame
    operations: list[Operation]
    description: str


@dataclass
class PandasWranglingSession:
    """A wrangling session with state and history using Pandas."""

    session_id: str
    source_table: str
    original_df: pd.DataFrame
    current_df: pd.DataFrame
    history: list[PandasHistoryEntry] = field(default_factory=list)
    applied_operations: list[Operation] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    last_accessed: float = field(default_factory=time.time)

    def update_access_time(self):
        """Update the last accessed time."""
        self.last_accessed = time.time()

    def apply_operation(self, new_df: pd.DataFrame, operation: Operation, description: str):
        """Apply an operation and save to history for undo."""
        self.history.append(
            PandasHistoryEntry(
                df=self.current_df.copy(),
                operations=list(self.applied_operations),
                description=description,
            )
        )
        self.current_df = new_df
        self.applied_operations.append(operation)
        self.update_access_time()

    def undo(self) -> bool:
        """Undo the last operation. Returns True if successful."""
        if not self.history:
            return False

        last_entry = self.history.pop()
        self.current_df = last_entry.df
        self.applied_operations = last_entry.operations
        self.update_access_time()
        return True

    def reset(self):
        """Reset to original state."""
        self.current_df = self.original_df.copy()
        self.applied_operations = []
        self.history = []
        self.update_access_time()

    @property
    def can_undo(self) -> bool:
        return len(self.history) > 0

    @property
    def schema(self) -> list[dict]:
        """Get current schema as list of dicts."""
        return [
            {
                "name": name,
                "dtype": str(dtype),
                "nullable": True,
            }
            for name, dtype in zip(self.current_df.columns, self.current_df.dtypes)
        ]

    @property
    def row_count(self) -> int:
        return len(self.current_df)


class PandasSessionManager:
    """Manages Pandas wrangling sessions with TTL cleanup."""

    def __init__(self, ttl_seconds: int = 1800):  # 30 minutes default
        self._sessions: dict[str, PandasWranglingSession] = {}
        self._lock = threading.Lock()
        self._ttl_seconds = ttl_seconds
        self._cleanup_thread: Optional[threading.Thread] = None
        self._running = False

    def start_cleanup_thread(self):
        """Start the background cleanup thread."""
        if self._running:
            return
        self._running = True
        self._cleanup_thread = threading.Thread(target=self._cleanup_loop, daemon=True)
        self._cleanup_thread.start()

    def stop_cleanup_thread(self):
        """Stop the cleanup thread."""
        self._running = False
        if self._cleanup_thread:
            self._cleanup_thread.join(timeout=1.0)

    def _cleanup_loop(self):
        """Background loop to clean up expired sessions."""
        while self._running:
            self._cleanup_expired()
            time.sleep(60)

    def _cleanup_expired(self):
        """Remove sessions that have exceeded TTL."""
        now = time.time()
        with self._lock:
            expired = [
                sid
                for sid, session in self._sessions.items()
                if now - session.last_accessed > self._ttl_seconds
            ]
            for sid in expired:
                del self._sessions[sid]

    def create_session(self, source_table: str, df: pd.DataFrame) -> PandasWranglingSession:
        """Create a new wrangling session."""
        session_id = str(uuid.uuid4())
        session = PandasWranglingSession(
            session_id=session_id,
            source_table=source_table,
            original_df=df.copy(),
            current_df=df,
        )
        with self._lock:
            self._sessions[session_id] = session
        return session

    def get_session(self, session_id: str) -> Optional[PandasWranglingSession]:
        """Get a session by ID, updating access time."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session:
                session.update_access_time()
            return session

    def delete_session(self, session_id: str) -> bool:
        """Delete a session. Returns True if it existed."""
        with self._lock:
            if session_id in self._sessions:
                del self._sessions[session_id]
                return True
            return False

    def list_sessions(self) -> list[dict]:
        """List all active sessions."""
        with self._lock:
            return [
                {
                    "session_id": s.session_id,
                    "source_table": s.source_table,
                    "row_count": s.row_count,
                    "operations_applied": len(s.applied_operations),
                    "created_at": s.created_at,
                    "last_accessed": s.last_accessed,
                    "engine": "pandas",
                }
                for s in self._sessions.values()
            ]

    @property
    def session_count(self) -> int:
        with self._lock:
            return len(self._sessions)


# Global session manager instance
pandas_session_manager = PandasSessionManager()
pandas_session_manager.start_cleanup_thread()
