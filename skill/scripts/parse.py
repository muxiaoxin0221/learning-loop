"""教材解析：登记原始教材、写入章节 Markdown、计算质量报告与置信度门控。"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from store import (  # type: ignore
    StoreError,
    course_conn,
    course_dir,
    file_hash,
    next_seq,
    now,
    require_course,
)

TRUNCATION_TAIL = set("，,、；;：:（(-—…")
FAILED_MARKERS = ("<!-- ll:conversion-failed -->",)
CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
RANK_CONFIDENCE = {v: k for k, v in CONFIDENCE_RANK.items()}

CONVERSION_KEYS = ("tables", "formulas", "images")


def _min_confidence(*values: str | None) -> str:
    ranks = [CONFIDENCE_RANK[v] for v in values if v]
    return RANK_CONFIDENCE[min(ranks)] if ranks else "high"


def _balanced(text: str) -> bool:
    pairs = {"(": ")", "（": "）", "[": "]", "【": "】"}
    stack = []
    for ch in text:
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in pairs.values():
            if not stack or stack.pop() != ch:
                return False
    return not stack


def analyze_chapter(chapter: dict) -> dict:
    text = chapter.get("markdown") or ""
    stripped = re.sub(r"\s+", "", text)
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    headings = [
        {"level": len(m.group(1)), "text": m.group(2).strip()}
        for m in re.finditer(r"^(#{1,6})\s+(.*)$", text, re.M)
    ]
    empty = len(stripped) == 0
    tail = text.rstrip()[-1:] if text.strip() else ""
    suspected_truncation = (not empty) and (
        tail in TRUNCATION_TAIL
        or not _balanced(text)
        or "<!-- ll:truncated -->" in text
    )
    failed_markers = sum(text.count(marker) for marker in FAILED_MARKERS)
    return {
        "number": chapter.get("number"),
        "title": chapter.get("title"),
        "word_count": len(stripped),
        "paragraph_count": len(paragraphs),
        "heading_levels": sorted({h["level"] for h in headings}),
        "headings": headings,
        "empty": empty,
        "suspected_truncation": suspected_truncation,
        "inferred": bool(chapter.get("inferred")),
        "conversion_failed_markers": failed_markers,
    }


def quality_report(
    chapters: list[dict],
    conversion: dict | None = None,
    explicit_confidence: str | None = None,
) -> dict:
    """计算解析质量报告与总体置信度（高/中/低）。"""
    conversion = conversion or {}
    stats = {}
    total_conversions = 0
    failed_conversions = 0
    for key in CONVERSION_KEYS:
        block = conversion.get(key) or {}
        total = int(block.get("total", 0) or 0)
        failed = int(block.get("failed", 0) or 0)
        stats[key] = {"total": total, "failed": failed}
        total_conversions += total
        failed_conversions += failed

    chapter_reports = [analyze_chapter(ch) for ch in chapters]
    failed_conversions += sum(c["conversion_failed_markers"] for c in chapter_reports)


    warnings: list[str] = []
    low_reasons: list[str] = []
    medium_reasons: list[str] = []

    for rep in chapter_reports:
        label = rep["number"] or rep["title"]
        if rep["empty"]:
            low_reasons.append(f"第{label}章为空章节")
            warnings.append(f"第{label}章为空章节")
        elif rep["suspected_truncation"]:
            medium_reasons.append(f"第{label}章疑似截断")
            warnings.append(f"第{label}章疑似截断")
        if rep["inferred"]:
            medium_reasons.append(f"第{label}章结构为推断结果")
            warnings.append(f"第{label}章结构为推断结果，需用户核对")

    if failed_conversions:
        medium_reasons.append(f"{failed_conversions} 项表格/公式/图片转换失败")
        warnings.append(
            f"{failed_conversions} 项表格/公式/图片转换失败，已在 Markdown 中保留原图引用或说明"
        )
    failed_ratio = (failed_conversions / total_conversions) if total_conversions else 0.0
    if total_conversions and (failed_ratio > 0.25 or failed_conversions >= 3):
        low_reasons.append("转换失败比例过高，关键内容无法可靠识别")

    computed = "high"
    if low_reasons:
        computed = "low"
    elif medium_reasons:
        computed = "medium"

    confidence = _min_confidence(computed, explicit_confidence)
    if confidence == "low" and not low_reasons:
        low_reasons.append("解析置信度被标记为低")
    if confidence == "medium" and not medium_reasons and not low_reasons:
        medium_reasons.append("解析置信度被标记为中")
    if confidence == "high" and explicit_confidence:
        confidence = computed if CONFIDENCE_RANK[computed] < CONFIDENCE_RANK[confidence] else confidence

    return {
        "chapters": chapter_reports,
        "conversion": {
            **stats,
            "total": total_conversions,
            "failed": failed_conversions,
        },
        "overall_confidence": confidence,
        "warnings": warnings,
        "low_confidence_reasons": low_reasons,
        "medium_confidence_reasons": medium_reasons,
    }


def _chapter_filename(index: int, chapter: dict) -> str:
    number = chapter.get("number")
    if isinstance(number, str) and number.strip().isdigit():
        n = int(number.strip())
    elif isinstance(number, int):
        n = number
    else:
        n = index + 1
    return f"chapter_{n:02d}.md"


def _chapter_markdown(chapter: dict) -> str:
    if chapter.get("markdown") is not None:
        return chapter["markdown"]
    parts = []
    for section in chapter.get("sections") or []:
        if section.get("title"):
            level = "##"
            parts.append(f"{level} {section['title']}")
        if section.get("markdown"):
            parts.append(section["markdown"])
    return "\n\n".join(parts)


def normalize_chapters(chapters: list[dict]) -> list[dict]:
    """把章节 payload 规整为统一结构（补齐 markdown 内容）。"""
    normalized = []
    for ch in chapters:
        item = dict(ch)
        item["markdown"] = _chapter_markdown(ch)
        normalized.append(item)
    return normalized


def _find_duplicate_source(root: Path, course_id: str, filename: str, src_file: Path, chapters: list[dict]):
    digest = file_hash(src_file)
    conn = course_conn(root, course_id)
    try:
        row = conn.execute(
            "SELECT * FROM sources WHERE course_id = ? AND filename = ? AND file_hash = ? "
            "ORDER BY source_id LIMIT 1",
            (course_id, filename, digest),
        ).fetchone()
        if row is None:
            return None
        chapter_rows = conn.execute(
            "SELECT * FROM chapters WHERE source_id = ? AND kind = 'chapter' AND status = 'active' "
            "ORDER BY position",
            (row["source_id"],),
        ).fetchall()
        if len(chapter_rows) != len(chapters):
            return None
        for db_row, ch in zip(chapter_rows, chapters):
            if db_row["content_hash"] != _content_hash(ch["markdown"]):
                return None
            if str(db_row["title"]) != str(ch["title"]):
                return None
        quality = quality_report(chapters, None, row["parse_confidence"])
        source_row = {
            "source_id": row["source_id"],
            "course_id": course_id,
            "filename": row["filename"],
            "path": row["path"],
            "file_type": row["file_type"],
            "file_hash": row["file_hash"],
            "parse_status": row["parse_status"],
            "parse_confidence": row["parse_confidence"],
        }
        chapters_out = []
        for db_row in chapter_rows:
            sections = conn.execute(
                "SELECT chapter_id, number, title, inferred "
                "FROM chapters WHERE parent_id = ? ORDER BY position",
                (db_row["chapter_id"],),
            ).fetchall()
            chapters_out.append(
                {
                    "chapter_id": db_row["chapter_id"],
                    "number": db_row["number"],
                    "title": db_row["title"],
                    "markdown_path": db_row["markdown_path"],
                    "inferred": bool(db_row["inferred"]),
                    "sections": [dict(sec) for sec in sections],
                }
            )
        return {
            "paused": False,
            "deduplicated": True,
            "course_id": course_id,
            "source_id": row["source_id"],
            "source": source_row,
            "sources": [source_row],
            "confidence": row["parse_confidence"],
            "chapters": chapters_out,
            "quality_report": quality,
        }
    finally:
        conn.close()


def ingest(root: Path, payload: dict) -> tuple[dict, int]:
    course_id = payload.get("course_id")
    if not course_id:
        raise StoreError("缺少 course_id")
    require_course(course_id, root)

    source_in = payload.get("source") or {}
    chapters_in = payload.get("chapters") or []
    if not source_in.get("filename"):
        raise StoreError("缺少 source.filename")
    if not chapters_in:
        raise StoreError("缺少 chapters")
    for idx, ch in enumerate(chapters_in):
        if not ch.get("title"):
            raise StoreError(f"第 {idx + 1} 章缺少标题")

    normalized = normalize_chapters(chapters_in)

    report = quality_report(
        normalized,
        payload.get("conversion"),
        source_in.get("confidence"),
    )
    if report["overall_confidence"] == "low":
        return {
            "paused": True,
            "confidence": "low",
            "quality_report": report,
            "prompt": "本次解析置信度低，已暂停。请核对原教材后再继续，不将不确定内容当作事实。",
        }, 3

    original_path = source_in.get("original_path")
    if not original_path:
        raise StoreError("缺少 source.original_path")
    src_file = Path(original_path).expanduser()
    if not src_file.is_file():
        raise StoreError(f"找不到原始教材文件：{original_path}")

    # 幂等：同一教材（同哈希、同章节内容）重复解析时复用已有记录
    existing = _find_duplicate_source(root, course_id, source_in["filename"], src_file, normalized)
    if existing is not None:
        return existing, 0

    cdir = course_dir(root, course_id)
    original_dir = cdir / "sources" / "original"
    original_dir.mkdir(parents=True, exist_ok=True)
    dest_original = original_dir / source_in["filename"]
    shutil.copyfile(src_file, dest_original)
    digest = file_hash(dest_original)

    markdown_dir = cdir / "markdown"
    (markdown_dir / "images").mkdir(parents=True, exist_ok=True)

    conn = course_conn(root, course_id)
    try:
        source_id = next_seq(conn, "sources", "source_id", "S", 3)
        confidence = report["overall_confidence"]
        parse_status = "parsed" if confidence == "high" else "parsed_with_warnings"
        conn.execute(
            """INSERT INTO sources
               (source_id, course_id, filename, path, file_type, file_hash,
                parse_status, parse_confidence, added_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                source_id,
                course_id,
                source_in["filename"],
                f"sources/original/{source_in['filename']}",
                source_in.get("file_type") or dest_original.suffix.lstrip("."),
                digest,
                parse_status,
                confidence,
                now(),
            ),
        )

        chapters_out = []
        for idx, ch in enumerate(normalized):
            text = ch["markdown"]
            md_name = _chapter_filename(idx, ch)
            md_path = markdown_dir / md_name
            md_path.write_text(text, encoding="utf-8")
            rel_path = f"markdown/{md_name}"
            chapter_id = next_seq(conn, "chapters", "chapter_id", "CH", 3)
            conn.execute(
                """INSERT INTO chapters
                   (chapter_id, course_id, source_id, parent_id, kind, number, title,
                    markdown_path, content_hash, inferred, position)
                   VALUES (?, ?, ?, NULL, 'chapter', ?, ?, ?, ?, ?, ?)""",
                (
                    chapter_id,
                    course_id,
                    source_id,
                    ch.get("number"),
                    ch["title"],
                    rel_path,
                    _content_hash(text),
                    1 if ch.get("inferred") else 0,
                    idx,
                ),
            )
            sections_out = []
            for s_idx, sec in enumerate(ch.get("sections") or []):
                sec_id = next_seq(conn, "chapters", "chapter_id", "SEC", 3)
                conn.execute(
                    """INSERT INTO chapters
                       (chapter_id, course_id, source_id, parent_id, kind, number, title,
                        markdown_path, content_hash, inferred, position)
                       VALUES (?, ?, ?, ?, 'section', ?, ?, ?, ?, ?, ?)""",
                    (
                        sec_id,
                        course_id,
                        source_id,
                        chapter_id,
                        sec.get("number"),
                        sec["title"],
                        rel_path,
                        _content_hash(sec.get("markdown") or ""),
                        1 if sec.get("inferred") else 0,
                        s_idx,
                    ),
                )
                sections_out.append(
                    {
                        "section_id": sec_id,
                        "chapter_id": chapter_id,
                        "number": sec.get("number"),
                        "title": sec["title"],
                        "markdown_path": rel_path,
                        "inferred": bool(sec.get("inferred")),
                    }
                )
            chapters_out.append(
                {
                    "chapter_id": chapter_id,
                    "number": ch.get("number"),
                    "title": ch["title"],
                    "markdown_path": rel_path,
                    "inferred": bool(ch.get("inferred")),
                    "sections": sections_out,
                }
            )
        conn.commit()
    finally:
        conn.close()

    source_row = {
        "source_id": source_id,
        "course_id": course_id,
        "filename": source_in["filename"],
        "path": f"sources/original/{source_in['filename']}",
        "file_type": source_in.get("file_type") or dest_original.suffix.lstrip("."),
        "file_hash": digest,
        "parse_status": parse_status,
        "parse_confidence": confidence,
    }
    return {
        "paused": False,
        "course_id": course_id,
        "source_id": source_id,
        "source": source_row,
        "sources": [source_row],
        "confidence": confidence,
        "chapters": chapters_out,
        "quality_report": report,
    }, 0


def _content_hash(text: str) -> str:
    from store import content_hash  # type: ignore

    return content_hash(text)
