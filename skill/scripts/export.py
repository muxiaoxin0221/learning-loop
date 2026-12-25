"""数据导出：Markdown 快照。"""
from __future__ import annotations

from pathlib import Path

from store import (  # type: ignore
    StoreError,
    course_conn,
    course_dir,
    now,
    read_course_meta,
    require_course,
)

SNAPSHOT_TABLES = [
    "sources",
    "chapters",
    "knowledge_points",
    "knowledge_relations",
    "papers",
    "questions",
    "paper_attempts",
    "attempts",
    "mastery",
    "update_batches",
]


def _rows(conn, table: str, course_id: str) -> list[dict]:
    rows = conn.execute(f"SELECT * FROM {table} WHERE course_id = ?", (course_id,)).fetchall()
    return [dict(r) for r in rows]


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def export_snapshot(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    if not course_id:
        raise StoreError("缺少 course_id")
    require_course(course_id, root)
    meta = read_course_meta(root, course_id)

    conn = course_conn(root, course_id)
    try:
        snapshot = {
            "exported_at": now(),
            "course": meta,
        }
        for table in SNAPSHOT_TABLES:
            snapshot[table] = _rows(conn, table, course_id)
    finally:
        conn.close()

    exports_dir = course_dir(root, course_id) / "exports"
    md_path = exports_dir / "snapshot.md"
    _write_atomic(md_path, _snapshot_markdown(snapshot))

    return {
        "course_id": course_id,
        "markdown_path": str(md_path),
        "counts": {table: len(snapshot[table]) for table in SNAPSHOT_TABLES},
    }


def _snapshot_markdown(snapshot: dict) -> str:
    course = snapshot["course"]
    lines = [
        f"# 课程快照：{course['name']}（{course['course_id']}）",
        "",
        f"- 导出时间：{snapshot['exported_at']}",
        f"- 数据版本：{course.get('data_version')}",
        "",
        "## 章节",
        "",
    ]
    chapters = snapshot.get("chapters", [])
    if chapters:
        for ch in chapters:
            kind = "章节" if ch.get("kind") == "chapter" else "小节"
            lines.append(
                f"- {kind} {ch.get('number') or ''} {ch.get('title')} "
                f"（{ch.get('markdown_path')}，状态 {ch.get('status')}）"
            )
    else:
        lines.append("（暂无章节）")
    lines += ["", "## 知识点", ""]
    kps = snapshot.get("knowledge_points", [])
    if kps:
        for kp in kps:
            lines.append(
                f"- {kp['knowledge_id']} {kp['name']}（状态 {kp['status']}，"
                f"定位 {kp.get('markdown_path') or '无'}）"
            )
    else:
        lines.append("（暂无知识点）")
    lines += ["", "## 试卷与试题", ""]
    papers = snapshot.get("papers", [])
    if papers:
        for paper in papers:
            lines.append(
                f"- {paper['paper_id']} {paper.get('title') or '未命名'}（模式 {paper['mode']}）"
            )
        lines.append("")
        lines.append(f"共 {len(snapshot.get('questions', []))} 道题目。")
    else:
        lines.append("（暂无试卷）")
    lines += ["", "## 作答与掌握状态", ""]
    lines.append(f"- 作答批次：{len(snapshot.get('paper_attempts', []))}")
    lines.append(f"- 逐题记录：{len(snapshot.get('attempts', []))}")
    mastery = snapshot.get("mastery", [])
    if mastery:
        for item in mastery:
            lines.append(f"- {item['knowledge_id']}：{item['status']}")
    else:
        lines.append("- 掌握状态：（暂无）")
    lines.append("")
    return "\n".join(lines)
