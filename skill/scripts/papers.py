"""试卷生成与展示：出题范围校验、参数默认值、题目入库、试卷/答案分离视图与导出。"""
from __future__ import annotations

import json
from pathlib import Path

from store import (  # type: ignore
    StoreError,
    course_conn,
    course_dir,
    next_seq,
    now,
    require_course,
)

QUESTION_TYPES = (
    "single_choice",
    "multiple_choice",
    "true_false",
    "fill_blank",
    "short_answer",
    "calculation",
)
SUBJECTIVE_TYPES = ("short_answer", "calculation")
DIFFICULTIES = ("easy", "medium", "hard")
MODES = ("comprehensive", "special", "variant")
COVERAGES = ("even", "focus", "specified")

DEFAULT_DIFFICULTY = "medium"
DEFAULT_COVERAGE = "even"
DEFAULT_MODE = "comprehensive"
DEFAULT_COUNT_FALLBACK = 10

TYPE_LABELS = {
    "single_choice": "单项选择题",
    "multiple_choice": "多项选择题",
    "true_false": "判断题",
    "fill_blank": "填空题",
    "short_answer": "简答题",
    "calculation": "计算题",
}
DIFFICULTY_LABELS = {"easy": "简单", "medium": "中等", "hard": "困难"}
CHINESE_NUMERALS = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十")


def _loads(value, default):
    if not value:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default


def _dumps(value, default=None) -> str:
    if value is None:
        return json.dumps(default, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False)


def _validate_scope(conn, course_id: str, scope: dict, knowledge_ids: set[str]) -> dict:
    if not isinstance(scope, dict) or not scope.get("type") or not scope.get("ids"):
        raise StoreError("缺少出题范围（scope.type 与 scope.ids）")
    stype = scope["type"]
    ids = scope["ids"]
    if stype == "course":
        return scope
    if stype == "chapter":
        for cid in ids:
            row = conn.execute(
                "SELECT 1 FROM chapters WHERE chapter_id = ? AND course_id = ? AND status = 'active'",
                (cid, course_id),
            ).fetchone()
            if row is None:
                raise StoreError(f"出题范围中的章节不存在：{cid}")
        return scope
    if stype == "section":
        for sid in ids:
            row = conn.execute(
                "SELECT 1 FROM chapters WHERE chapter_id = ? AND course_id = ? AND kind = 'section'",
                (sid, course_id),
            ).fetchone()
            if row is None:
                raise StoreError(f"出题范围中的小节不存在：{sid}")
        return scope
    if stype in ("knowledge_points", "knowledge_point"):
        for kid in ids:
            if kid not in knowledge_ids:
                raise StoreError(f"出题范围中的知识点不存在：{kid}")
        return scope
    raise StoreError(f"不支持的出题范围类型：{stype}")


def _apply_params(params: dict, questions: list[dict]) -> tuple[dict, list[str]]:
    params = dict(params or {})
    defaults_applied: list[str] = []
    if "count" not in params:
        params["count"] = len(questions) or DEFAULT_COUNT_FALLBACK
        defaults_applied.append("count")
    if "question_types" not in params:
        params["question_types"] = list(QUESTION_TYPES)
        defaults_applied.append("question_types")
    if "difficulty" not in params:
        params["difficulty"] = DEFAULT_DIFFICULTY
        defaults_applied.append("difficulty")
    if "coverage" not in params:
        params["coverage"] = DEFAULT_COVERAGE
        defaults_applied.append("coverage")
    if "mode" not in params:
        params["mode"] = DEFAULT_MODE
        defaults_applied.append("mode")

    if params["difficulty"] not in DIFFICULTIES:
        raise StoreError(f"不支持的难度：{params['difficulty']}")
    if params["coverage"] not in COVERAGES:
        raise StoreError(f"不支持的知识点覆盖方式：{params['coverage']}")
    if params["mode"] not in MODES:
        raise StoreError(f"不支持的考试模式：{params['mode']}")
    unknown_types = [t for t in params["question_types"] if t not in QUESTION_TYPES]
    if unknown_types:
        raise StoreError(f"不支持的题型：{', '.join(unknown_types)}")
    if not isinstance(params["count"], int) or params["count"] <= 0:
        raise StoreError("题目数量必须是正整数")
    return params, defaults_applied


TYPE_PREFIX_PATTERNS = {
    "true_false": ("判断题", "判断"),
    "fill_blank": ("填空题", "填空"),
}


def _strip_type_prefix(qtype: str, content: str) -> str:
    """去掉题干开头多余的题型前缀，如“判断：”“填空：”。"""
    prefixes = TYPE_PREFIX_PATTERNS.get(qtype)
    if not prefixes:
        return content
    text = content.lstrip()
    for prefix in prefixes:
        for sep in ("：", ":"):
            token = f"{prefix}{sep}"
            if text.startswith(token):
                return text[len(token):].lstrip()
    return content


def _validate_question(conn, course_id: str, question: dict, index: int, knowledge_ids: set[str]) -> dict:
    label = f"第 {index + 1} 题"
    qtype = question.get("question_type")
    if qtype not in QUESTION_TYPES:
        raise StoreError(f"{label}题型不受支持：{qtype}")
    content = _strip_type_prefix(qtype, (question.get("question_content") or "").strip())
    if not content:
        raise StoreError(f"{label}缺少题目内容")
    difficulty = question.get("difficulty")
    if difficulty not in DIFFICULTIES:
        raise StoreError(f"{label}缺少有效难度（easy/medium/hard）")
    kp_ids = list(question.get("knowledge_point_ids") or [])
    if not kp_ids:
        raise StoreError(f"{label}必须关联知识点（knowledge_point_ids）")
    for kid in kp_ids:
        if kid not in knowledge_ids:
            raise StoreError(f"{label}关联的知识点不存在：{kid}")
    primary = question.get("primary_knowledge_point_id")
    if len(kp_ids) == 1:
        primary = primary or kp_ids[0]
        if primary != kp_ids[0]:
            raise StoreError(f"{label}主要知识点必须是其关联知识点之一")
    else:
        if not primary:
            raise StoreError(f"{label}是综合题，必须指定主要考查知识点（primary_knowledge_point_id）")
        if primary not in kp_ids:
            raise StoreError(f"{label}主要知识点必须是其关联知识点之一")

    if (question.get("answer") is None) or str(question.get("answer")).strip() == "":
        raise StoreError(f"{label}缺少标准答案")
    if qtype in SUBJECTIVE_TYPES and not (question.get("grading_rubric") or "").strip():
        raise StoreError(f"{label}是主观题，必须提供答对/答错判定要点（grading_rubric）")
    refs = question.get("source_references") or []
    if not refs:
        raise StoreError(f"{label}缺少教材出处（source_references），题目必须可追溯到教材")
    options = question.get("options")
    if qtype in ("single_choice", "multiple_choice") and not options:
        raise StoreError(f"{label}是选择题，必须提供选项（options）")

    return {
        "question_type": qtype,
        "question_content": content,
        "options": options,
        "knowledge_point_ids": kp_ids,
        "primary_knowledge_point_id": primary,
        "difficulty": difficulty,
        "answer": question.get("answer"),
        "explanation": question.get("explanation") or "",
        "grading_rubric": question.get("grading_rubric") or "",
        "source_references": refs,
    }


def _question_row(row, include_answers: bool) -> dict:
    item = {
        "question_id": row["question_id"],
        "question_type": row["question_type"],
        "question_content": row["question_content"],
        "options": _loads(row["options"], None),
        "knowledge_point_ids": _loads(row["knowledge_point_ids"], []),
        "primary_knowledge_point_id": row["primary_knowledge_point_id"],
        "difficulty": row["difficulty"],
        "source_references": _loads(row["source_references"], []),
        "position": row["position"],
    }
    if include_answers:
        item["answer"] = row["answer"]
        item["explanation"] = row["explanation"]
        item["grading_rubric"] = row["grading_rubric"]
    return item


def _active_knowledge_ids(conn, course_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT knowledge_id FROM knowledge_points WHERE course_id = ? AND status = 'active'",
        (course_id,),
    ).fetchall()
    return {r["knowledge_id"] for r in rows}


def create_paper(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    if not course_id:
        raise StoreError("缺少 course_id")
    require_course(course_id, root)
    questions_in = payload.get("questions")
    if not isinstance(questions_in, list) or not questions_in:
        raise StoreError("缺少题目列表（questions）")

    params, defaults_applied = _apply_params(payload.get("params") or {}, questions_in)
    scope = payload.get("scope") or {"type": "course", "ids": [course_id]}
    mode = payload.get("mode") or params["mode"]
    if mode not in MODES:
        raise StoreError(f"不支持的考试模式：{mode}")
    params["mode"] = mode

    conn = course_conn(root, course_id)
    try:
        knowledge_ids = _active_knowledge_ids(conn, course_id)
        _validate_scope(conn, course_id, scope, knowledge_ids)
        validated = [
            _validate_question(conn, course_id, q, idx, knowledge_ids)
            for idx, q in enumerate(questions_in)
        ]
        paper_id = next_seq(conn, "papers", "paper_id", "P", 4)
        conn.execute(
            """INSERT INTO papers (paper_id, course_id, title, params, mode, scope, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                paper_id,
                course_id,
                payload.get("title") or "",
                _dumps(params),
                mode,
                _dumps(scope),
                now(),
            ),
        )
        for idx, q in enumerate(validated):
            question_id = next_seq(conn, "questions", "question_id", "Q", 4)
            conn.execute(
                """INSERT INTO questions
                   (question_id, paper_id, course_id, question_type, question_content, options,
                    knowledge_point_ids, primary_knowledge_point_id, difficulty,
                    answer, explanation, grading_rubric, source_references, position)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    question_id,
                    paper_id,
                    course_id,
                    q["question_type"],
                    q["question_content"],
                    _dumps(q["options"], None),
                    _dumps(q["knowledge_point_ids"], []),
                    q["primary_knowledge_point_id"],
                    q["difficulty"],
                    json.dumps(q["answer"], ensure_ascii=False)
                    if not isinstance(q["answer"], str)
                    else q["answer"],
                    q["explanation"],
                    q["grading_rubric"],
                    _dumps(q["source_references"], []),
                    idx,
                ),
            )
        conn.commit()
        paper = _load_paper(conn, course_id, paper_id)
        questions = _load_questions(conn, paper_id, include_answers=True)
    finally:
        conn.close()

    exported = export_paper(root, course_id, paper_id)

    return {
        "paper_id": paper_id,
        "course_id": course_id,
        "paper": paper,
        "questions": questions,
        "defaults_applied": defaults_applied,
        "paper_markdown_path": exported["paper_markdown_path"],
        "answers_markdown_path": exported["answers_markdown_path"],
    }


def _load_paper(conn, course_id: str, paper_id: str) -> dict:
    row = conn.execute(
        "SELECT * FROM papers WHERE paper_id = ? AND course_id = ?", (paper_id, course_id)
    ).fetchone()
    if row is None:
        raise StoreError(f"找不到试卷：{paper_id}")
    totals = conn.execute(
        "SELECT COUNT(*) AS n FROM questions WHERE paper_id = ?",
        (paper_id,),
    ).fetchone()
    return {
        "paper_id": row["paper_id"],
        "course_id": row["course_id"],
        "title": row["title"],
        "params": _loads(row["params"], {}),
        "mode": row["mode"],
        "scope": _loads(row["scope"], None),
        "created_at": row["created_at"],
        "question_count": totals["n"],
    }


def _load_questions(conn, paper_id: str, include_answers: bool) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM questions WHERE paper_id = ? ORDER BY position", (paper_id,)
    ).fetchall()
    return [_question_row(r, include_answers) for r in rows]


def show_paper(root: Path, course_id: str, paper_id: str, include_answers: bool = False) -> dict:
    require_course(course_id, root)
    conn = course_conn(root, course_id)
    try:
        paper = _load_paper(conn, course_id, paper_id)
        questions = _load_questions(conn, paper_id, include_answers)
    finally:
        conn.close()
    out = {"course_id": course_id, "paper": paper, "questions": questions}
    if include_answers:
        out["answers_included"] = True
    return out


def list_papers(root: Path, course_id: str, mode: str | None = None) -> dict:
    require_course(course_id, root)
    conn = course_conn(root, course_id)
    try:
        sql = "SELECT paper_id FROM papers WHERE course_id = ?"
        params = [course_id]
        if mode:
            sql += " AND mode = ?"
            params.append(mode)
        sql += " ORDER BY paper_id"
        ids = [r["paper_id"] for r in conn.execute(sql, params).fetchall()]
        papers = [_load_paper(conn, course_id, pid) for pid in ids]
    finally:
        conn.close()
    return {"course_id": course_id, "papers": papers}


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _write_paper_markdown(
    root: Path, course_id: str, paper_id: str, paper_markdown: str, answers_markdown: str
) -> dict:
    papers_dir = course_dir(root, course_id) / "papers"
    paper_path = papers_dir / f"{paper_id}.md"
    answers_path = papers_dir / f"{paper_id}-answers.md"
    _write_atomic(paper_path, paper_markdown)
    _write_atomic(answers_path, answers_markdown)
    return {
        "paper_markdown_path": str(paper_path),
        "answers_markdown_path": str(answers_path),
    }


def _format_answer(value) -> str:
    if isinstance(value, list):
        return "、".join(str(item) for item in value)
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("[") and text.endswith("]"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return "、".join(str(item) for item in parsed)
            except json.JSONDecodeError:
                pass
        return value
    return str(value)


def _knowledge_point_names(root: Path, course_id: str) -> dict[str, str]:
    conn = course_conn(root, course_id)
    try:
        rows = conn.execute(
            "SELECT knowledge_id, name FROM knowledge_points WHERE course_id = ?",
            (course_id,),
        ).fetchall()
        return {row["knowledge_id"]: row["name"] for row in rows}
    finally:
        conn.close()


def export_paper(root: Path, course_id: str, paper_id: str) -> dict:
    data = show_paper(root, course_id, paper_id, include_answers=True)
    paper = data["paper"]
    kp_names = _knowledge_point_names(root, course_id)
    groups = []
    for qtype in QUESTION_TYPES:
        items = [q for q in data["questions"] if q["question_type"] == qtype]
        if items:
            groups.append((qtype, items))

    title = paper["title"] or "试卷"
    meta = f"> 课程：{course_id} ｜ 试卷：{paper_id} ｜ 共 {len(data['questions'])} 题"
    lines = [f"# {title}", "", meta, ""]
    answer_lines = [f"# {title} — 标准答案与判定要点", "", meta, ""]

    number = 0
    for group_idx, (qtype, items) in enumerate(groups):
        type_label = TYPE_LABELS.get(qtype, qtype)
        section_title = f"{CHINESE_NUMERALS[group_idx]}、{type_label}（共 {len(items)} 题）"
        lines += [f"## {section_title}", ""]
        answer_lines += [f"## {section_title}", ""]

        for q in items:
            number += 1
            content = _strip_type_prefix(qtype, q["question_content"])
            if qtype in ("true_false", "fill_blank", "short_answer"):
                lines += [f"{number}. {content}", ""]
            else:
                lines += [f"**{number}. {content}**", ""]
            for option in q.get("options") or []:
                lines.append(f"- {option}")
            if q.get("options"):
                lines.append("")
            if qtype in SUBJECTIVE_TYPES:
                lines += ["**答：**", ""]

            answer_lines += [f"### {number}. {content}", ""]
            answer_lines.append(f"- **标准答案：** {_format_answer(q['answer'])}")
            if q.get("explanation"):
                answer_lines.append(f"- **解析：** {q['explanation']}")
            if q.get("grading_rubric"):
                answer_lines.append(f"- **判定要点：** {q['grading_rubric']}")
            names = [
                kp_names.get(kid, kid) for kid in (q.get("knowledge_point_ids") or [])
            ]
            if names:
                answer_lines.append(f"- **知识点：** {'、'.join(names)}")
            answer_lines.append("")

    paper_markdown = "\n".join(lines).strip() + "\n"
    answers_markdown = "\n".join(answer_lines).strip() + "\n"
    result = {
        "course_id": course_id,
        "paper_id": paper_id,
        "paper_markdown": paper_markdown,
        "answers_markdown": answers_markdown,
    }
    result.update(
        _write_paper_markdown(root, course_id, paper_id, paper_markdown, answers_markdown)
    )
    return result


# ---------------------------------------------------------------- 变式/专项题

def _normalize_text(text: str) -> str:
    import re

    return re.sub(r"[\s\W_]+", "", str(text or "")).lower()


def _bigrams(text: str) -> set[str]:
    t = _normalize_text(text)
    if len(t) < 2:
        return {t} if t else set()
    return {t[i : i + 2] for i in range(len(t) - 1)}


def content_similarity(a: str, b: str) -> float:
    na, nb = _normalize_text(a), _normalize_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ba, bb = _bigrams(a), _bigrams(b)
    if not ba or not bb:
        return 0.0
    return 2 * len(ba & bb) / (len(ba) + len(bb))


def _duplicate_threshold(root: Path, course_id: str) -> float:
    from store import read_course_meta  # type: ignore

    meta = read_course_meta(root, course_id)
    return float(
        meta.get("config", {}).get("variant", {}).get("duplicate_threshold", 0.8)
    )


def create_variant(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    if not course_id:
        raise StoreError("缺少 course_id")
    require_course(course_id, root)
    target_kps = list(payload.get("knowledge_point_ids") or [])
    if not target_kps:
        raise StoreError("变式题必须指定目标知识点（knowledge_point_ids）")
    questions_in = payload.get("questions")
    if not isinstance(questions_in, list) or not questions_in:
        raise StoreError("缺少题目列表（questions）")

    mode = payload.get("mode") or "variant"
    if mode not in ("variant", "special"):
        raise StoreError(f"变式题模式只能是 variant 或 special：{mode}")

    params = dict(payload.get("params") or {})
    defaults_applied: list[str] = []
    if "count" not in params:
        params["count"] = len(questions_in)
        defaults_applied.append("count")
    if int(params["count"]) != len(questions_in):
        raise StoreError(
            f"题目数量（{len(questions_in)}）与 count（{params['count']}）不一致"
        )
    params["mode"] = mode
    params["target_knowledge_point_ids"] = target_kps

    conn = course_conn(root, course_id)
    try:
        knowledge_ids = _active_knowledge_ids(conn, course_id)
        for kid in target_kps:
            if kid not in knowledge_ids:
                raise StoreError(f"目标知识点不存在：{kid}")
        for idx, q in enumerate(questions_in):
            q_kps = list(q.get("knowledge_point_ids") or [])
            if not q_kps:
                raise StoreError(f"第 {idx + 1} 题必须关联知识点（knowledge_point_ids）")
            outside = [k for k in q_kps if k not in target_kps]
            if outside:
                raise StoreError(
                    f"第 {idx + 1} 题超出指定的目标知识点范围：{', '.join(outside)}"
                )
        history = conn.execute(
            "SELECT question_id, question_content FROM questions WHERE course_id = ?",
            (course_id,),
        ).fetchall()
    finally:
        conn.close()

    threshold = _duplicate_threshold(root, course_id)
    duplicates = []
    for idx, q in enumerate(questions_in):
        content = q.get("question_content") or ""
        for row in history:
            sim = content_similarity(content, row["question_content"])
            if sim >= threshold:
                duplicates.append(
                    {
                        "index": idx,
                        "question_content": content,
                        "similar_to": row["question_id"],
                        "similarity": round(sim, 3),
                    }
                )
                break
    if duplicates:
        raise StoreError(
            "生成的变式题与历史试题重复，请重新生成："
            + "；".join(
                f"第 {d['index'] + 1} 题与 {d['similar_to']} 相似度 {d['similarity']}"
                for d in duplicates
            ),
            duplicates=duplicates,
        )

    created = create_paper(
        root,
        {
            "course_id": course_id,
            "title": payload.get("title") or "变式题",
            "scope": {"type": "knowledge_points", "ids": target_kps},
            "params": params,
            "mode": mode,
            "questions": questions_in,
        },
    )
    created["defaults_applied"] = defaults_applied
    return created
