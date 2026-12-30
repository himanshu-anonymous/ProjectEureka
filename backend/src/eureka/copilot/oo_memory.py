"""NOOA-Inspired RBAC-Partitioned SQLite Memory Store for Nirdeshak v3.

Provides a thread-safe, inspectable SQLite memory store with ACT-R recency +
importance scoring, strictly partitioned by `(role, division, district_code)` so
lower-clearance officers (e.g. collector_palghar) and statewide admins never
share or leak memory partitions.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from eureka.copilot.config import get_copilot_settings

logger = logging.getLogger("eureka.copilot.oo_memory")

_EMAIL_RE = re.compile(r"[\w\.-]+@[\w\.-]+\.\w+")
_PHONE_RE = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
_NUMERIC_RE = re.compile(r"\b\d+(?:\.\d+)?(?:\s*%)?\b")
_DISALLOWED_INCIDENT_WORDS = (
    "killed",
    "protest",
    "riot",
    "fire",
    "accident",
    "bribe",
    "arrest",
    "scam",
    "rumor",
)
_ALLOWED_TOPIC_KEYWORDS = (
    "language",
    "marathi",
    "hindi",
    "english",
    "chart",
    "table",
    "bar",
    "line",
    "kpi",
    "pinned",
    "district",
    "summary",
    "concise",
    "detailed",
    "bilingual",
)


def is_safe_preference_text(text: str) -> bool:
    """Validate that memory content contains only safe presentation preferences."""
    if not text or not text.strip():
        return False
    if _EMAIL_RE.search(text) or _PHONE_RE.search(text) or _NUMERIC_RE.search(text):
        return False
    lowered = text.lower()
    if any(w in lowered for w in _DISALLOWED_INCIDENT_WORDS):
        return False
    return any(k in lowered for k in _ALLOWED_TOPIC_KEYWORDS)


def normalize_partition(
    role: Optional[str],
    division: Optional[str],
    district_code: Optional[str],
) -> tuple[str, str, str]:
    """Normalize `(role, division, district_code)` into a canonical RBAC partition key."""
    return (
        (role or "").strip().lower(),
        (division or "").strip().lower(),
        (district_code or "").strip().upper(),
    )


def compute_act_r_score(
    *,
    importance: float,
    access_count: int,
    age_hours: float,
    lexical_overlap: float = 0.0,
    decay: float = 0.5,
) -> float:
    """Compute ACT-R inspired recency + importance activation score.

    Combines base-level activation ln(access_count / (1 + age_hours)^d),
    bounded importance [0.0, 1.0], and query lexical overlap.
    """
    bounded_imp = max(0.0, min(1.0, float(importance)))
    bounded_age = max(0.0, float(age_hours))
    bounded_count = max(1, int(access_count))
    base_level = math.log(bounded_count / ((1.0 + bounded_age) ** decay))
    recency_component = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, base_level))))
    lex_component = max(0.0, min(1.0, float(lexical_overlap)))
    return round((1.5 * bounded_imp) + recency_component + (0.5 * lex_component), 6)


class MemoryEntry(BaseModel):
    """Typed OO memory entry stored in the RBAC-partitioned SQLite store."""

    model_config = ConfigDict(extra="forbid")

    id: str
    user_pseudonym: str
    role: str
    division: str = ""
    district_code: str = ""
    content: str
    importance: float = Field(default=0.7, ge=0.0, le=1.0)
    access_count: int = Field(default=1, ge=1)
    created_at: float
    last_accessed_at: float
    act_r_score: float = 0.0


class RBACSQLiteMemoryStore:
    """Thread-safe, inspectable SQLite memory store partitioned by `(role, division, district_code)`."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        *,
        secret_salt: Optional[str] = None,
    ) -> None:
        settings = get_copilot_settings()
        self.db_path = str(db_path or settings.COPILOT_MEMORY_SQLITE_PATH)
        self._secret_salt = secret_salt
        self._lock = threading.RLock()
        self._is_memory_uri = self.db_path == ":memory:" or self.db_path.startswith("file::memory:")
        self._shared_mem_conn: Optional[sqlite3.Connection] = None
        self._init_schema()

    def _pseudonymize(self, username: str) -> str:
        settings = get_copilot_settings()
        salt = self._secret_salt or settings.COPILOT_SECRET_SALT
        if not self._secret_salt and not settings.has_safe_memory_salt():
            raise ValueError("A non-default COPILOT_SECRET_SALT is required in production/staging.")
        return hmac.new(salt.encode("utf-8"), username.encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    def _connect(self) -> sqlite3.Connection:
        if self._is_memory_uri:
            if self._shared_mem_conn is None:
                self._shared_mem_conn = sqlite3.connect(
                    self.db_path,
                    timeout=5.0,
                    check_same_thread=False,
                    uri=self.db_path.startswith("file:"),
                )
                self._shared_mem_conn.row_factory = sqlite3.Row
            return self._shared_mem_conn

        path_obj = Path(self.db_path)
        path_obj.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path_obj), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _close_if_needed(self, conn: sqlite3.Connection) -> None:
        if not self._is_memory_uri:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS nirdeshak_memory (
                        id TEXT PRIMARY KEY,
                        user_pseudonym TEXT NOT NULL,
                        role TEXT NOT NULL,
                        division TEXT NOT NULL,
                        district_code TEXT NOT NULL,
                        content TEXT NOT NULL,
                        importance REAL NOT NULL DEFAULT 0.7,
                        access_count INTEGER NOT NULL DEFAULT 1,
                        created_at REAL NOT NULL,
                        last_accessed_at REAL NOT NULL,
                        ttl_days INTEGER NOT NULL DEFAULT 90
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_nirdeshak_mem_partition
                        ON nirdeshak_memory (role, division, district_code, user_pseudonym)
                    """
                )
                conn.commit()
            finally:
                self._close_if_needed(conn)

    def add_preference(
        self,
        *,
        username: str,
        role: str,
        division: Optional[str],
        district_code: Optional[str],
        content: str,
        importance: float = 0.7,
        ttl_days: int = 90,
        now_ts: Optional[float] = None,
    ) -> Optional[MemoryEntry]:
        """Store or reinforce a safe presentation preference inside its strict RBAC partition."""
        if not is_safe_preference_text(content):
            return None

        pseudo = self._pseudonymize(username)
        r_norm, div_norm, dist_norm = normalize_partition(role, division, district_code)
        now = float(now_ts if now_ts is not None else time.time())
        clean_content = content.strip()
        bounded_imp = max(0.0, min(1.0, float(importance)))

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT * FROM nirdeshak_memory
                    WHERE user_pseudonym = ? AND role = ? AND division = ? AND district_code = ? AND content = ?
                    """,
                    (pseudo, r_norm, div_norm, dist_norm, clean_content),
                ).fetchone()

                if row is not None:
                    new_count = int(row["access_count"]) + 1
                    new_imp = max(float(row["importance"]), bounded_imp)
                    conn.execute(
                        """
                        UPDATE nirdeshak_memory
                        SET access_count = ?, importance = ?, last_accessed_at = ?
                        WHERE id = ? AND role = ? AND division = ? AND district_code = ?
                        """,
                        (new_count, new_imp, now, row["id"], r_norm, div_norm, dist_norm),
                    )
                    conn.commit()
                    return MemoryEntry(
                        id=str(row["id"]),
                        user_pseudonym=pseudo,
                        role=r_norm,
                        division=div_norm,
                        district_code=dist_norm,
                        content=clean_content,
                        importance=new_imp,
                        access_count=new_count,
                        created_at=float(row["created_at"]),
                        last_accessed_at=now,
                        act_r_score=compute_act_r_score(
                            importance=new_imp,
                            access_count=new_count,
                            age_hours=0.0,
                        ),
                    )

                entry_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO nirdeshak_memory (
                        id, user_pseudonym, role, division, district_code,
                        content, importance, access_count, created_at, last_accessed_at, ttl_days
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        pseudo,
                        r_norm,
                        div_norm,
                        dist_norm,
                        clean_content,
                        bounded_imp,
                        1,
                        now,
                        now,
                        max(1, int(ttl_days)),
                    ),
                )
                conn.commit()
                return MemoryEntry(
                    id=entry_id,
                    user_pseudonym=pseudo,
                    role=r_norm,
                    division=div_norm,
                    district_code=dist_norm,
                    content=clean_content,
                    importance=bounded_imp,
                    access_count=1,
                    created_at=now,
                    last_accessed_at=now,
                    act_r_score=compute_act_r_score(
                        importance=bounded_imp,
                        access_count=1,
                        age_hours=0.0,
                    ),
                )
            finally:
                self._close_if_needed(conn)

    def search_preferences(
        self,
        *,
        username: str,
        query: str,
        role: str,
        division: Optional[str],
        district_code: Optional[str],
        limit: int = 5,
        now_ts: Optional[float] = None,
        touch_on_hit: bool = True,
    ) -> List[MemoryEntry]:
        """Retrieve memories strictly from `(role, division, district_code)` ranked by ACT-R score."""
        pseudo = self._pseudonymize(username)
        r_norm, div_norm, dist_norm = normalize_partition(role, division, district_code)
        now = float(now_ts if now_ts is not None else time.time())
        q_tokens = {
            tok for tok in re.findall(r"[\w\u0900-\u097F]+", (query or "").lower()) if len(tok) > 1
        }

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM nirdeshak_memory
                    WHERE user_pseudonym = ? AND role = ? AND division = ? AND district_code = ?
                    """,
                    (pseudo, r_norm, div_norm, dist_norm),
                ).fetchall()

                scored: List[MemoryEntry] = []
                expired_ids: List[str] = []
                for row in rows:
                    ttl_sec = max(1, int(row["ttl_days"])) * 86400.0
                    if now - float(row["created_at"]) > ttl_sec:
                        expired_ids.append(str(row["id"]))
                        continue
                    content = str(row["content"])
                    if not is_safe_preference_text(content):
                        continue
                    c_tokens = {
                        tok for tok in re.findall(r"[\w\u0900-\u097F]+", content.lower()) if len(tok) > 1
                    }
                    overlap = (len(q_tokens & c_tokens) / max(1, len(q_tokens))) if q_tokens else 0.0
                    age_hours = max(0.0, (now - float(row["last_accessed_at"])) / 3600.0)
                    score = compute_act_r_score(
                        importance=float(row["importance"]),
                        access_count=int(row["access_count"]),
                        age_hours=age_hours,
                        lexical_overlap=overlap,
                    )
                    scored.append(
                        MemoryEntry(
                            id=str(row["id"]),
                            user_pseudonym=pseudo,
                            role=r_norm,
                            division=div_norm,
                            district_code=dist_norm,
                            content=content,
                            importance=float(row["importance"]),
                            access_count=int(row["access_count"]),
                            created_at=float(row["created_at"]),
                            last_accessed_at=float(row["last_accessed_at"]),
                            act_r_score=score,
                        )
                    )

                if expired_ids:
                    conn.executemany(
                        "DELETE FROM nirdeshak_memory WHERE id = ? AND role = ? AND division = ? AND district_code = ?",
                        [(eid, r_norm, div_norm, dist_norm) for eid in expired_ids],
                    )
                    conn.commit()

                scored.sort(key=lambda e: (e.act_r_score, e.last_accessed_at), reverse=True)
                selected = scored[: max(1, int(limit))]

                if touch_on_hit and selected:
                    for item in selected:
                        conn.execute(
                            """
                            UPDATE nirdeshak_memory
                            SET access_count = access_count + 1, last_accessed_at = ?
                            WHERE id = ? AND role = ? AND division = ? AND district_code = ?
                            """,
                            (now, item.id, r_norm, div_norm, dist_norm),
                        )
                    conn.commit()
                return selected
            finally:
                self._close_if_needed(conn)

    def list_memories(
        self,
        *,
        username: str,
        role: str,
        division: Optional[str],
        district_code: Optional[str],
    ) -> List[Dict[str, Any]]:
        """List all non-expired memories for the caller within their exact RBAC partition."""
        entries = self.search_preferences(
            username=username,
            query="",
            role=role,
            division=division,
            district_code=district_code,
            limit=100,
            touch_on_hit=False,
        )
        return [
            {
                "id": e.id,
                "memory": e.content,
                "role": e.role,
                "division": e.division,
                "district_code": e.district_code,
                "importance": e.importance,
                "access_count": e.access_count,
                "act_r_score": e.act_r_score,
                "created_at": e.created_at,
                "last_accessed_at": e.last_accessed_at,
            }
            for e in entries
        ]

    def inspect_partition(
        self,
        *,
        role: str,
        division: Optional[str] = None,
        district_code: Optional[str] = None,
    ) -> List[MemoryEntry]:
        """Inspect all stored rows strictly within a single `(role, division, district_code)` partition."""
        r_norm, div_norm, dist_norm = normalize_partition(role, division, district_code)
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM nirdeshak_memory
                    WHERE role = ? AND division = ? AND district_code = ?
                    ORDER BY last_accessed_at DESC
                    """,
                    (r_norm, div_norm, dist_norm),
                ).fetchall()
                out: List[MemoryEntry] = []
                for row in rows:
                    age_hours = max(0.0, (now - float(row["last_accessed_at"])) / 3600.0)
                    out.append(
                        MemoryEntry(
                            id=str(row["id"]),
                            user_pseudonym=str(row["user_pseudonym"]),
                            role=r_norm,
                            division=div_norm,
                            district_code=dist_norm,
                            content=str(row["content"]),
                            importance=float(row["importance"]),
                            access_count=int(row["access_count"]),
                            created_at=float(row["created_at"]),
                            last_accessed_at=float(row["last_accessed_at"]),
                            act_r_score=compute_act_r_score(
                                importance=float(row["importance"]),
                                access_count=int(row["access_count"]),
                                age_hours=age_hours,
                            ),
                        )
                    )
                return out
            finally:
                self._close_if_needed(conn)

    def delete_memory(
        self,
        *,
        username: str,
        role: str,
        division: Optional[str],
        district_code: Optional[str],
        memory_id: str,
    ) -> bool:
        """Delete a memory entry only if owned by caller AND inside their RBAC partition."""
        pseudo = self._pseudonymize(username)
        r_norm, div_norm, dist_norm = normalize_partition(role, division, district_code)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    DELETE FROM nirdeshak_memory
                    WHERE id = ? AND user_pseudonym = ? AND role = ? AND division = ? AND district_code = ?
                    """,
                    (str(memory_id), pseudo, r_norm, div_norm, dist_norm),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                self._close_if_needed(conn)

    def delete_all_memories(
        self,
        *,
        username: str,
        role: str,
        division: Optional[str],
        district_code: Optional[str],
    ) -> int:
        """Purge all memories owned by caller within their exact RBAC partition."""
        pseudo = self._pseudonymize(username)
        r_norm, div_norm, dist_norm = normalize_partition(role, division, district_code)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    DELETE FROM nirdeshak_memory
                    WHERE user_pseudonym = ? AND role = ? AND division = ? AND district_code = ?
                    """,
                    (pseudo, r_norm, div_norm, dist_norm),
                )
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                self._close_if_needed(conn)
