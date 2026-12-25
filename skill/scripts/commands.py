"""CLI 子命令注册：随 ticket 逐个补齐。"""
from __future__ import annotations

import json
from pathlib import Path

from store import StoreError  # type: ignore


def _load_payload(args) -> dict:
    raw = getattr(args, "input", None)
    inline = getattr(args, "json", None)
    if raw and inline:
        raise StoreError("--input 与 --json 只能二选一")
    if raw:
        if raw == "-":
            text = __import__("sys").stdin.read()
        else:
            path = Path(raw)
            if not path.is_file():
                raise StoreError(f"找不到输入文件：{raw}")
            text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    elif inline:
        data = json.loads(inline)
    else:
        return {}
    if not isinstance(data, dict):
        raise StoreError("输入 JSON 必须是对象")
    return data


def _add_payload_args(parser) -> None:
    parser.add_argument("--input", help="JSON 输入文件，- 表示 stdin")
    parser.add_argument("--json", help="内联 JSON 输入")


# ---------------------------------------------------------------- source

def cmd_source_ingest(args, root: Path):
    from parse import ingest  # type: ignore

    return ingest(root, _load_payload(args))


def cmd_source_update(args, root: Path):
    from update import update_source  # type: ignore

    return update_source(root, _load_payload(args))


def cmd_source_chapters(args, root: Path):
    from store import course_conn, require_course  # type: ignore

    require_course(args.course, root)
    conn = course_conn(root, args.course)
    try:
        sql = "SELECT * FROM chapters WHERE course_id = ? AND kind = 'chapter'"
        params = [args.course]
        if args.source:
            sql += " AND source_id = ?"
            params.append(args.source)
        if args.status:
            sql += " AND status = ?"
            params.append(args.status)
        sql += " ORDER BY position"
        rows = conn.execute(sql, params).fetchall()
        chapters = []
        for row in rows:
            item = dict(row)
            sections = conn.execute(
                "SELECT chapter_id, number, title, inferred "
                "FROM chapters WHERE parent_id = ? ORDER BY position",
                (row["chapter_id"],),
            ).fetchall()
            item["sections"] = [dict(s) for s in sections]
            chapters.append(item)
        return {"course_id": args.course, "chapters": chapters}, 0
    finally:
        conn.close()


def cmd_kp_relations(args, root: Path):
    from store import course_conn, require_course  # type: ignore

    require_course(args.course, root)
    conn = course_conn(root, args.course)
    try:
        rows = conn.execute(
            "SELECT * FROM knowledge_relations WHERE course_id = ? ORDER BY relation_id",
            (args.course,),
        ).fetchall()
        return {"course_id": args.course, "relations": [dict(r) for r in rows]}, 0
    finally:
        conn.close()


def cmd_kp_add(args, root: Path):
    from knowledge import add_knowledge_points  # type: ignore

    return add_knowledge_points(root, _load_payload(args)), 0


def cmd_kp_list(args, root: Path):
    from knowledge import list_knowledge_points  # type: ignore

    return list_knowledge_points(
        root,
        args.course,
        chapter=args.chapter,
        section=args.section,
        source=args.source,
        status=args.status,
    ), 0


def cmd_kp_show(args, root: Path):
    from knowledge import show_knowledge_point  # type: ignore

    return show_knowledge_point(root, args.course, args.knowledge), 0


# ---------------------------------------------------------------- paper


def cmd_paper_create(args, root: Path):
    from papers import create_paper  # type: ignore

    return create_paper(root, _load_payload(args)), 0


def cmd_paper_show(args, root: Path):
    from papers import show_paper  # type: ignore

    return show_paper(root, args.course, args.paper, include_answers=False), 0


def cmd_paper_answers(args, root: Path):
    from papers import show_paper  # type: ignore

    return show_paper(root, args.course, args.paper, include_answers=True), 0


def cmd_paper_export(args, root: Path):
    from papers import export_paper  # type: ignore

    return export_paper(root, args.course, args.paper), 0


def cmd_variant_create(args, root: Path):
    from papers import create_variant  # type: ignore

    return create_variant(root, _load_payload(args)), 0


def cmd_paper_list(args, root: Path):
    from papers import list_papers  # type: ignore

    return list_papers(root, args.course, mode=args.mode), 0


def cmd_answer_submit(args, root: Path):
    from grade import submit_answers  # type: ignore

    return submit_answers(root, _load_payload(args)), 0


def cmd_attempt_show(args, root: Path):
    from grade import show_attempt  # type: ignore

    return show_attempt(root, args.course, args.paper_attempt), 0


def cmd_grade_record(args, root: Path):
    from grade import record_grades  # type: ignore

    return record_grades(root, _load_payload(args)), 0


def cmd_grade_review(args, root: Path):
    from grade import review_grade  # type: ignore

    return review_grade(root, _load_payload(args)), 0


def cmd_diagnose_run(args, root: Path):
    from diagnose import run_diagnosis  # type: ignore

    return run_diagnosis(root, _load_payload(args)), 0


def cmd_mastery_show(args, root: Path):
    from diagnose import show_mastery  # type: ignore

    return show_mastery(root, args.course, knowledge_id=args.knowledge), 0


def cmd_export_snapshot(args, root: Path):
    from export import export_snapshot  # type: ignore

    return export_snapshot(root, {"course_id": args.course}), 0


def register(sub) -> None:
    source = sub.add_parser("source", help="教材来源与解析")
    source_sub = source.add_subparsers(dest="action", required=True)
    p = source_sub.add_parser("ingest", help="登记并解析一本教材")
    _add_payload_args(p)
    p.set_defaults(func=cmd_source_ingest)
    p = source_sub.add_parser("update", help="增量更新一本教材")
    _add_payload_args(p)
    p.set_defaults(func=cmd_source_update)
    p = source_sub.add_parser("chapters", help="查询章节结构")
    p.add_argument("--course", required=True)
    p.add_argument("--source")
    p.add_argument("--status")
    p.set_defaults(func=cmd_source_chapters)

    kp = sub.add_parser("kp", help="知识点索引")
    kp_sub = kp.add_subparsers(dest="action", required=True)
    p = kp_sub.add_parser("add", help="新增或更新知识点")
    _add_payload_args(p)
    p.set_defaults(func=cmd_kp_add)
    p = kp_sub.add_parser("list", help="查询知识点")
    p.add_argument("--course", required=True)
    p.add_argument("--chapter")
    p.add_argument("--section")
    p.add_argument("--source")
    p.add_argument("--status")
    p.set_defaults(func=cmd_kp_list)
    p = kp_sub.add_parser("show", help="查看知识点详情")
    p.add_argument("--course", required=True)
    p.add_argument("--knowledge", required=True)
    p.set_defaults(func=cmd_kp_show)
    p = kp_sub.add_parser("relations", help="查看知识点关联")
    p.add_argument("--course", required=True)
    p.set_defaults(func=cmd_kp_relations)

    paper = sub.add_parser("paper", help="试卷")
    paper_sub = paper.add_subparsers(dest="action", required=True)
    p = paper_sub.add_parser("create", help="生成试卷")
    _add_payload_args(p)
    p.set_defaults(func=cmd_paper_create)
    for name, func, helptext in (
        ("show", cmd_paper_show, "查看试卷（不含答案）"),
        ("answers", cmd_paper_answers, "查看试卷与答案"),
        ("export", cmd_paper_export, "导出 Markdown"),
    ):
        p = paper_sub.add_parser(name, help=helptext)
        p.add_argument("--course", required=True)
        p.add_argument("--paper", required=True)
        p.set_defaults(func=func)
    p = paper_sub.add_parser("list", help="列出试卷")
    p.add_argument("--course", required=True)
    p.add_argument("--mode")
    p.set_defaults(func=cmd_paper_list)

    answer = sub.add_parser("answer", help="答案提交")
    answer_sub = answer.add_subparsers(dest="action", required=True)
    p = answer_sub.add_parser("submit", help="提交答案并批改客观题")
    _add_payload_args(p)
    p.set_defaults(func=cmd_answer_submit)

    grade = sub.add_parser("grade", help="主观题判定与复核")
    grade_sub = grade.add_subparsers(dest="action", required=True)
    p = grade_sub.add_parser("record", help="登记主观题对错判定")
    _add_payload_args(p)
    p.set_defaults(func=cmd_grade_record)
    p = grade_sub.add_parser("review", help="确认存疑题目")
    _add_payload_args(p)
    p.set_defaults(func=cmd_grade_review)

    attempt = sub.add_parser("attempt", help="作答记录")
    attempt_sub = attempt.add_subparsers(dest="action", required=True)
    p = attempt_sub.add_parser("show", help="查看作答批次")
    p.add_argument("--course", required=True)
    p.add_argument("--paper-attempt", required=True)
    p.set_defaults(func=cmd_attempt_show)

    export = sub.add_parser("export", help="数据导出")
    export_sub = export.add_subparsers(dest="action", required=True)
    p = export_sub.add_parser("snapshot", help="导出课程快照")
    p.add_argument("--course", required=True)
    p.set_defaults(func=cmd_export_snapshot)


    diagnose = sub.add_parser("diagnose", help="学习诊断")
    diagnose_sub = diagnose.add_subparsers(dest="action", required=True)
    p = diagnose_sub.add_parser("run", help="运行诊断")
    _add_payload_args(p)
    p.set_defaults(func=cmd_diagnose_run)

    mastery = sub.add_parser("mastery", help="掌握状态")
    mastery_sub = mastery.add_subparsers(dest="action", required=True)
    p = mastery_sub.add_parser("show", help="查看掌握状态")
    p.add_argument("--course", required=True)
    p.add_argument("--knowledge")
    p.set_defaults(func=cmd_mastery_show)

    variant = sub.add_parser("variant", help="变式题与专项题")
    variant_sub = variant.add_subparsers(dest="action", required=True)
    p = variant_sub.add_parser("create", help="生成变式题/专项题")
    _add_payload_args(p)
    p.set_defaults(func=cmd_variant_create)
