"""Ticket 11: 薄弱点复习与再测闭环。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skill" / "scripts" / "cli.py"

CH1 = "# 第一章 概述\n\n网络可以分为局域网、城域网和广域网。网络协议是通信规则的集合。\n"


def run_cli(data_dir, *args, expect=(0,)):
    env = dict(os.environ, LL_DATA_DIR=str(data_dir))
    proc = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=env)
    assert proc.returncode in expect, (
        f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


class TestReviewAndRetestLoop(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "learning_data"
        self.course = run_cli(self.data_dir, "course", "init", "--name", "计算机网络")["course"][
            "course_id"
        ]
        original = self.tmp / "network.txt"
        original.write_text("原始教材", encoding="utf-8")
        ingest = {
            "course_id": self.course,
            "source": {
                "filename": "network.txt",
                "file_type": "txt",
                "original_path": str(original),
                "confidence": "high",
            },
            "chapters": [
                {"number": "1", "title": "概述", "markdown": CH1}
            ],
        }
        out = run_cli(self.data_dir, "source", "ingest", "--json", json.dumps(ingest, ensure_ascii=False))
        self.ch1 = out["chapters"][0]["chapter_id"]
        kps = {
            "course_id": self.course,
            "knowledge_points": [
                {
                    "chapter_id": self.ch1,
                    "name": "网络协议",
                    "description": "网络协议是通信规则的集合",
                    "markdown_path": "markdown/chapter_01.md",
                    "markdown_anchor": "网络协议是通信规则的集合",
                    "extraction_confidence": 0.9,
                }
            ],
        }
        self.kp_id = run_cli(
            self.data_dir, "kp", "add", "--json", json.dumps(kps, ensure_ascii=False)
        )["created"][0]["knowledge_id"]

    def tearDown(self):
        self._tmp.cleanup()

    def question(self, content, difficulty="easy", qtype="single_choice"):
        return {
            "question_type": qtype,
            "question_content": content,
            "options": ["A. 对", "B. 错"] if qtype == "single_choice" else None,
            "knowledge_point_ids": [self.kp_id],
            "difficulty": difficulty,
            "total_score": 5,
            "answer": "A",
            "explanation": "见教材第一章。",
            "grading_rubric": "正确得 5 分" if qtype == "short_answer" else None,
            "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
        }

    def test_weak_point_loops_through_variant_and_updates_mastery(self):
        # 第一次测试：简单题答对 -> 掌握不足（weak）
        paper = run_cli(
            self.data_dir,
            "paper",
            "create",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "title": "初测",
                    "scope": {"type": "knowledge_points", "ids": [self.kp_id]},
                    "params": {"count": 1},
                    "questions": [self.question("网络协议是什么的集合？")],
                },
                ensure_ascii=False,
            ),
        )
        pa1 = run_cli(
            self.data_dir,
            "answer",
            "submit",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_id": paper["paper_id"],
                    "answers": [{"question_id": paper["questions"][0]["question_id"], "answer": "A"}],
                },
                ensure_ascii=False,
            ),
        )["paper_attempt"]["paper_attempt_id"]
        diagnosis = run_cli(
            self.data_dir,
            "diagnose",
            "run",
            "--json",
            json.dumps({"course_id": self.course, "paper_attempt_id": pa1}, ensure_ascii=False),
        )
        self.assertEqual(
            {k["knowledge_id"]: k["status"] for k in diagnosis["knowledge_points"]}[self.kp_id],
            "weak",
        )
        weak = diagnosis["weak_knowledge_points"]
        self.assertEqual([w["knowledge_id"] for w in weak], [self.kp_id])
        # 薄弱知识点带教材定位，ll-teach 据此取 Markdown 内容
        self.assertTrue(weak[0]["markdown_path"])
        self.assertTrue(weak[0]["suggestion"])
        markdown = (self.data_dir / self.course / weak[0]["markdown_path"]).read_text(encoding="utf-8")
        self.assertIn("网络协议", markdown)

        # 针对性变式题（不与原题重复）
        variant = run_cli(
            self.data_dir,
            "variant",
            "create",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "knowledge_point_ids": [self.kp_id],
                    "questions": [
                        self.question("网络协议在通信中起什么作用？", difficulty="medium"),
                        self.question("以下哪项是网络协议？", difficulty="medium"),
                    ],
                },
                ensure_ascii=False,
            ),
        )
        self.assertEqual(variant["paper"]["scope"]["ids"], [self.kp_id])

        # 再测：两道中等题答对 -> 简单题 + 中等题齐备 -> 基本掌握（basic）
        pa2 = run_cli(
            self.data_dir,
            "answer",
            "submit",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_id": variant["paper_id"],
                    "answers": [
                        {"question_id": q["question_id"], "answer": "A"}
                        for q in variant["questions"]
                    ],
                },
                ensure_ascii=False,
            ),
        )["paper_attempt"]["paper_attempt_id"]
        second = run_cli(
            self.data_dir,
            "diagnose",
            "run",
            "--json",
            json.dumps({"course_id": self.course, "paper_attempt_id": pa2}, ensure_ascii=False),
        )
        statuses = {k["knowledge_id"]: k["status"] for k in second["knowledge_points"]}
        self.assertEqual(statuses[self.kp_id], "basic")
        mastery = run_cli(self.data_dir, "mastery", "show", "--course", self.course)["mastery"]
        self.assertEqual(mastery[0]["status"], "basic")
        # 诊断记录仍引用最近一次作答批次，可追溯
        self.assertEqual(second["paper_attempt_id"], pa2)

    def test_each_stage_can_run_independently(self):
        # 只诊断（无答题证据）也能跑
        diagnosis = run_cli(
            self.data_dir,
            "diagnose",
            "run",
            "--json",
            json.dumps({"course_id": self.course}, ensure_ascii=False),
        )
        self.assertEqual(
            {k["knowledge_id"]: k["status"] for k in diagnosis["knowledge_points"]}[self.kp_id],
            "unassessed",
        )
        # 只出变式题（不依赖诊断结果）
        variant = run_cli(
            self.data_dir,
            "variant",
            "create",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "knowledge_point_ids": [self.kp_id],
                    "questions": [self.question("独立出题一"), self.question("独立出题二")],
                },
                ensure_ascii=False,
            ),
        )
        self.assertEqual(variant["paper"]["mode"], "variant")


if __name__ == "__main__":
    unittest.main()
