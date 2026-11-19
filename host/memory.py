"""Persistent contextual memory for VaaniCore host agent (stdlib-only implementation).

This module provides persistent contextual memory using only the standard library.
For production use with semantic search, swap in chromadb + sentence-transformers.
"""
from __future__ import annotations
import json
import logging
import os
import pathlib
import sqlite3
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Optional, List
from datetime import datetime

logger = logging.getLogger(__name__)


@dataclass
class TaskEvent:
    """Represents a task/event in the memory."""
    id: str
    timestamp: float
    project: str
    action: str
    result: dict[str, Any]
    summary: str
    embedding: list[float] = field(default_factory=list)
    session_id: str = ""
    tags: list[str] = field(default_factory=list)
    
    def to_dict(self) -> dict:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: dict) -> 'TaskEvent':
        return cls(**data)


@dataclass
class TaskState:
    """Represents an in-progress task with checkpoints."""
    task_id: str
    plan: list[dict[str, Any]]
    current_step: int = 0
    completed_steps: list[int] = field(default_factory=list)
    checkpoints: list[dict] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    project: str = ""
    status: str = "in_progress"  # in_progress, completed, failed, paused
    
    def to_dict(self) -> dict:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: dict) -> 'TaskState':
        return cls(**data)


class SQLiteEventStore:
    """SQLite-based event store with basic text search."""
    
    def __init__(self, db_path: pathlib.Path):
        self.db_path = pathlib.Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
    
    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    timestamp REAL NOT NULL,
                    project TEXT NOT NULL,
                    action TEXT NOT NULL,
                    result TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    session_id TEXT DEFAULT '',
                    tags TEXT DEFAULT '[]',
                    created_at REAL DEFAULT (strftime('%s', 'now'))
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_events_project_time 
                ON events(project, timestamp DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_events_session 
                ON events(session_id)
            """)
            conn.commit()
    
    def add_event(self, event) -> str:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT INTO events (id, timestamp, project, action, result, summary, session_id, tags)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event.id, event.timestamp, event.project, event.action,
                json.dumps(event.result), event.summary, event.session_id,
                json.dumps(event.tags)
            ))
            conn.commit()
        return event.id
    
    def get_last_event(self, project: str = None) -> Optional[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            if project:
                row = conn.execute(
                    "SELECT * FROM events WHERE project = ? ORDER BY timestamp DESC LIMIT 1",
                    (project,)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM events ORDER BY timestamp DESC LIMIT 1"
                ).fetchone()
            return dict(row) if row else None
    
    def get_yesterday_event(self, project: str = None) -> Optional[dict]:
        """Get event from previous day."""
        today_ts = time.time()
        yesterday_start = today_ts - 86400
        yesterday_end = today_ts
        
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            query = """
                SELECT * FROM events 
                WHERE timestamp >= ? AND timestamp < ?
            """
            params = [yesterday_start, yesterday_end]
            if project:
                query += " AND project = ?"
                params.append(project)
            query += " ORDER BY timestamp DESC LIMIT 1"
            
            row = conn.execute(query, params).fetchone()
            return dict(row) if row else None
    
    def search_events(self, query: str, project: str = None, limit: int = 5) -> List[dict]:
        """Basic text search (substring match on summary)."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            query_sql = """
                SELECT * FROM events 
                WHERE summary LIKE ?
            """
            params = [f"%{query}%"]
            if project:
                query_sql += " AND project = ?"
                params.append(project)
            query_sql += " ORDER BY timestamp DESC LIMIT ?"
            params.append(limit)
            
            rows = conn.execute(query_sql, params).fetchall()
            return [dict(row) for row in rows]


class SQLiteTaskStore:
    """SQLite-based task state store with checkpoints."""
    
    def __init__(self, db_path: pathlib.Path):
        self.db_path = pathlib.Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
    
    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS task_states (
                    task_id TEXT PRIMARY KEY,
                    plan TEXT NOT NULL,
                    current_step INTEGER DEFAULT 0,
                    completed_steps TEXT DEFAULT '[]',
                    checkpoints TEXT DEFAULT '[]',
                    created_at REAL DEFAULT (strftime('%s', 'now')),
                    updated_at REAL DEFAULT (strftime('%s', 'now')),
                    project TEXT DEFAULT '',
                    status TEXT DEFAULT 'in_progress'
                )
            """)
            conn.commit()
    
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn
    
    def create_task(self, task_id: str, plan: list[dict], project: str = "") -> dict:
        task = {
            "task_id": task_id,
            "plan": plan,
            "current_step": 0,
            "completed_steps": [],
            "checkpoints": [],
            "created_at": time.time(),
            "updated_at": time.time(),
            "project": project,
            "status": "in_progress"
        }
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO task_states 
                (task_id, plan, current_step, completed_steps, checkpoints, 
                 created_at, updated_at, project, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                task_id, json.dumps(plan), 0, '[]', '[]',
                time.time(), time.time(), project, 'in_progress'
            ))
            conn.commit()
        return self.get_task(task_id)
    
    def get_task(self, task_id: str) -> Optional[dict]:
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM task_states WHERE task_id = ?", (task_id,)
            ).fetchone()
            if row:
                row = dict(row)
                row['plan'] = json.loads(row['plan'])
                row['completed_steps'] = json.loads(row['completed_steps'])
                row['checkpoints'] = json.loads(row['checkpoints'])
                return row
            return None
    
    def update_step(self, task_id: str, step: int, checkpoint: dict = None) -> bool:
        with self._get_connection() as conn:
            # Get current state
            row = conn.execute(
                "SELECT completed_steps, checkpoints FROM task_states WHERE task_id = ?",
                (task_id,)
            ).fetchone()
            if not row:
                return False
            
            completed = json.loads(row['completed_steps'])
            checkpoints = json.loads(row['checkpoints'])
            
            if step not in completed:
                completed.append(step)
            if checkpoint:
                checkpoints.append(checkpoint)
            
            conn.execute("""
                UPDATE task_states 
                SET current_step = ?, completed_steps = ?, checkpoints = ?, updated_at = ?
                WHERE task_id = ?
            """, (step, json.dumps(completed), json.dumps(checkpoints), time.time(), task_id))
            conn.commit()
        return True
    
    def complete_task(self, task_id: str) -> bool:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE task_states SET status = 'completed', updated_at = ? WHERE task_id = ?
            """, (time.time(), task_id))
            conn.commit()
            return True
    
    def get_incomplete_tasks(self) -> List[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM task_states WHERE status = 'in_progress'"
            ).fetchall()
            tasks = []
            for row in rows:
                task = dict(row)
                task['plan'] = json.loads(task['plan'])
                task['completed_steps'] = json.loads(task['completed_steps'])
                task['checkpoints'] = json.loads(task['checkpoints'])
                tasks.append(task)
            return tasks


class PersistentMemory:
    """Unified persistent memory interface."""
    
    def __init__(self, persist_dir: pathlib.Path = None):
        if persist_dir is None:
            persist_dir = pathlib.Path.home() / ".vaanicore"
        self.persist_dir = pathlib.Path(persist_dir)
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        
        self.event_store = SQLiteEventStore(self.persist_dir / "events.db")
        self.task_store = SQLiteTaskStore(self.persist_dir / "tasks.db")
        logger.info("Persistent memory initialized at %s", self.persist_dir)
    
    def record_event(self, project: str, action: str, result: dict, 
                     summary: str, session_id: str = "", tags: list = None) -> str:
        """Record a task event."""
        event = TaskEvent(
            id=str(uuid.uuid4()),
            timestamp=time.time(),
            project=project,
            action=action,
            result=result,
            summary=summary,
            session_id=session_id,
            tags=tags or []
        )
        return self.event_store.add_event(event)
    
    def resolve_last(self, project: str = None) -> Optional[dict]:
        """Resolve LAST selector."""
        return self.event_store.get_last_event(project)
    
    def resolve_yesterday(self, project: str = None) -> Optional[dict]:
        """Resolve YESTERDAY selector."""
        return self.event_store.get_yesterday_event(project)
    
    def search_context(self, query: str, project: str = None, limit: int = 5) -> list[dict]:
        """Search for relevant context (text search)."""
        return self.event_store.search_events(query, project, limit=5)
    
    def create_task(self, task_id: str, plan: list[dict], project: str = "") -> dict:
        """Create a new task."""
        return self.task_store.create_task(task_id, plan, project)
    
    def get_task(self, task_id: str) -> Optional[dict]:
        return self.task_store.get_task(task_id)
    
    def update_task_step(self, task_id: str, step: int, checkpoint: dict = None) -> bool:
        return self.task_store.update_step(task_id, step, checkpoint)
    
    def complete_task(self, task_id: str) -> bool:
        return self.task_store.complete_task(task_id)
    
    def get_incomplete_tasks(self) -> list:
        return self.task_store.get_incomplete_tasks()


# Global instance
_global_memory = None


def get_global_memory(persist_dir: pathlib.Path = None):
    """Get or create global memory instance."""
    global _global_memory
    if _global_memory is None:
        _global_memory = PersistentMemory(persist_dir)
    return _global_memory