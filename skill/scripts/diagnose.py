"""学习掌握程度诊断：四级掌握状态、证据规则、章节汇总与诊断记录。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from store import (  # type: ignore
    DEFAULT_CONFIG,
    StoreError,
    course_conn,
    next_seq,
    now,
    read_course_meta,
    require_course,
)


def _loads(value, default):
    if not value:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default


def _merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def mastery_rules(root: Path, course_id: str) -> dict:
    meta = read_course_meta(root, course_id)
    return _merge(DEFAULT_CONFIG["mastery"], meta.get("config", {}).get("mastery", {}))


def evaluate_mastery(evidence: list[dict], rules: dict | None = None) -> str:
    """根据答题证据判定单个知识点的掌握状态。

    evidence 项包含：question_id、difficulty、correct、grading_status。
    """
    rules = rules or DEFAULT_CONFIG["mastery"]
    effective = set(rules.get("effective_statuses", ["graded"]))
    filtered = [e for e in evidence if e.get("grading_status") in effective]

    if rules.get("latest_attempt_only", True):
        latest: dict[str, dict] = {}
        for item in filtered:
            key = item["question_id"]
            order = item.get("order") or 0
            if key not in latest or order >= (latest[key].get("order") or 0):
                latest[key] = item
        filtered = list(latest.values())

    correct_by_difficulty = Counter(
        e["difficulty"] for e in filtered if e.get("correct")
    )
    levels = rules.get("levels", {})

    def satisfies(requirement: dict | None) -> bool:
        if not requirement:
            return False
        return all(
            correct_by_difficulty.get(difficulty, 0) >= int(needed)
            for difficulty, needed in requirement.items()
        )

    if satisfies(levels.get("mastered")):
        return "mastered"
    if satisfies(levels.get("basic")):
        return "basic"
    if len(filtered) >= int(rules.get("weak_min_evidence", 1)):
        return "weak"
    return "unassessed"


def _chapter_status(statuses: list[str]) -> str:
    if not statuses or all(s == "unassessed" for s in statuses):
        return "unassessed"
    if any(s == "weak" for s in statuses):
        return "weak"
    if any(s in ("unassessed", "basic") for s in statuses):
        return "basic"
    return "mastered"


STATUS_LABELS = {
    "mastered": "已掌握",
    "basic": "基本掌握",
    "weak": "掌握不足",
    "unassessed": "未评估",
}


def render_report(result: dict) -> str:
    """生成固定格式的 Markdown 诊断报告。"""
    knowledge_points = result.get("knowledge_points") or []
    chapters = result.get("chapters") or []
    counts = {key: 0 for key in STATUS_LABELS}
    for kp in knowledge_points:
        if kp["status"] in counts:
            counts[kp["status"]] += 1
    lines = [
        "## 诊断结果",
        "",
        f"- 课程：{result.get('course_id')}",
        f"- 作答批次：{result.get('paper_attempt_id') or '全部历史'}",
        f"- 诊断编号：{result.get('diagnosis_id')}",
        f"- 诊断时间：{result.get('evaluated_at')}",
        (
            f"- 总体统计：共 {len(knowledge_points)} 个知识点，"
            f"已掌握 {counts['mastered']}，基本掌握 {counts['basic']}，"
            f"掌握不足 {counts['weak']}，未评估 {counts['unassessed']}"
        ),
        "",
        "### 章节掌握情况",
        "",
        "| 章节 | 状态 | 已掌握 | 基本掌握 | 掌握不足 | 未评估 | 合计 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    if chapters:
        for ch in chapters:
            c = ch.get("counts") or {}
            title = f"{ch.get('number') or ''} {ch.get('title') or ''}".strip() or ch.get("chapter_id")
            lines.append(
                f"| {title} | {STATUS_LABELS.get(ch['status'], ch['status'])} | "
                f"{c.get('mastered', 0)} | {c.get('basic', 0)} | {c.get('weak', 0)} | "
                f"{c.get('unassessed', 0)} | {c.get('total', 0)} |"
            )
    else:
        lines.append("| （暂无章节） | - | - | - | - | - | - |")
    lines += [
        "",
        "### 知识点掌握情况",
        "",
        "| 知识点 | 所属章节 | 状态 | 有效证据数 |",
        "| --- | --- | --- | --- |",
    ]
    if knowledge_points:
        for kp in knowledge_points:
            lines.append(
                f"| {kp.get('name')} | {kp.get('chapter_title') or kp.get('chapter_id') or '-'} | "
                f"{STATUS_LABELS.get(kp['status'], kp['status'])} | {len(kp.get('evidence') or [])} |"
            )
    else:
        lines.append("| （暂无知识点） | - | - | - |")
    lines += ["", "### 重点复习（掌握不足）", ""]
    weak = result.get("weak_knowledge_points") or []
    if weak:
        lines += [
            "| 知识点 | 所属章节 | 教材位置 | 建议 |",
            "| --- | --- | --- | --- |",
        ]
        for item in weak:
            location = item.get("markdown_path") or "-"
            if item.get("markdown_anchor"):
                location = f"{location}（{item['markdown_anchor']}）"
            lines.append(
                f"| {item.get('name')} | {item.get('chapter_title') or item.get('chapter_id') or '-'} | "
                f"{location} | {item.get('suggestion') or '-'} |"
            )
    else:
        lines.append("无")
    lines += ["", "### 尚未评估", ""]
    unassessed = result.get("unassessed_knowledge_points") or []
    if unassessed:
        for item in unassessed:
            lines.append(
                f"- {item.get('chapter_title') or item.get('chapter_id') or '-'} / "
                f"{item.get('name')}：尚无有效答题证据"
            )
    else:
        lines.append("无")
    return "\n".join(lines)


def run_diagnosis(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    if not course_id:
        raise StoreError("缺少 course_id")
    require_course(course_id, root)
    paper_attempt_id = payload.get("paper_attempt_id")
    rules = mastery_rules(root, course_id)

    conn = course_conn(root, course_id)
    try:
        if paper_attempt_id:
            pa = conn.execute(
                "SELECT 1 FROM paper_attempts WHERE paper_attempt_id = ? AND course_id = ?",
                (paper_attempt_id, course_id),
            ).fetchone()
            if pa is None:
                raise StoreError(f"找不到作答批次：{paper_attempt_id}")

        kp_rows = conn.execute(
            """SELECT k.*, c.number AS chapter_number, c.title AS chapter_title
               FROM knowledge_points k LEFT JOIN chapters c ON c.chapter_id = k.chapter_id
               WHERE k.course_id = ? AND k.status = 'active'
               ORDER BY k.knowledge_id""",
            (course_id,),
        ).fetchall()
        chapter_rows = conn.execute(
            "SELECT chapter_id, number, title FROM chapters WHERE course_id = ? AND kind = 'chapter' "
            "AND status = 'active' ORDER BY position",
            (course_id,),
        ).fetchall()

        attempt_rows = conn.execute(
            """SELECT a.attempt_id, a.question_id, a.grading_status, a.is_correct,
                      q.difficulty, q.knowledge_point_ids, q.primary_knowledge_point_id
               FROM attempts a JOIN questions q ON q.question_id = a.question_id
               WHERE a.course_id = ? AND a.is_latest = 1
               ORDER BY a.attempt_id""",
            (course_id,),
        ).fetchall()

        evidence_by_kp: dict[str, list[dict]] = {row["knowledge_id"]: [] for row in kp_rows}
        composite_primary_only = rules.get("composite_primary_only", True)
        for idx, row in enumerate(attempt_rows):
            kp_ids = _loads(row["knowledge_point_ids"], [])
            primary = row["primary_knowledge_point_id"] or (kp_ids[0] if len(kp_ids) == 1 else None)
            if len(kp_ids) > 1 and composite_primary_only:
                targets = [primary] if primary else []
            else:
                targets = [primary] if primary else kp_ids
            item = {
                "attempt_id": row["attempt_id"],
                "question_id": row["question_id"],
                "difficulty": row["difficulty"],
                "correct": bool(row["is_correct"]),
                "grading_status": row["grading_status"],
                "order": idx,
            }
            for kid in targets:
                if kid in evidence_by_kp:
                    evidence_by_kp[kid].append(item)

        knowledge_points = []
        counts_by_chapter: dict[str, Counter] = {c["chapter_id"]: Counter() for c in chapter_rows}
        weak_list = []
        unassessed_list = []
        kp_by_chapter: dict[str, list[str]] = {c["chapter_id"]: [] for c in chapter_rows}

        for row in kp_rows:
            kid = row["knowledge_id"]
            evidence = evidence_by_kp.get(kid, [])
            status = evaluate_mastery(evidence, rules)
            effective_ids = {
                e["attempt_id"]
                for e in evidence
                if e["grading_status"] in set(rules.get("effective_statuses", ["graded"]))
            }
            item = {
                "knowledge_id": kid,
                "name": row["name"],
                "chapter_id": row["chapter_id"],
                "chapter_title": row["chapter_title"],
                "status": status,
                "evidence": [
                    {
                        "attempt_id": e["attempt_id"],
                        "question_id": e["question_id"],
                        "difficulty": e["difficulty"],
                        "correct": e["correct"],
                        "grading_status": e["grading_status"],
                    }
                    for e in evidence
                    if e["attempt_id"] in effective_ids
                ],
            }
            knowledge_points.append(item)
            ch_id = row["chapter_id"]
            if ch_id in counts_by_chapter:
                counts_by_chapter[ch_id][status] += 1
                kp_by_chapter[ch_id].append(status)
            location = {
                "knowledge_id": kid,
                "name": row["name"],
                "status": status,
                "chapter_id": ch_id,
                "chapter_title": row["chapter_title"],
                "markdown_path": row["markdown_path"],
                "markdown_anchor": row["markdown_anchor"],
                "suggestion": (
                    f"重新学习教材《{row['chapter_title'] or ''}》中「{row['name']}」的内容"
                    + (f"（{row['markdown_path']}）" if row["markdown_path"] else "")
                    + "，并完成针对性练习。"
                    if status == "weak"
                    else "尚无有效答题证据，建议先学习对应教材内容并完成练习。"
                ),
            }
            if status == "weak":
                weak_list.append(location)
            elif status == "unassessed":
                unassessed_list.append(location)

        chapters = []
        for row in chapter_rows:
            cid = row["chapter_id"]
            counts = counts_by_chapter[cid]
            total = sum(counts.values())
            chapters.append(
                {
                    "chapter_id": cid,
                    "number": row["number"],
                    "title": row["title"],
                    "status": _chapter_status(kp_by_chapter[cid]),
                    "counts": {
                        "mastered": counts.get("mastered", 0),
                        "basic": counts.get("basic", 0),
                        "weak": counts.get("weak", 0),
                        "unassessed": counts.get("unassessed", 0),
                        "total": total,
                    },
                }
            )

        result = {
            "course_id": course_id,
            "paper_attempt_id": paper_attempt_id,
            "knowledge_points": knowledge_points,
            "chapters": chapters,
            "weak_knowledge_points": weak_list,
            "unassessed_knowledge_points": unassessed_list,
        }
        ts = now()
        existing_diag = conn.execute(
            "SELECT diagnosis_id, result, created_at FROM diagnoses WHERE course_id = ? "
            "AND paper_attempt_id IS ? ORDER BY diagnosis_id DESC LIMIT 1",
            (course_id, paper_attempt_id),
        ).fetchone()
        reusable_id = None
        if existing_diag is not None:
            previous_result = _loads(existing_diag["result"], {})
            previous_result.pop("diagnosis_id", None)
            previous_result.pop("evaluated_at", None)
            if previous_result == result:
                reusable_id = existing_diag["diagnosis_id"]
                ts = existing_diag["created_at"] or ts
        diagnosis_id = reusable_id or next_seq(conn, "diagnoses", "diagnosis_id", "D", 4)
        for item in knowledge_points:
            conn.execute(
                """INSERT INTO mastery (course_id, knowledge_id, status, evidence, evaluated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(course_id, knowledge_id) DO UPDATE SET
                     status = excluded.status, evidence = excluded.evidence,
                     evaluated_at = excluded.evaluated_at""",
                (
                    course_id,
                    item["knowledge_id"],
                    item["status"],
                    json.dumps(item["evidence"], ensure_ascii=False),
                    ts,
                ),
            )
        if reusable_id is None:
            conn.execute(
                """INSERT INTO diagnoses (diagnosis_id, course_id, paper_attempt_id, result, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    diagnosis_id,
                    course_id,
                    paper_attempt_id,
                    json.dumps(result, ensure_ascii=False),
                    ts,
                ),
            )
        conn.commit()
    finally:
        conn.close()

    result["diagnosis_id"] = diagnosis_id
    result["evaluated_at"] = ts
    result["report_markdown"] = render_report(result)
    return result


def show_mastery(root: Path, course_id: str, knowledge_id: str | None = None) -> dict:
    require_course(course_id, root)
    conn = course_conn(root, course_id)
    try:
        sql = "SELECT * FROM mastery WHERE course_id = ?"
        params = [course_id]
        if knowledge_id:
            sql += " AND knowledge_id = ?"
            params.append(knowledge_id)
        sql += " ORDER BY knowledge_id"
        rows = conn.execute(sql, params).fetchall()
        return {
            "course_id": course_id,
            "mastery": [
                {
                    "knowledge_id": r["knowledge_id"],
                    "status": r["status"],
                    "evidence": _loads(r["evidence"], []),
                    "evaluated_at": r["evaluated_at"],
                }
                for r in rows
            ],
        }
    finally:
        conn.close()
