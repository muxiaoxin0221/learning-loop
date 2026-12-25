#!/usr/bin/env python3
"""AI Learning Loop 的统一脚本入口：所有确定性操作以 JSON 形式收发。

用法示例：
    python3 skill/scripts/cli.py course init --name "计算机网络"
    python3 skill/scripts/cli.py course list

数据目录默认 `learning_data/`，可用 `--data-dir` 或环境变量 `LL_DATA_DIR` 覆盖。
退出码：0 成功；2 输入/业务错误；3 需要用户确认或暂停。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from store import (  # type: ignore
        StoreError,
        course_conn,
        data_root,
        init_course,
        list_courses,
        read_course_meta,
        update_config,
    )
else:  # pragma: no cover
    from .store import (
        StoreError,
        course_conn,
        data_root,
        init_course,
        list_courses,
        read_course_meta,
        update_config,
    )


def _load_payload(args) -> dict:
    raw = getattr(args, "input", None)
    inline = getattr(args, "json", None)
    if raw and inline:
        raise StoreError("--input 与 --json 只能二选一")
    if raw:
        if raw == "-":
            text = sys.stdin.read()
        else:
            path = Path(raw)
            if not path.is_file():
                raise StoreError(f"找不到输入文件：{raw}")
            text = path.read_text(encoding="utf-8")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise StoreError(f"输入 JSON 解析失败：{exc}")
        if not isinstance(data, dict):
            raise StoreError("输入 JSON 必须是对象")
        return data
    if inline:
        try:
            data = json.loads(inline)
        except json.JSONDecodeError as exc:
            raise StoreError(f"输入 JSON 解析失败：{exc}")
        if not isinstance(data, dict):
            raise StoreError("输入 JSON 必须是对象")
        return data
    return {}


def _add_payload_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", help="JSON 输入文件，- 表示 stdin")
    parser.add_argument("--json", help="内联 JSON 输入")


# ---------------------------------------------------------------- course

def cmd_course_init(args, root: Path):
    result = init_course(args.name, root)
    return result, 0


def cmd_course_list(args, root: Path):
    return {"courses": list_courses(root)}, 0


def cmd_course_show(args, root: Path):
    meta = read_course_meta(root, args.course)
    return {"course": meta}, 0


def cmd_course_config(args, root: Path):
    patch = _load_payload(args)
    if not patch:
        raise StoreError("需要 --json 或 --input 提供配置补丁")
    meta = update_config(root, args.course, patch)
    return {"course": meta}, 0


# ---------------------------------------------------------------- 注册表

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ll", description="AI Learning Loop 脚本入口")
    parser.add_argument("--data-dir", help="数据目录，默认取 LL_DATA_DIR 或 learning_data/")
    sub = parser.add_subparsers(dest="group", required=True)

    course = sub.add_parser("course", help="课程管理")
    course_sub = course.add_subparsers(dest="action", required=True)

    p = course_sub.add_parser("init", help="初始化课程")
    p.add_argument("--name", required=True)
    p.set_defaults(func=cmd_course_init)

    p = course_sub.add_parser("list", help="列出课程")
    p.set_defaults(func=cmd_course_list)

    p = course_sub.add_parser("show", help="查看课程")
    p.add_argument("--course", required=True)
    p.set_defaults(func=cmd_course_show)

    p = course_sub.add_parser("config", help="更新课程配置")
    p.add_argument("--course", required=True)
    _add_payload_args(p)
    p.set_defaults(func=cmd_course_config)

    # 后续 ticket 的命令在这里注册
    from commands import register  # type: ignore

    register(sub)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = data_root(getattr(args, "data_dir", None))
    try:
        payload, code = args.func(args, root)
    except StoreError as exc:
        print(json.dumps(exc.payload(), ensure_ascii=False))
        return exc.code
    except sqlite3.OperationalError as exc:
        print(
            json.dumps(
                {
                    "error": f"数据库操作失败：{exc}",
                },
                ensure_ascii=False,
            )
        )
        return 2
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
