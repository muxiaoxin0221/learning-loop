"""自动阅卷：答案提交、客观题确定性评分、主观题结果登记、复核与版本。"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from store import (  # type: ignore
    StoreError,
    course_conn,
    next_seq,
    now,
    read_course_meta,
    require_course,
)

OBJECTIVE_TYPES = ("single_choice", "multiple_choice", "true_false", "fill_blank")
SUBJECTIVE_TYPES = ("short_answer", "calculation")

TRUE_WORDS = {"对", "正确", "true", "t", "√", "是", "yes", "y", "a", "1"}
FALSE_WORDS = {"错", "错误", "false", "f", "×", "x", "否", "no", "n", "b", "0"}


def _nfkc(text) -> str:
    return unicodedata.normalize("NFKC", str(text or ""))


def _strip(text) -> str:
    t = _nfkc(text).lower()
    return re.sub(r"[\s\W_]+", "", t)


def _choice_letters(text) -> list[str]:
    return [ch for ch in _nfkc(text).upper() if "A" <= ch <= "Z"]


def _truth_value(text):
    token = _strip(text)
    if token in TRUE_WORDS:
        return True
    if token in FALSE_WORDS:
        return False
    return None


def _as_float(text):
    try:
        return float(_nfkc(text).strip())
    except (TypeError, ValueError):
        return None


def _answer_alternatives(answer) -> list:
    if isinstance(answer, list):
        return answer
    return re.split(r"[|｜]", str(answer))


def grade_objective(question: dict, answer, tolerance: float = 0.01) -> dict:
    """客观题确定性评分；主观题返回 graded=False。"""
    qtype = question.get("question_type")
    max_score = float(question.get("total_score") or 0)
    standard = question.get("answer")
    if answer is None or str(answer).strip() == "":
        return {
            "graded": True,
            "score": 0.0,
            "max_score": max_score,
            "correct": False,
            "grading_basis": "未作答",
        }

    if qtype == "single_choice":
        expected = _choice_letters(standard)
        given = _choice_letters(answer)
        correct = bool(expected) and bool(given) and given[0] == expected[0]
        basis = f"单选标准答案 {expected[0] if expected else standard}，作答 {given[0] if given else answer}"
    elif qtype == "multiple_choice":
        expected = set(_choice_letters(standard))
        given = set(_choice_letters(answer))
        correct = bool(expected) and given == expected
        basis = (
            f"多选正确选项集合 {sorted(expected)}，作答 {sorted(given)}"
        )
    elif qtype == "true_false":
        expected = _truth_value(standard)
        given = _truth_value(answer)
        correct = expected is not None and given is not None and given == expected
        basis = f"判断标准答案 {standard}，作答 {answer}"
    elif qtype == "fill_blank":
        candidates = _answer_alternatives(standard)
        given_norm = _strip(answer)
        given_num = _as_float(answer)
        correct = False
        basis = f"填空标准答案 {standard}，作答 {answer}"
        for candidate in candidates:
            if _strip(candidate) == given_norm and given_norm != "":
                correct = True
                basis += "（文本匹配）"
                break
            cand_num = _as_float(candidate)
            if (
                cand_num is not None
                and given_num is not None
                and abs(cand_num - given_num) <= tolerance
            ):
                correct = True
                basis += f"（数值误差在 {tolerance} 内）"
                break
    elif qtype in SUBJECTIVE_TYPES:
        return {
            "graded": False,
            "max_score": max_score,
            "grading_basis": "主观题需依据评分标准评分",
        }
    else:
        raise StoreError(f"不支持的题型：{qtype}")

    return {
        "graded": True,
        "score": max_score if correct else 0.0,
        "max_score": max_score,
        "correct": correct,
        "grading_basis": basis,
    }


def _normalize_answers(raw_answers) -> dict[str, object]:
    if raw_answers is None:
        return {}
    if isinstance(raw_answers, dict):
        return {str(k): v for k, v in raw_answers.items()}
    if isinstance(raw_answers, list):
        out: dict[str, object] = {}
        for item in raw_answers:
            if not isinstance(item, dict) or not item.get("question_id"):
                raise StoreError("answers 中每一项都需要 question_id")
            out[str(item["question_id"])] = item
        return out
    raise StoreError("answers 必须是数组或以 question_id 为键的对象")


def submit_answers(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    paper_id = payload.get("paper_id")
    if not course_id or not paper_id:
        raise StoreError("缺少 course_id 或 paper_id")
    require_course(course_id, root)
    meta = read_course_meta(root, course_id)
    tolerance = float(
        meta.get("config", {}).get("grading", {}).get("numeric_tolerance", 0.01)
    )

    raw = _normalize_answers(payload.get("answers"))
    for qid, value in raw.items():
        if isinstance(value, dict) and value.get("unreadable"):
            raise StoreError(
                f"{qid} 的答案无法可靠识别，不进行猜测。请重新提交或录入文字答案后再批改。",
                question_id=qid,
            )

    conn = course_conn(root, course_id)
    try:
        paper = conn.execute(
            "SELECT * FROM papers WHERE paper_id = ? AND course_id = ?", (paper_id, course_id)
        ).fetchone()
        if paper is None:
            raise StoreError(f"找不到试卷：{paper_id}")
        question_rows = conn.execute(
            "SELECT * FROM questions WHERE paper_id = ? ORDER BY position", (paper_id,)
        ).fetchall()
        if not question_rows:
            raise StoreError(f"试卷没有题目：{paper_id}")
        known_ids = {r["question_id"] for r in question_rows}
        unknown = [qid for qid in raw if qid not in known_ids]
        if unknown:
            raise StoreError(f"试卷中不存在这些题目：{', '.join(unknown)}")

        desired = {}
        for row in question_rows:
            entry = raw.get(row["question_id"])
            value = None
            if entry is not None:
                value = entry.get("answer") if isinstance(entry, dict) else entry
                if value is not None and str(value).strip() == "":
                    value = None
            desired[row["question_id"]] = None if value is None else str(value)

        duplicate = _find_duplicate_submission(
            conn, course_id, paper_id, desired, payload.get("submission_method") or "dialogue"
        )
        if duplicate is not None:
            duplicate["attempts"] = _attempts_out(conn, duplicate["paper_attempt"]["paper_attempt_id"])
            return duplicate

        paper_attempt_id = next_seq(
            conn, "paper_attempts", "paper_attempt_id", "PA", 4
        )
        ts = now()
        max_score = 0.0
        total_score = 0.0
        statuses = set()
        attempts_out = []

        conn.execute(
            """INSERT INTO paper_attempts
               (paper_attempt_id, paper_id, course_id, submission_method, total_score,
                max_score, status, submitted_at)
               VALUES (?, ?, ?, ?, 0, 0, 'in_progress', ?)""",
            (
                paper_attempt_id,
                paper_id,
                course_id,
                payload.get("submission_method") or "dialogue",
                ts,
            ),
        )

        for row in question_rows:
            qid = row["question_id"]
            max_score += float(row["total_score"])
            entry = raw.get(qid)
            user_answer = None
            answered = 0
            if entry is not None:
                user_answer = entry.get("answer") if isinstance(entry, dict) else entry
                if user_answer is not None and str(user_answer).strip() != "":
                    answered = 1

            if answered == 0 and row["question_type"] in SUBJECTIVE_TYPES:
                grading_status = "pending_grading"
                score = 0.0
                basis = "未作答，待主观题评分" if user_answer in (None, "") else "待主观题评分"
                confidence = None
            elif row["question_type"] in SUBJECTIVE_TYPES:
                grading_status = "pending_grading"
                score = 0.0
                basis = "待依据评分标准评分"
                confidence = None
            else:
                question = {
                    "question_type": row["question_type"],
                    "answer": row["answer"],
                    "total_score": row["total_score"],
                }
                graded = grade_objective(question, user_answer, tolerance)
                grading_status = "graded"
                score = graded["score"]
                basis = graded["grading_basis"]
                confidence = 1.0 if answered else None

            attempt_id = next_seq(conn, "attempts", "attempt_id", "ATT", 5)
            conn.execute(
                """INSERT INTO attempts
                   (attempt_id, paper_attempt_id, course_id, question_id, user_answer, answered,
                    score, max_score, grading_status, confidence, error_cause,
                    error_cause_certainty, grading_basis, version, is_latest, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, 1, 1, ?)""",
                (
                    attempt_id,
                    paper_attempt_id,
                    course_id,
                    qid,
                    None if user_answer is None else str(user_answer),
                    answered,
                    score,
                    float(row["total_score"]),
                    grading_status,
                    confidence,
                    basis,
                    ts,
                ),
            )
            total_score += score
            statuses.add(grading_status)
            attempts_out.append(
                {
                    "attempt_id": attempt_id,
                    "question_id": qid,
                    "user_answer": user_answer,
                    "answered": answered,
                    "score": score,
                    "max_score": float(row["total_score"]),
                    "grading_status": grading_status,
                    "confidence": confidence,
                    "grading_basis": basis,
                    "version": 1,
                }
            )

        paper_status = _summarize_status(statuses)
        max_score = sum(float(r["total_score"]) for r in question_rows)
        conn.execute(
            """UPDATE paper_attempts SET total_score = ?, max_score = ?, status = ?
               WHERE paper_attempt_id = ?""",
            (total_score, max_score, paper_status, paper_attempt_id),
        )
        conn.commit()
        paper_attempt = _load_paper_attempt(conn, course_id, paper_attempt_id)
    finally:
        conn.close()

    return {
        "course_id": course_id,
        "paper_id": paper_id,
        "paper_attempt": paper_attempt,
        "attempts": attempts_out,
    }


def _attempts_out(conn, paper_attempt_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM attempts WHERE paper_attempt_id = ? AND is_latest = 1 ORDER BY attempt_id",
        (paper_attempt_id,),
    ).fetchall()
    out = []
    for r in rows:
        out.append(
            {
                "attempt_id": r["attempt_id"],
                "question_id": r["question_id"],
                "user_answer": r["user_answer"],
                "answered": r["answered"],
                "score": r["score"],
                "max_score": r["max_score"],
                "grading_status": r["grading_status"],
                "confidence": r["confidence"],
                "grading_basis": r["grading_basis"],
                "version": r["version"],
            }
        )
    return out


def _find_duplicate_submission(
    conn, course_id: str, paper_id: str, desired: dict, submission_method: str
):
    """同样的答案重复提交时复用已有作答批次，避免重复创建数据。"""
    latest = conn.execute(
        "SELECT paper_attempt_id FROM paper_attempts WHERE course_id = ? AND paper_id = ? "
        "AND status != 'in_progress' ORDER BY paper_attempt_id DESC LIMIT 1",
        (course_id, paper_id),
    ).fetchone()
    if latest is None:
        return None
    pa_id = latest["paper_attempt_id"]
    rows = conn.execute(
        "SELECT question_id, user_answer FROM attempts WHERE paper_attempt_id = ? AND is_latest = 1",
        (pa_id,),
    ).fetchall()
    existing = {}
    for r in rows:
        value = r["user_answer"]
        existing[r["question_id"]] = None if value is None else str(value)
    if existing != desired:
        return None
    return {
        "course_id": course_id,
        "paper_id": paper_id,
        "deduplicated": True,
        "paper_attempt": _load_paper_attempt(conn, course_id, pa_id),
    }


def _summarize_status(statuses: set[str]) -> str:
    if "pending_grading" in statuses:
        return "pending_grading"
    if "pending_review" in statuses:
        return "pending_review"
    return "graded"


def _load_paper_attempt(conn, course_id: str, paper_attempt_id: str) -> dict:
    row = conn.execute(
        "SELECT * FROM paper_attempts WHERE paper_attempt_id = ? AND course_id = ?",
        (paper_attempt_id, course_id),
    ).fetchone()
    if row is None:
        raise StoreError(f"找不到作答批次：{paper_attempt_id}")
    return {
        "paper_attempt_id": row["paper_attempt_id"],
        "paper_id": row["paper_id"],
        "course_id": row["course_id"],
        "submission_method": row["submission_method"],
        "total_score": row["total_score"],
        "max_score": row["max_score"],
        "status": row["status"],
        "submitted_at": row["submitted_at"],
    }


def show_attempt(root: Path, course_id: str, paper_attempt_id: str) -> dict:
    require_course(course_id, root)
    conn = course_conn(root, course_id)
    try:
        paper_attempt = _load_paper_attempt(conn, course_id, paper_attempt_id)
        rows = conn.execute(
            """SELECT a.*, q.question_type, q.primary_knowledge_point_id, q.knowledge_point_ids,
                      q.answer AS standard_answer, q.grading_rubric
               FROM attempts a JOIN questions q ON q.question_id = a.question_id
               WHERE a.paper_attempt_id = ? ORDER BY q.position, a.version""",
            (paper_attempt_id,),
        ).fetchall()
        attempts = []
        for r in rows:
            kp_ids = json.loads(r["knowledge_point_ids"] or "[]")
            primary = r["primary_knowledge_point_id"]
            chapter_id = None
            if primary:
                kp = conn.execute(
                    "SELECT chapter_id FROM knowledge_points WHERE knowledge_id = ?", (primary,)
                ).fetchone()
                if kp:
                    chapter_id = kp["chapter_id"]
            attempts.append(
                {
                    "attempt_id": r["attempt_id"],
                    "question_id": r["question_id"],
                    "question_type": r["question_type"],
                    "user_answer": r["user_answer"],
                    "answered": r["answered"],
                    "standard_answer": r["standard_answer"],
                    "score": r["score"],
                    "max_score": r["max_score"],
                    "grading_status": r["grading_status"],
                    "confidence": r["confidence"],
                    "error_cause": r["error_cause"],
                    "error_cause_certainty": r["error_cause_certainty"],
                    "grading_basis": r["grading_basis"],
                    "knowledge_point_ids": kp_ids,
                    "primary_knowledge_point_id": primary,
                    "chapter_id": chapter_id,
                    "version": r["version"],
                    "is_latest": bool(r["is_latest"]),
                }
            )
        return {
            "course_id": course_id,
            "paper_attempt": paper_attempt,
            "attempts": attempts,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------- 主观题评分

ERROR_CAUSES = {
    "concept": "概念理解",
    "memory": "知识记忆",
    "formula": "公式或规则使用",
    "calculation": "计算",
    "reasoning": "推理",
    "incomplete": "答题不完整",
    "reading": "审题",
    "unknown": "无法确定",
}


def _latest_attempts(conn, paper_attempt_id: str):
    return conn.execute(
        """SELECT a.*, q.total_score AS question_max
           FROM attempts a JOIN questions q ON q.question_id = a.question_id
           WHERE a.paper_attempt_id = ? AND a.is_latest = 1""",
        (paper_attempt_id,),
    ).fetchall()


def _refresh_paper_attempt(conn, paper_attempt_id: str) -> dict:
    rows = _latest_attempts(conn, paper_attempt_id)
    statuses = {r["grading_status"] for r in rows}
    total = sum(float(r["score"] or 0) for r in rows)
    max_score = sum(float(r["question_max"]) for r in rows)
    row = conn.execute(
        "SELECT course_id, paper_id FROM paper_attempts WHERE paper_attempt_id = ?",
        (paper_attempt_id,),
    ).fetchone()
    status = _summarize_status(statuses)
    conn.execute(
        "UPDATE paper_attempts SET total_score = ?, max_score = ?, status = ? WHERE paper_attempt_id = ?",
        (total, max_score, status, paper_attempt_id),
    )
    return {"status": status, "total_score": total, "max_score": max_score}


def _new_attempt_version(
    conn,
    paper_attempt_id: str,
    course_id: str,
    question_id: str,
    *,
    score: float,
    max_score: float,
    grading_status: str,
    confidence,
    grading_basis: str,
    error_cause,
    error_cause_certainty,
    user_answer,
    answered: int,
) -> str:
    previous = conn.execute(
        "SELECT attempt_id, version FROM attempts WHERE paper_attempt_id = ? AND question_id = ? "
        "ORDER BY version DESC LIMIT 1",
        (paper_attempt_id, question_id),
    ).fetchone()
    if previous is not None:
        conn.execute(
            "UPDATE attempts SET is_latest = 0 WHERE attempt_id = ?", (previous["attempt_id"],)
        )
        version = int(previous["version"]) + 1
    else:
        version = 1
    attempt_id = next_seq(conn, "attempts", "attempt_id", "ATT", 5)
    conn.execute(
        """INSERT INTO attempts
           (attempt_id, paper_attempt_id, course_id, question_id, user_answer, answered,
            score, max_score, grading_status, confidence, error_cause, error_cause_certainty,
            grading_basis, version, is_latest, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
        (
            attempt_id,
            paper_attempt_id,
            course_id,
            question_id,
            user_answer,
            answered,
            score,
            max_score,
            grading_status,
            confidence,
            error_cause,
            error_cause_certainty,
            grading_basis,
            version,
            now(),
        ),
    )
    return attempt_id


def _maybe_diagnose(root: Path, course_id: str, paper_attempt_id: str):
    try:
        from diagnose import run_diagnosis  # type: ignore
    except Exception:
        return None
    try:
        return run_diagnosis(root, {"course_id": course_id, "paper_attempt_id": paper_attempt_id})
    except StoreError:
        return None


def record_grades(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    paper_attempt_id = payload.get("paper_attempt_id")
    if not course_id or not paper_attempt_id:
        raise StoreError("缺少 course_id 或 paper_attempt_id")
    require_course(course_id, root)
    grades = payload.get("grades")
    if not isinstance(grades, list) or not grades:
        raise StoreError("缺少 grades")

    conn = course_conn(root, course_id)
    try:
        pa = conn.execute(
            "SELECT * FROM paper_attempts WHERE paper_attempt_id = ? AND course_id = ?",
            (paper_attempt_id, course_id),
        ).fetchone()
        if pa is None:
            raise StoreError(f"找不到作答批次：{paper_attempt_id}")
        questions = {
            r["question_id"]: r
            for r in conn.execute(
                "SELECT * FROM questions WHERE paper_id = ?", (pa["paper_id"],)
            ).fetchall()
        }
        existing_latest = {
            r["question_id"]: r
            for r in conn.execute(
                "SELECT * FROM attempts WHERE paper_attempt_id = ? AND is_latest = 1",
                (paper_attempt_id,),
            ).fetchall()
        }
        recorded = []
        for item in grades:
            qid = item.get("question_id")
            if qid not in questions:
                raise StoreError(f"该作答批次中没有题目：{qid}")
            question = questions[qid]
            max_score = float(question["total_score"])
            score = item.get("score")
            if score is None:
                raise StoreError(f"{qid} 缺少得分")
            score = float(score)
            if score < 0 or score > max_score:
                raise StoreError(f"{qid} 得分超出范围（0 - {max_score}）")
            status = item.get("status") or "graded"
            if status not in ("graded", "pending_review"):
                raise StoreError(f"{qid} 的批改状态无效：{status}")
            confidence = item.get("confidence")
            if confidence is not None:
                confidence = float(confidence)
                if not 0 <= confidence <= 1:
                    raise StoreError(f"{qid} 的置信度必须在 0 到 1 之间")
            error_cause = item.get("error_cause")
            if error_cause is not None and error_cause not in ERROR_CAUSES:
                raise StoreError(f"{qid} 的错误原因不在允许分类中：{error_cause}")
            if error_cause is None:
                certainty = "uncertain"
            else:
                certainty = item.get("error_cause_certainty") or "uncertain"
            if certainty not in ("certain", "uncertain"):
                raise StoreError(f"{qid} 的错误原因确定性只能是 certain 或 uncertain")
            if certainty == "uncertain" and error_cause is None:
                error_cause = "unknown"

            basis = item.get("grading_basis") or ""
            note = item.get("note")
            if status == "pending_review":
                basis = (
                    f"{basis}｜存疑待确认：{note}"
                    if note
                    else f"{basis}｜存疑待确认（暂定分 {score}）"
                ).strip("｜")
            previous = existing_latest.get(qid)
            attempt_id = _new_attempt_version(
                conn,
                paper_attempt_id,
                course_id,
                qid,
                score=score,
                max_score=max_score,
                grading_status=status,
                confidence=confidence,
                grading_basis=basis,
                error_cause=error_cause,
                error_cause_certainty=certainty,
                user_answer=previous["user_answer"] if previous else None,
                answered=previous["answered"] if previous else 0,
            )
            recorded.append(
                {
                    "attempt_id": attempt_id,
                    "question_id": qid,
                    "score": score,
                    "max_score": max_score,
                    "grading_status": status,
                    "confidence": confidence,
                    "grading_basis": basis,
                    "error_cause": error_cause,
                    "error_cause_certainty": certainty,
                    "note": note,
                    "provisional": status == "pending_review",
                }
            )
        summary = _refresh_paper_attempt(conn, paper_attempt_id)
        conn.commit()
        paper_attempt = _load_paper_attempt(conn, course_id, paper_attempt_id)
    finally:
        conn.close()

    diagnosis = None
    if paper_attempt["status"] != "pending_grading":
        diagnosis = _maybe_diagnose(root, course_id, paper_attempt_id)
    return {
        "course_id": course_id,
        "paper_attempt": paper_attempt,
        "grades": recorded,
        "diagnosis": diagnosis,
    }


def review_grade(root: Path, payload: dict) -> dict:
    course_id = payload.get("course_id")
    paper_attempt_id = payload.get("paper_attempt_id")
    question_id = payload.get("question_id")
    if not course_id or not paper_attempt_id or not question_id:
        raise StoreError("缺少 course_id、paper_attempt_id 或 question_id")
    if not payload.get("confirmed"):
        raise StoreError("复核需要 confirmed=true 确认后才能计入掌握证据")
    require_course(course_id, root)

    conn = course_conn(root, course_id)
    try:
        pa = conn.execute(
            "SELECT * FROM paper_attempts WHERE paper_attempt_id = ? AND course_id = ?",
            (paper_attempt_id, course_id),
        ).fetchone()
        if pa is None:
            raise StoreError(f"找不到作答批次：{paper_attempt_id}")
        question = conn.execute(
            "SELECT * FROM questions WHERE question_id = ? AND paper_id = ?",
            (question_id, pa["paper_id"]),
        ).fetchone()
        if question is None:
            raise StoreError(f"该作答批次中没有题目：{question_id}")
        latest = conn.execute(
            "SELECT * FROM attempts WHERE paper_attempt_id = ? AND question_id = ? AND is_latest = 1",
            (paper_attempt_id, question_id),
        ).fetchone()
        if latest is None:
            raise StoreError(f"题目尚未批改：{question_id}")
        max_score = float(question["total_score"])
        score = payload.get("final_score")
        score = float(latest["score"] if score is None else score)
        if score < 0 or score > max_score:
            raise StoreError(f"得分超出范围（0 - {max_score}）")
        basis = payload.get("grading_basis") or f"{latest['grading_basis']}｜用户已确认"
        attempt_id = _new_attempt_version(
            conn,
            paper_attempt_id,
            course_id,
            question_id,
            score=score,
            max_score=max_score,
            grading_status="graded",
            confidence=payload.get("confidence", latest["confidence"] if latest["confidence"] is not None else 1.0),
            grading_basis=basis,
            error_cause=payload.get("error_cause", latest["error_cause"]),
            error_cause_certainty=payload.get(
                "error_cause_certainty", latest["error_cause_certainty"] or "uncertain"
            ),
            user_answer=latest["user_answer"],
            answered=latest["answered"],
        )
        _refresh_paper_attempt(conn, paper_attempt_id)
        conn.commit()
        paper_attempt = _load_paper_attempt(conn, course_id, paper_attempt_id)
    finally:
        conn.close()

    diagnosis = None
    if paper_attempt["status"] != "pending_grading":
        diagnosis = _maybe_diagnose(root, course_id, paper_attempt_id)
    return {
        "course_id": course_id,
        "paper_attempt": paper_attempt,
        "attempt_id": attempt_id,
        "question_id": question_id,
        "score": score,
        "grading_status": "graded",
        "diagnosis": diagnosis,
    }
