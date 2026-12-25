"""知识点索引：校验、稳定 ID、写入与查询。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from store import (  # type: ignore
    StoreError,
    course_conn,
    now,
    require_course,
    stable_id,
)

MIN_CONFIDENCE = 0.5


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _loads(value, default):
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default


def knowledge_id_for(course_id: str, chapter_number: str | None, name: str) -> str:
    """稳定知识点 ID：同一课程、同一章节编号、同一名称 → 同一 ID。"""
    return stable_id("K", course_id, str(chapter_number or ""), _normalize(name))


def _row_to_kp(row) -> dict:
    return {
        "knowledge_id": row["knowledge_id"],
        "course_id": row["course_id"],
        "source_id": row["source_id"],
        "chapter_id": row["chapter_id"],
        "section_id": row["section_id"],
        "name": row["name"],
        "description": row["description"],
        "key_concepts": _loads(row["key_concepts"], []),
        "examples": _loads(row["examples"], []),
        "importance": row["importance"],
        "markdown_path": row["markdown_path"],
        "markdown_anchor": row["markdown_anchor"],
        "extraction_confidence": row["extraction_confidence"],
        "inferred": bool(row["inferred"]),
        "status": row["status"],
        "split_from": _loads(row["split_from"], []),
        "merged_from": _loads(row["merged_from"], []),
    }


def _validate(item: dict, conn) -> tuple[str | None, dict | None]:
    name = (item.get("name") or "").strip()
    if not name:
        return "知识点名称不能为空", None

    chapter_id = item.get("chapter_id") or item.get("chapter")
    if not chapter_id:
        return "知识点缺少所属章节", None
    chapter = conn.execute(
        "SELECT * FROM chapters WHERE chapter_id = ?", (chapter_id,)
    ).fetchone()
    if chapter is None:
        return f"找不到章节：{chapter_id}", None

    section_id = item.get("section_id")
    section = None
    if section_id:
        section = conn.execute(
            "SELECT * FROM chapters WHERE chapter_id = ?", (section_id,)
        ).fetchone()
        if section is None:
            return f"找不到小节：{section_id}", None

    markdown_path = item.get("markdown_path") or chapter["markdown_path"]
    anchor = item.get("markdown_anchor")
    if not (markdown_path and str(anchor or "").strip()):
        return "知识点缺少来源定位（Markdown 路径与锚点）", None

    confidence = item.get("extraction_confidence")
    if confidence is None:
        return "知识点缺少提取置信度", None
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        return "知识点提取置信度不是数值", None
    if confidence < MIN_CONFIDENCE:
        return f"知识点提取置信度偏低（{confidence}），需人工核对后再入库", None

    fields = {
        "course_id": item.get("course_id"),
        "source_id": item.get("source_id") or chapter["source_id"],
        "chapter_id": chapter_id,
        "section_id": section_id,
        "name": name,
        "description": item.get("description") or "",
        "key_concepts": json.dumps(item.get("key_concepts") or [], ensure_ascii=False),
        "examples": json.dumps(item.get("examples") or [], ensure_ascii=False),
        "importance": item.get("importance"),
        "markdown_path": markdown_path,
        "markdown_anchor": anchor,
        "extraction_confidence": confidence,
        "inferred": 1 if item.get("inferred") else 0,
    }
    return None, fields


def add_knowledge_points(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    if not course_id:
        raise StoreError("缺少 course_id")
    require_course(course_id, root)
    items = payload.get("knowledge_points")
    if not isinstance(items, list):
        raise StoreError("knowledge_points 必须是数组")

    created: list[dict] = []
    updated: list[dict] = []
    rejected: list[dict] = []

    conn = course_conn(root, course_id)
    try:
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                rejected.append({"index": idx, "name": None, "reason": "条目不是对象"})
                continue
            reason, fields = _validate(item, conn)
            if reason:
                rejected.append({"index": idx, "name": item.get("name"), "reason": reason})
                continue
            chapter = conn.execute(
                "SELECT number FROM chapters WHERE chapter_id = ?", (fields["chapter_id"],)
            ).fetchone()
            kid = item.get("knowledge_id") or knowledge_id_for(
                course_id, chapter["number"], fields["name"]
            )
            existing = conn.execute(
                "SELECT * FROM knowledge_points WHERE knowledge_id = ?", (kid,)
            ).fetchone()
            ts = now()
            if existing is None:
                conn.execute(
                    """INSERT INTO knowledge_points
                       (knowledge_id, course_id, source_id, chapter_id, section_id, name,
                        description, key_concepts, examples, importance, markdown_path,
                        markdown_anchor, extraction_confidence, inferred, status,
                        split_from, merged_from, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active',
                               ?, ?, ?, ?)""",
                    (
                        kid,
                        course_id,
                        fields["source_id"],
                        fields["chapter_id"],
                        fields["section_id"],
                        fields["name"],
                        fields["description"],
                        fields["key_concepts"],
                        fields["examples"],
                        fields["importance"],
                        fields["markdown_path"],
                        fields["markdown_anchor"],
                        fields["extraction_confidence"],
                        fields["inferred"],
                        json.dumps(item.get("split_from") or [], ensure_ascii=False),
                        json.dumps(item.get("merged_from") or [], ensure_ascii=False),
                        ts,
                        ts,
                    ),
                )
                created.append(kid)
            else:
                conn.execute(
                    """UPDATE knowledge_points SET
                         description = ?, key_concepts = ?, examples = ?, importance = ?,
                         markdown_path = ?, markdown_anchor = ?,
                         extraction_confidence = ?, inferred = ?,
                         section_id = ?, updated_at = ?
                       WHERE knowledge_id = ?""",
                    (
                        fields["description"],
                        fields["key_concepts"],
                        fields["examples"],
                        fields["importance"],
                        fields["markdown_path"],
                        fields["markdown_anchor"],
                        fields["extraction_confidence"],
                        fields["inferred"],
                        fields["section_id"],
                        ts,
                        kid,
                    ),
                )
                updated.append(kid)
        conn.commit()

        def fetch(ids):
            if not ids:
                return []
            marks = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"SELECT * FROM knowledge_points WHERE knowledge_id IN ({marks})", ids
            ).fetchall()
            return [_row_to_kp(r) for r in rows]

        return {
            "course_id": course_id,
            "created": fetch(created),
            "updated": fetch(updated),
            "rejected": rejected,
        }
    finally:
        conn.close()


def list_knowledge_points(root: Path, course_id: str, **filters) -> dict:
    require_course(course_id, root)
    sql = "SELECT * FROM knowledge_points WHERE course_id = ?"
    params: list = [course_id]
    if filters.get("chapter"):
        sql += " AND chapter_id = ?"
        params.append(filters["chapter"])
    if filters.get("section"):
        sql += " AND section_id = ?"
        params.append(filters["section"])
    if filters.get("source"):
        sql += " AND source_id = ?"
        params.append(filters["source"])
    if filters.get("status"):
        sql += " AND status = ?"
        params.append(filters["status"])
    sql += " ORDER BY chapter_id, knowledge_id"
    conn = course_conn(root, course_id)
    try:
        rows = conn.execute(sql, params).fetchall()
        return {
            "course_id": course_id,
            "knowledge_points": [_row_to_kp(r) for r in rows],
        }
    finally:
        conn.close()


def show_knowledge_point(root: Path, course_id: str, knowledge_id: str) -> dict:
    require_course(course_id, root)
    conn = course_conn(root, course_id)
    try:
        row = conn.execute(
            "SELECT * FROM knowledge_points WHERE knowledge_id = ? AND course_id = ?",
            (knowledge_id, course_id),
        ).fetchone()
        if row is None:
            raise StoreError(f"找不到知识点：{knowledge_id}")
        kp = _row_to_kp(row)
        chapter = conn.execute(
            "SELECT chapter_id, number, title, markdown_path FROM chapters WHERE chapter_id = ?",
            (row["chapter_id"],),
        ).fetchone()
        if chapter:
            kp["chapter_title"] = chapter["title"]
            kp["chapter_number"] = chapter["number"]
        if row["section_id"]:
            section = conn.execute(
                "SELECT chapter_id, number, title FROM chapters WHERE chapter_id = ?",
                (row["section_id"],),
            ).fetchone()
            if section:
                kp["section_title"] = section["title"]
                kp["section_number"] = section["number"]
        kp["source_references"] = {
            "chapter_id": kp["chapter_id"],
            "section_id": kp["section_id"],
            "markdown_path": kp["markdown_path"],
            "markdown_anchor": kp["markdown_anchor"],
        }
        return {"course_id": course_id, "knowledge_point": kp}
    finally:
        conn.close()
