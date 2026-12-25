"""教材增量更新：哈希/章节差异、变更摘要、逻辑删除、拆分合并确认、更新批次。"""
from __future__ import annotations

import json
import re
import shutil
from collections import defaultdict
from pathlib import Path

from knowledge import _validate, knowledge_id_for  # type: ignore
from parse import (  # type: ignore
    _chapter_filename,
    normalize_chapters,
    quality_report,
)
from store import (  # type: ignore
    StoreError,
    content_hash,
    course_conn,
    course_dir,
    file_hash,
    next_seq,
    now,
    read_course_meta,
    require_course,
    write_course_meta,
)

AUTO_SIMILARITY = 0.5


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _bigrams(text: str) -> set[str]:
    t = _normalize(text)
    if len(t) < 2:
        return {t} if t else set()
    return {t[i : i + 2] for i in range(len(t) - 1)}


def similarity(new_text: str, old_text: str) -> float:
    """内容相似度（字符二元组 Dice 系数），用于识别拆分/合并/改名。"""
    a, b = _bigrams(new_text), _bigrams(old_text)
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def _kp_text(item_or_row) -> str:
    if isinstance(item_or_row, dict):
        return f"{item_or_row.get('name', '')} {item_or_row.get('description', '')}"
    text = f"{item_or_row['name']} {item_or_row['description'] or ''}"
    return text


def _chapter_key(number, title) -> str:
    if number is not None and str(number).strip():
        return str(number).strip()
    return f"title:{str(title or '').strip()}"


def _loads(value, default):
    if not value:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default


def _find_source(conn, course_id: str, payload: dict):
    source_id = payload.get("source_id")
    if source_id:
        row = conn.execute(
            "SELECT * FROM sources WHERE source_id = ? AND course_id = ?",
            (source_id, course_id),
        ).fetchone()
        if row is None:
            raise StoreError(f"找不到教材来源：{source_id}")
        return row
    filename = (payload.get("source") or {}).get("filename") or payload.get("filename")
    if filename:
        row = conn.execute(
            "SELECT * FROM sources WHERE filename = ? AND course_id = ? ORDER BY source_id DESC LIMIT 1",
            (filename, course_id),
        ).fetchone()
        if row is not None:
            return row
    raise StoreError("需要提供 source_id 或 source.filename")


def _snapshot(conn, course_id: str) -> dict:
    chapters = conn.execute(
        "SELECT chapter_id, number, title, markdown_path, status "
        "FROM chapters WHERE course_id = ? AND kind = 'chapter' AND status = 'active' ORDER BY position",
        (course_id,),
    ).fetchall()
    kps = conn.execute(
        "SELECT knowledge_id, name, chapter_id, status FROM knowledge_points "
        "WHERE course_id = ? AND status = 'active' ORDER BY knowledge_id",
        (course_id,),
    ).fetchall()
    return {
        "chapters": [dict(r) for r in chapters],
        "knowledge_points": [dict(r) for r in kps],
    }


def _plan_knowledge_changes(
    existing_rows: list,
    chapter_key_by_id: dict[str, str],
    new_items: list[tuple[str, dict]],
):
    """把新解析出的知识点与既有知识点对齐，输出计划与需确认提案。"""
    existing_by_key: dict[tuple[str, str], object] = {}
    for row in existing_rows:
        key = chapter_key_by_id.get(row["chapter_id"]) or _chapter_key(None, row["chapter_id"])
        existing_by_key[(key, _normalize(row["name"]))] = row

    matched: list[tuple[object, dict]] = []
    unmatched_new: list[tuple[str, dict]] = []
    for key, item in new_items:
        row = existing_by_key.get((key, _normalize(item["name"])))
        if row is not None:
            matched.append((row, item))
        else:
            unmatched_new.append((key, item))

    used_old_ids = {row["knowledge_id"] for row, _ in matched}
    unmatched_old = [
        row for row in existing_rows if row["knowledge_id"] not in used_old_ids
    ]

    proposals: list[dict] = []
    # 1) 显式声明的拆分/合并
    explicit_items: list[tuple[str, dict]] = []
    rest_new: list[tuple[str, dict]] = []
    for key, item in unmatched_new:
        if item.get("split_from") or item.get("merged_from"):
            explicit_items.append((key, item))
        else:
            rest_new.append((key, item))

    for key, item in explicit_items:
        old_ids = list(item.get("split_from") or item.get("merged_from") or [])
        kind = "split" if item.get("split_from") else "merge"
        proposals.append(
            {
                "kind": kind,
                "chapter_key": key,
                "new_name": item["name"],
                "old_ids": old_ids,
                "explicit": True,
                "_item": item,
            }
        )

    # 2) 基于内容相似度自动识别拆分/合并/改名
    old_links: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    new_candidates: dict[str, list[object]] = {}
    for key, item in rest_new:
        cands = [
            row
            for row in unmatched_old
            if similarity(_kp_text(item), _kp_text(row)) >= AUTO_SIMILARITY
        ]
        new_candidates[_normalize(item["name"]) + "@" + key] = cands
        if len(cands) == 1:
            old_links[cands[0]["knowledge_id"]].append((key, item))
        elif len(cands) >= 2:
            proposals.append(
                {
                    "kind": "merge",
                    "chapter_key": key,
                    "new_name": item["name"],
                    "old_ids": [c["knowledge_id"] for c in cands],
                    "explicit": False,
                    "_item": item,
                }
            )

    renames: list[tuple[object, dict]] = []
    plain_adds: list[tuple[str, dict]] = []
    for key, item in rest_new:
        cands = new_candidates[_normalize(item["name"]) + "@" + key]
        if len(cands) >= 2:
            continue  # 已进入合并提案
        if len(cands) == 0:
            plain_adds.append((key, item))
            continue
        old_id = cands[0]["knowledge_id"]
        if len(old_links[old_id]) >= 2:
            # 一个旧知识点被拆成多个新知识点
            if not any(
                p["kind"] == "split" and p.get("old_ids") == [old_id] for p in proposals
            ):
                proposals.append(
                    {
                        "kind": "split",
                        "chapter_key": key,
                        "old_ids": [old_id],
                        "new_names": [it["name"] for _, it in old_links[old_id]],
                        "_items": [(k, it) for k, it in old_links[old_id]],
                    }
                )
        else:
            renames.append((cands[0], item))

    proposed_old_ids = {oid for p in proposals for oid in p.get("old_ids", [])}
    deletes = [
        row
        for row in unmatched_old
        if row["knowledge_id"] not in proposed_old_ids
        and row["knowledge_id"] not in {r["knowledge_id"] for r, _ in renames}
    ]

    return {
        "matched": matched,
        "renames": renames,
        "plain_adds": plain_adds,
        "deletes": deletes,
        "proposals": proposals,
    }


def _public_proposals(proposals: list[dict]) -> list[dict]:
    out = []
    for p in proposals:
        item = {k: v for k, v in p.items() if not k.startswith("_")}
        out.append(item)
    return out


def update_source(root: Path, payload: dict) -> tuple[dict, int]:
    course_id = payload.get("course_id")
    if not course_id:
        raise StoreError("缺少 course_id")
    require_course(course_id, root)
    chapters_in = payload.get("chapters") or []
    if not chapters_in:
        raise StoreError("缺少 chapters")
    for idx, ch in enumerate(chapters_in):
        if not ch.get("title"):
            raise StoreError(f"第 {idx + 1} 章缺少标题")

    chapters_norm = normalize_chapters(chapters_in)
    source_in = payload.get("source") or {}
    original_path = source_in.get("original_path")
    if not original_path:
        raise StoreError("缺少 source.original_path")
    src_file = Path(original_path).expanduser()
    if not src_file.is_file():
        raise StoreError(f"找不到原始教材文件：{original_path}")
    new_hash = file_hash(src_file)

    conn = course_conn(root, course_id)
    try:
        source = _find_source(conn, course_id, payload)
        source_id = source["source_id"]
        existing_chapters = conn.execute(
            "SELECT * FROM chapters WHERE source_id = ? AND kind = 'chapter' AND status = 'active'",
            (source_id,),
        ).fetchall()
        existing_keys = {
            _chapter_key(r["number"], r["title"]): r for r in existing_chapters
        }
        new_keys: dict[str, dict] = {}
        for ch in chapters_norm:
            key = _chapter_key(ch.get("number"), ch.get("title"))
            ch["_key"] = key
            ch["_hash"] = content_hash(ch["markdown"])
            new_keys[key] = ch

        added = [new_keys[k] for k in new_keys if k not in existing_keys]
        modified = []
        unchanged = []
        for key, row in existing_keys.items():
            if key not in new_keys:
                continue
            ch = new_keys[key]
            if ch["_hash"] != row["content_hash"] or ch["title"] != row["title"]:
                modified.append(ch)
            else:
                unchanged.append(ch)
        removed = [row for key, row in existing_keys.items() if key not in new_keys]

        chapter_changed = bool(added or modified or removed)
        if new_hash == source["file_hash"] and not chapter_changed:
            return {
                "course_id": course_id,
                "source_id": source_id,
                "changed": False,
                "update_batch_id": None,
                "summary": {
                    "chapters": {"added": [], "modified": [], "removed": []},
                    "knowledge_points": {"added": [], "modified": [], "deleted": []},
                },
                "message": "教材内容未变化，未生成更新批次",
            }, 0

        confidence_report = quality_report(
            chapters_norm,
            payload.get("conversion"),
            source_in.get("confidence"),
        )
        if confidence_report["overall_confidence"] == "low":
            return {
                "paused": True,
                "confidence": "low",
                "quality_report": confidence_report,
                "prompt": "本次更新解析置信度低，已暂停。请核对原教材后再继续。",
            }, 3

        # ---- 知识点对齐（只针对本章节来源的既有知识点）
        chapter_key_by_id = {}
        for row in existing_chapters:
            chapter_key_by_id[row["chapter_id"]] = _chapter_key(row["number"], row["title"])
        existing_kp_rows = conn.execute(
            "SELECT * FROM knowledge_points WHERE course_id = ? AND status = 'active' "
            "AND chapter_id IN (SELECT chapter_id FROM chapters WHERE source_id = ?)",
            (course_id, source_id),
        ).fetchall()

        kp_items = payload.get("knowledge_points") or []
        new_items: list[tuple[str, dict]] = []
        for item in kp_items:
            key = None
            if item.get("chapter_number") is not None:
                key = _chapter_key(item.get("chapter_number"), item.get("chapter_title"))
            elif item.get("chapter_id"):
                key = chapter_key_by_id.get(item["chapter_id"])
            if key is None:
                raise StoreError(
                    f"知识点「{item.get('name')}」缺少可识别的章节（chapter_number 或 chapter_id）"
                )
            if key not in new_keys and key not in existing_keys:
                raise StoreError(f"知识点「{item.get('name')}」指向未知章节：{key}")
            new_items.append((key, item))

        plan = _plan_knowledge_changes(existing_kp_rows, chapter_key_by_id, new_items)
        proposals = plan["proposals"]

        summary_preview = {
            "chapters": {
                "added": [{"number": c.get("number"), "title": c["title"]} for c in added],
                "modified": [{"number": c.get("number"), "title": c["title"]} for c in modified],
                "removed": [{"number": r["number"], "title": r["title"]} for r in removed],
            },
            "knowledge_points": {
                "added": [
                    {"name": it["name"], "kind": "new"} for _, it in plan["plain_adds"]
                ],
                "modified": [
                    {"name": it["name"], "knowledge_id": row["knowledge_id"]}
                    for row, it in plan["matched"] + plan["renames"]
                ],
                "deleted": [
                    {"name": r["name"], "knowledge_id": r["knowledge_id"]}
                    for r in plan["deletes"]
                ],
            },
        }

        confirmed = bool(payload.get("confirmed"))
        if proposals and not confirmed:
            return {
                "course_id": course_id,
                "source_id": source_id,
                "changed": chapter_changed,
                "needs_confirmation": True,
                "proposals": _public_proposals(proposals),
                "summary": summary_preview,
                "update_batch_id": None,
                "prompt": "检测到知识点的拆分/合并或匹配不唯一，请确认后再执行更新。",
            }, 3

        if payload.get("dry_run"):
            return {
                "course_id": course_id,
                "source_id": source_id,
                "dry_run": True,
                "changed": True,
                "needs_confirmation": bool(proposals),
                "proposals": _public_proposals(proposals),
                "summary": summary_preview,
            }, 0

        # ---- 与应用写入
        before_state = _snapshot(conn, course_id)
        cdir = course_dir(root, course_id)
        markdown_dir = cdir / "markdown"
        markdown_dir.mkdir(parents=True, exist_ok=True)

        batch_id = next_seq(conn, "update_batches", "update_batch_id", "UB", 3)

        # 归档新版本原文件，历史版本不覆盖
        original_dir = cdir / "sources" / "original"
        original_dir.mkdir(parents=True, exist_ok=True)
        filename = source_in.get("filename") or source["filename"]
        dest = original_dir / filename
        if dest.exists() and file_hash(dest) != new_hash:
            stem, suffix = dest.stem, dest.suffix
            idx = 2
            while (original_dir / f"{stem}.v{idx}{suffix}").exists():
                idx += 1
            dest = original_dir / f"{stem}.v{idx}{suffix}"
        shutil.copyfile(src_file, dest)
        rel_original = f"sources/original/{dest.name}"

        # 章节
        chapter_id_by_key: dict[str, str] = {}
        position = 0
        for key, row in existing_keys.items():
            if key in new_keys and key not in {c["_key"] for c in modified} and key not in {c["_key"] for c in removed}:
                chapter_id_by_key[key] = row["chapter_id"]
        position = len(chapter_id_by_key)

        for ch in modified:
            row = existing_keys[ch["_key"]]
            md_path = markdown_dir / Path(row["markdown_path"]).name
            md_path.parent.mkdir(parents=True, exist_ok=True)
            md_path.write_text(ch["markdown"], encoding="utf-8")
            conn.execute(
                """UPDATE chapters SET title = ?, content_hash = ?, inferred = ?,
                     markdown_path = ? WHERE chapter_id = ?""",
                (
                    ch["title"],
                    ch["_hash"],
                    1 if ch.get("inferred") else 0,
                    row["markdown_path"],
                    row["chapter_id"],
                ),
            )
            chapter_id_by_key[ch["_key"]] = row["chapter_id"]

        for ch in added:
            idx = len(chapter_id_by_key)
            md_name = _chapter_filename(idx, ch)
            md_path = markdown_dir / md_name
            md_path.write_text(ch["markdown"], encoding="utf-8")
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
                    f"markdown/{md_name}",
                    ch["_hash"],
                    1 if ch.get("inferred") else 0,
                    position,
                ),
            )
            position += 1
            chapter_id_by_key[ch["_key"]] = chapter_id

        for ch in unchanged:
            row = existing_keys[ch["_key"]]
            chapter_id_by_key[ch["_key"]] = row["chapter_id"]

        for row in removed:
            conn.execute(
                "UPDATE chapters SET status = 'removed' WHERE chapter_id = ?",
                (row["chapter_id"],),
            )

        # 知识点
        added_summary: list[dict] = []
        modified_summary: list[dict] = [
            {"name": it["name"], "knowledge_id": row["knowledge_id"]}
            for row, it in plan["matched"]
        ]

        def write_kp(row_id: str, item: dict, chapter_key: str, extra_fields: dict | None = None):
            chapter_id = chapter_id_by_key.get(chapter_key)
            if chapter_id is None:
                raise StoreError(f"找不到章节：{chapter_key}")
            item = dict(item)
            item["chapter_id"] = chapter_id
            item.pop("chapter_number", None)
            item["source_id"] = source_id
            reason, fields = _validate(item, conn)
            if reason:
                raise StoreError(f"知识点「{item.get('name')}」无法入库：{reason}")
            if row_id is None:
                row_id = item.get("knowledge_id") or knowledge_id_for(
                    course_id,
                    str(chapter_key),
                    fields["name"],
                )
            extra = extra_fields or {}
            exists = conn.execute(
                "SELECT 1 FROM knowledge_points WHERE knowledge_id = ?", (row_id,)
            ).fetchone()
            ts = now()
            if exists:
                conn.execute(
                    """UPDATE knowledge_points SET name = ?, description = ?, key_concepts = ?,
                         examples = ?, importance = ?, markdown_path = ?, markdown_anchor = ?,
                         extraction_confidence = ?, inferred = ?, section_id = ?,
                         split_from = COALESCE(?, split_from),
                         merged_from = COALESCE(?, merged_from), updated_at = ?
                       WHERE knowledge_id = ?""",
                    (
                        fields["name"],
                        fields["description"],
                        fields["key_concepts"],
                        fields["examples"],
                        fields["importance"],
                        fields["markdown_path"],
                        fields["markdown_anchor"],
                        fields["extraction_confidence"],
                        fields["inferred"],
                        fields["section_id"],
                        extra.get("split_from"),
                        extra.get("merged_from"),
                        ts,
                        row_id,
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO knowledge_points
                       (knowledge_id, course_id, source_id, chapter_id, section_id, name,
                        description, key_concepts, examples, importance, markdown_path,
                        markdown_anchor, extraction_confidence, inferred, status,
                        split_from, merged_from, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active',
                               ?, ?, ?, ?)""",
                    (
                        row_id,
                        course_id,
                        source_id,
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
                        json.dumps(extra.get("split_from") or [], ensure_ascii=False),
                        json.dumps(extra.get("merged_from") or [], ensure_ascii=False),
                        ts,
                        ts,
                    ),
                )
            return row_id

        def add_relations(new_id: str, old_ids: list[str], relation_type: str):
            for old_id in old_ids:
                conn.execute(
                    """INSERT INTO knowledge_relations
                       (relation_id, course_id, from_knowledge_id, to_knowledge_id,
                        relation_type, source, confidence, created_at)
                       VALUES (?, ?, ?, ?, ?, 'll-parse', ?, ?)""",
                    (
                        next_seq(conn, "knowledge_relations", "relation_id", "REL", 4),
                        course_id,
                        new_id,
                        old_id,
                        relation_type,
                        None,
                        now(),
                    ),
                )

        for row, item in plan["matched"]:
            write_kp(row["knowledge_id"], item, _chapter_key_for_item(item, chapter_id_by_key, existing_keys))
            modified_summary.append({"name": item["name"], "knowledge_id": row["knowledge_id"]})

        for old_row, item in plan["renames"]:
            key = _chapter_key_for_item(item, chapter_id_by_key, existing_keys)
            write_kp(old_row["knowledge_id"], item, key)
            modified_summary.append({"name": item["name"], "knowledge_id": old_row["knowledge_id"]})

        for key, item in plan["plain_adds"]:
            new_id = write_kp(None, item, key)
            added_summary.append({"name": item["name"], "knowledge_id": new_id, "kind": "new"})

        for proposal in proposals:
            kind = proposal["kind"]
            if kind == "split":
                if "_items" in proposal:
                    items = proposal["_items"]
                else:
                    items = [(proposal["chapter_key"], proposal["_item"])]
                old_ids = proposal["old_ids"]
                for key, item in items:
                    new_id = write_kp(
                        None,
                        item,
                        key,
                        {"split_from": old_ids},
                    )
                    add_relations(new_id, old_ids, "split_from")
                    added_summary.append(
                        {"name": item["name"], "knowledge_id": new_id, "kind": "split"}
                    )
                for old_id in old_ids:
                    conn.execute(
                        "UPDATE knowledge_points SET status = 'deleted', updated_at = ? WHERE knowledge_id = ?",
                        (now(), old_id),
                    )
            else:  # merge
                old_ids = proposal["old_ids"]
                item = proposal["_item"]
                new_id = write_kp(
                    None,
                    item,
                    proposal["chapter_key"],
                    {"merged_from": old_ids},
                )
                add_relations(new_id, old_ids, "merged_from")
                added_summary.append(
                    {"name": item["name"], "knowledge_id": new_id, "kind": "merge"}
                )
                for old_id in old_ids:
                    conn.execute(
                        "UPDATE knowledge_points SET status = 'deleted', updated_at = ? WHERE knowledge_id = ?",
                        (now(), old_id),
                    )

        deleted_summary = []
        for row in plan["deletes"]:
            conn.execute(
                "UPDATE knowledge_points SET status = 'deleted', updated_at = ? WHERE knowledge_id = ?",
                (now(), row["knowledge_id"]),
            )
            deleted_summary.append(
                {"name": row["name"], "knowledge_id": row["knowledge_id"]}
            )

        summary = {
            "chapters": summary_preview["chapters"],
            "knowledge_points": {
                "added": added_summary,
                "modified": modified_summary,
                "deleted": deleted_summary,
            },
        }
        summary["counts"] = {
            "chapters_added": len(summary["chapters"]["added"]),
            "chapters_modified": len(summary["chapters"]["modified"]),
            "chapters_removed": len(summary["chapters"]["removed"]),
            "knowledge_points_added": len(added_summary),
            "knowledge_points_modified": len(modified_summary),
            "knowledge_points_deleted": len(deleted_summary),
        }

        confidence = confidence_report["overall_confidence"]
        parse_status = "parsed" if confidence == "high" else "parsed_with_warnings"
        conn.execute(
            """UPDATE sources SET path = ?, file_hash = ?, parse_status = ?, parse_confidence = ?,
                 update_batch_id = ? WHERE source_id = ?""",
            (
                rel_original,
                new_hash,
                parse_status,
                confidence,
                batch_id,
                source_id,
            ),
        )
        after_state = _snapshot(conn, course_id)
        conn.execute(
            """INSERT INTO update_batches
               (update_batch_id, course_id, source_id, summary, before_state, after_state, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                batch_id,
                course_id,
                source_id,
                json.dumps(summary, ensure_ascii=False),
                json.dumps(before_state, ensure_ascii=False),
                json.dumps(after_state, ensure_ascii=False),
                now(),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    meta = read_course_meta(root, course_id)
    meta["data_version"] = int(meta.get("data_version", 1)) + 1
    write_course_meta(root, course_id, meta)

    return {
        "course_id": course_id,
        "source_id": source_id,
        "changed": True,
        "needs_confirmation": False,
        "update_batch_id": batch_id,
        "confidence": confidence,
        "summary": summary,
        "quality_report": confidence_report,
    }, 0


def _chapter_key_for_item(item: dict, chapter_id_by_key: dict, existing_keys: dict) -> str:
    if item.get("chapter_number") is not None:
        return _chapter_key(item.get("chapter_number"), item.get("chapter_title"))
    if item.get("chapter_id"):
        for key, row in existing_keys.items():
            if row["chapter_id"] == item["chapter_id"]:
                return key
    raise StoreError(f"知识点「{item.get('name')}」缺少可识别的章节")
