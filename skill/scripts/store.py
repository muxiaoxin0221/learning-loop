"""统一存储接口：课程初始化、catalog、SQLite schema 与课程配置。

所有持久化数据（含课程清单与配置）统一存入 SQLite，不再使用 JSON 数据文件。

所有其他脚本都通过这里的连接和辅助函数读写数据库，不直接拼 SQL。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ENV_DATA_DIR = "LL_DATA_DIR"
DEFAULT_DATA_DIR = "learning_data"
CATALOG_DB = "catalog.db"

DEFAULT_CONFIG = {
    "mastery": {
        "effective_statuses": ["graded"],
        "latest_attempt_only": True,
        "composite_primary_only": True,
        "levels": {
            "basic": {"easy": 1, "medium": 1},
            "mastered": {"easy": 1, "medium": 1, "hard": 1},
        },
        "weak_min_evidence": 1,
    },
    "grading": {"numeric_tolerance": 0.01},
    "variant": {"default_count": 5, "duplicate_threshold": 0.8},
}


class StoreError(Exception):
    """业务层可预期的错误（携带 CLI 退出码）。"""

    def __init__(self, message: str, code: int = 2, **extra):
        super().__init__(message)
        self.message = message
        self.code = code
        self.extra = extra

    def payload(self) -> dict:
        out = {"error": self.message}
        out.update(self.extra)
        return out


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def data_root(override: str | None = None) -> Path:
    if override:
        return Path(override).expanduser()
    env = os.environ.get(ENV_DATA_DIR)
    return Path(env).expanduser() if env else Path(DEFAULT_DATA_DIR)


# ---------------------------------------------------------------- 基础 schema

_SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS sources (
        source_id TEXT PRIMARY KEY,
        course_id TEXT NOT NULL,
        filename TEXT NOT NULL,
        path TEXT NOT NULL,
        file_type TEXT NOT NULL,
        file_hash TEXT NOT NULL,
        parse_status TEXT NOT NULL,
        parse_confidence TEXT,
        added_at TEXT NOT NULL,
        update_batch_id TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS chapters (
        chapter_id TEXT PRIMARY KEY,
        course_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        parent_id TEXT,
        kind TEXT NOT NULL,
        number TEXT,
        title TEXT NOT NULL,
        markdown_path TEXT NOT NULL,
        content_hash TEXT,
        inferred INTEGER NOT NULL DEFAULT 0,
        position INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active'
    )""",
    """CREATE TABLE IF NOT EXISTS knowledge_points (
        knowledge_id TEXT PRIMARY KEY,
        course_id TEXT NOT NULL,
        source_id TEXT,
        chapter_id TEXT,
        section_id TEXT,
        name TEXT NOT NULL,
        description TEXT,
        key_concepts TEXT,
        examples TEXT,
        importance TEXT,
        markdown_path TEXT,
        markdown_anchor TEXT,
        extraction_confidence REAL,
        inferred INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        split_from TEXT,
        merged_from TEXT,
        created_at TEXT,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS knowledge_relations (
        relation_id TEXT PRIMARY KEY,
        course_id TEXT NOT NULL,
        from_knowledge_id TEXT NOT NULL,
        to_knowledge_id TEXT NOT NULL,
        relation_type TEXT NOT NULL,
        source TEXT NOT NULL,
        confidence REAL,
        created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS papers (
        paper_id TEXT PRIMARY KEY,
        course_id TEXT NOT NULL,
        title TEXT,
        params TEXT NOT NULL,
        mode TEXT NOT NULL,
        scope TEXT,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS questions (
        question_id TEXT PRIMARY KEY,
        paper_id TEXT NOT NULL,
        course_id TEXT NOT NULL,
        question_type TEXT NOT NULL,
        question_content TEXT NOT NULL,
        options TEXT,
        knowledge_point_ids TEXT NOT NULL,
        primary_knowledge_point_id TEXT,
        difficulty TEXT NOT NULL,
        answer TEXT NOT NULL,
        explanation TEXT,
        grading_rubric TEXT,
        source_references TEXT,
        position INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active'
    )""",
    """CREATE TABLE IF NOT EXISTS paper_attempts (
        paper_attempt_id TEXT PRIMARY KEY,
        paper_id TEXT NOT NULL,
        course_id TEXT NOT NULL,
        submission_method TEXT,
        correct_count INTEGER NOT NULL DEFAULT 0,
        wrong_count INTEGER NOT NULL DEFAULT 0,
        total_count INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        submitted_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS attempts (
        attempt_id TEXT PRIMARY KEY,
        paper_attempt_id TEXT NOT NULL,
        course_id TEXT NOT NULL,
        question_id TEXT NOT NULL,
        user_answer TEXT,
        answered INTEGER NOT NULL DEFAULT 1,
        is_correct INTEGER,
        grading_status TEXT NOT NULL,
        confidence REAL,
        error_cause TEXT,
        error_cause_certainty TEXT,
        grading_basis TEXT,
        version INTEGER NOT NULL DEFAULT 1,
        is_latest INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS mastery (
        course_id TEXT NOT NULL,
        knowledge_id TEXT NOT NULL,
        status TEXT NOT NULL,
        evidence TEXT,
        evaluated_at TEXT,
        PRIMARY KEY (course_id, knowledge_id)
    )""",
    """CREATE TABLE IF NOT EXISTS update_batches (
        update_batch_id TEXT PRIMARY KEY,
        course_id TEXT NOT NULL,
        source_id TEXT,
        summary TEXT,
        before_state TEXT,
        after_state TEXT,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS diagnoses (
        diagnosis_id TEXT PRIMARY KEY,
        course_id TEXT NOT NULL,
        paper_attempt_id TEXT,
        result TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
]


def _apply_base_schema(conn: sqlite3.Connection) -> None:
    for stmt in _SCHEMA_STATEMENTS:
        conn.execute(stmt)
    conn.commit()


def open_db(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ---------------------------------------------------------------- catalog

_CATALOG_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS courses (
        course_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        path TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data_version INTEGER NOT NULL DEFAULT 1,
        config TEXT NOT NULL
    )""",
)


def _catalog_path(root: Path) -> Path:
    return root / CATALOG_DB


def _default_config() -> dict:
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _catalog_conn(root: Path) -> sqlite3.Connection:
    root.mkdir(parents=True, exist_ok=True)
    conn = open_db(_catalog_path(root))
    for stmt in _CATALOG_SCHEMA:
        conn.execute(stmt)
    conn.commit()
    return conn


def _course_entry(row) -> dict:
    return {
        "course_id": row["course_id"],
        "name": row["name"],
        "path": row["path"],
        "created_at": row["created_at"],
        "data_version": row["data_version"],
    }


def find_course(course_id: str, root: Path) -> dict | None:
    conn = _catalog_conn(root)
    try:
        row = conn.execute(
            "SELECT course_id, name, path, created_at, data_version "
            "FROM courses WHERE course_id = ?",
            (course_id,),
        ).fetchone()
        return _course_entry(row) if row is not None else None
    finally:
        conn.close()


def require_course(course_id: str, root: Path) -> dict:
    entry = find_course(course_id, root)
    if entry is None:
        raise StoreError(f"找不到课程：{course_id}")
    return entry


def course_dir(root: Path, course_id: str) -> Path:
    return root / course_id


def course_db_path(root: Path, course_id: str) -> Path:
    return course_dir(root, course_id) / "learning.db"


def read_course_meta(root: Path, course_id: str) -> dict:
    conn = _catalog_conn(root)
    try:
        row = conn.execute(
            "SELECT course_id, name, created_at, data_version, config "
            "FROM courses WHERE course_id = ?",
            (course_id,),
        ).fetchone()
        if row is None:
            raise StoreError(f"找不到课程：{course_id}")
        try:
            config = json.loads(row["config"])
        except (json.JSONDecodeError, TypeError):
            config = _default_config()
        return {
            "course_id": row["course_id"],
            "name": row["name"],
            "created_at": row["created_at"],
            "data_version": row["data_version"],
            "config": config,
        }
    finally:
        conn.close()


def write_course_meta(root: Path, course_id: str, meta: dict) -> None:
    conn = _catalog_conn(root)
    try:
        row = conn.execute(
            "SELECT course_id FROM courses WHERE course_id = ?", (course_id,)
        ).fetchone()
        if row is None:
            raise StoreError(f"找不到课程：{course_id}")
        config = meta.get("config")
        if not isinstance(config, dict):
            config = _default_config()
        conn.execute(
            """UPDATE courses
               SET name = ?, data_version = ?, config = ?
               WHERE course_id = ?""",
            (
                meta.get("name") or course_id,
                int(meta.get("data_version") or 1),
                json.dumps(config, ensure_ascii=False),
                course_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def course_conn(root: Path, course_id: str) -> sqlite3.Connection:
    require_course(course_id, root)
    return open_db(course_db_path(root, course_id))


def _next_course_id(conn: sqlite3.Connection) -> str:
    taken = {r["course_id"] for r in conn.execute("SELECT course_id FROM courses")}
    n = 1
    while True:
        candidate = f"COURSE{n:03d}"
        if candidate not in taken:
            return candidate
        n += 1


def init_course(name: str, root: Path) -> dict:
    if not name or not name.strip():
        raise StoreError("课程名称不能为空")
    name = name.strip()
    conn = _catalog_conn(root)
    try:
        row = conn.execute(
            "SELECT course_id FROM courses WHERE name = ?", (name,)
        ).fetchone()
        if row is not None:
            existing_id = row["course_id"]
            created = False
        else:
            course_id = _next_course_id(conn)
            cdir = course_dir(root, course_id)
            (cdir / "sources" / "original").mkdir(parents=True, exist_ok=True)
            (cdir / "markdown" / "images").mkdir(parents=True, exist_ok=True)

            db = open_db(course_db_path(root, course_id))
            try:
                _apply_base_schema(db)
            finally:
                db.close()

            created_at = now()
            conn.execute(
                """INSERT INTO courses
                   (course_id, name, path, created_at, data_version, config)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    course_id,
                    name,
                    course_id,
                    created_at,
                    1,
                    json.dumps(DEFAULT_CONFIG, ensure_ascii=False),
                ),
            )
            conn.commit()
            existing_id = course_id
            created = True
    finally:
        conn.close()
    return {"course": read_course_meta(root, existing_id), "created": created}


def list_courses(root: Path) -> list[dict]:
    conn = _catalog_conn(root)
    try:
        rows = conn.execute(
            "SELECT course_id, name, path, created_at, data_version "
            "FROM courses ORDER BY course_id"
        ).fetchall()
        return [_course_entry(r) for r in rows]
    finally:
        conn.close()


def update_config(root: Path, course_id: str, patch: dict) -> dict:
    meta = read_course_meta(root, course_id)
    config = meta.setdefault("config", {})
    _deep_merge(config, patch)
    write_course_meta(root, course_id, meta)
    return meta


def _deep_merge(base: dict, patch: dict) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value


# ---------------------------------------------------------------- 辅助

def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def next_seq(conn: sqlite3.Connection, table: str, column: str, prefix: str, width: int) -> str:
    """按表内已有最大编号生成下一个顺序 ID。"""
    rows = conn.execute(f"SELECT {column} AS id FROM {table}").fetchall()
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    highest = 0
    for row in rows:
        m = pattern.match(str(row["id"]))
        if m:
            highest = max(highest, int(m.group(1)))
    return f"{prefix}{highest + 1:0{width}d}"


def stable_id(prefix: str, *parts: str, width: int = 10) -> str:
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()
    return f"{prefix}{digest[:width]}"
