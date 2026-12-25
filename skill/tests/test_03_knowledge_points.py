"""Ticket 03: 知识点索引与查询。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skill" / "scripts" / "cli.py"

CHAPTER_ONE = "# 第一章 计算机网络概述\n\n## 1.1 网络基本概念\n\n网络可以分为局域网、城域网和广域网。\n"
CHAPTER_TWO = "# 第二章 网络体系结构\n\n## 2.1 OSI 七层模型\n\nOSI 模型分为七层。\n"


def run_cli(data_dir, *args, expect=(0,)):
    env = dict(os.environ, LL_DATA_DIR=str(data_dir))
    proc = subprocess.run(
        [sys.executable, str(CLI), *args], capture_output=True, text=True, env=env
    )
    assert proc.returncode in expect, (
        f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


class TestKnowledgePoints(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "learning_data"
        self.course = run_cli(self.data_dir, "course", "init", "--name", "计算机网络")["course"][
            "course_id"
        ]
        original = self.tmp / "network.txt"
        original.write_text("原始教材", encoding="utf-8")
        payload = {
            "course_id": self.course,
            "source": {
                "filename": "network.txt",
                "file_type": "txt",
                "original_path": str(original),
                "confidence": "high",
            },
            "chapters": [
                {
                    "number": "1",
                    "title": "计算机网络概述",
                    "markdown": CHAPTER_ONE,
                    "sections": [
                        {
                            "number": "1.1",
                            "title": "网络基本概念",
                            "markdown": "网络可以分为局域网、城域网和广域网。",
                        }
                    ],
                },
                {
                    "number": "2",
                    "title": "网络体系结构",
                    "markdown": CHAPTER_TWO,
                    "sections": [],
                },
            ],
        }
        out = run_cli(
            self.data_dir,
            "source",
            "ingest",
            "--json",
            json.dumps(payload, ensure_ascii=False),
        )
        self.source_id = out["source_id"]
        self.ch1 = out["chapters"][0]["chapter_id"]
        self.sec1 = out["chapters"][0]["sections"][0]["section_id"]
        self.ch2 = out["chapters"][1]["chapter_id"]

    def tearDown(self):
        self._tmp.cleanup()

    def kp_payload(self, items):
        return {"course_id": self.course, "knowledge_points": items}

    def add(self, items, expect=(0,)):
        return run_cli(
            self.data_dir,
            "kp",
            "add",
            "--json",
            json.dumps(self.kp_payload(items), ensure_ascii=False),
            expect=expect,
        )

    def sample_items(self):
        return [
            {
                "chapter_id": self.ch1,
                "section_id": self.sec1,
                "name": "计算机网络定义",
                "description": "把地理位置不同的计算机连接起来的系统",
                "key_concepts": ["互联", "资源共享"],
                "examples": [],
                "importance": "high",
                "markdown_path": "markdown/chapter_01.md",
                "markdown_anchor": "## 1.1 网络基本概念",
                "extraction_confidence": 0.92,
            },
            {
                "chapter_id": self.ch1,
                "section_id": self.sec1,
                "name": "网络分类",
                "key_concepts": ["局域网", "城域网", "广域网"],
                "importance": "medium",
                "markdown_path": "markdown/chapter_01.md",
                "markdown_anchor": "网络可以分为局域网",
                "extraction_confidence": 0.88,
            },
            {
                "chapter_id": self.ch2,
                "name": "OSI 七层模型",
                "description": "OSI 模型分为七层",
                "key_concepts": ["物理层", "应用层"],
                "importance": "high",
                "markdown_path": "markdown/chapter_02.md",
                "markdown_anchor": "## 2.1 OSI 七层模型",
                "extraction_confidence": 0.9,
            },
        ]

    def test_add_creates_indexed_knowledge_points_and_queries_by_scope(self):
        out = self.add(self.sample_items())
        self.assertEqual(len(out["created"]), 3)
        ids = {kp["name"]: kp["knowledge_id"] for kp in out["created"]}
        self.assertTrue(all(v.startswith("K") for v in ids.values()))
        for kp in out["created"]:
            self.assertEqual(kp["status"], "active")
            self.assertTrue(kp["markdown_path"])
            self.assertTrue(kp["markdown_anchor"])

        everything = run_cli(self.data_dir, "kp", "list", "--course", self.course)
        self.assertEqual(len(everything["knowledge_points"]), 3)

        by_chapter = run_cli(
            self.data_dir, "kp", "list", "--course", self.course, "--chapter", self.ch1
        )
        self.assertEqual(
            {k["name"] for k in by_chapter["knowledge_points"]},
            {"计算机网络定义", "网络分类"},
        )

        by_section = run_cli(
            self.data_dir, "kp", "list", "--course", self.course, "--section", self.sec1
        )
        self.assertEqual(len(by_section["knowledge_points"]), 2)

        shown = run_cli(
            self.data_dir, "kp", "show", "--course", self.course, "--knowledge", ids["OSI 七层模型"]
        )
        kp = shown["knowledge_point"]
        self.assertEqual(kp["chapter_title"], "网络体系结构")
        self.assertEqual(kp["markdown_anchor"], "## 2.1 OSI 七层模型")
        self.assertEqual(kp["source_references"]["chapter_id"], self.ch2)
        self.assertEqual(kp["markdown_path"], "markdown/chapter_02.md")
        self.assertEqual(kp["key_concepts"], ["物理层", "应用层"])

    def test_repeated_add_keeps_stable_id(self):
        first = self.add(self.sample_items())["created"]
        again = self.add(self.sample_items())
        self.assertEqual(len(again["created"]), 0)
        self.assertEqual(len(again["updated"]), 3)
        self.assertEqual(
            {k["knowledge_id"] for k in first},
            {k["knowledge_id"] for k in again["updated"]},
        )
        everything = run_cli(self.data_dir, "kp", "list", "--course", self.course)
        self.assertEqual(len(everything["knowledge_points"]), 3)

    def test_invalid_knowledge_points_are_rejected_not_silently_indexed(self):
        bad = [
            {
                "chapter_id": self.ch1,
                "name": "   ",
                "markdown_anchor": "x",
                "extraction_confidence": 0.9,
            },
            {
                "chapter_id": self.ch1,
                "name": "没有来源定位",
                "extraction_confidence": 0.9,
            },
            {
                "chapter_id": self.ch1,
                "name": "低置信度知识点",
                "markdown_anchor": "网络分类",
                "extraction_confidence": 0.2,
            },
            {
                "chapter_id": self.ch1,
                "name": "缺少置信度",
                "markdown_anchor": "网络分类",
            },
        ]
        out = self.add(bad)
        self.assertEqual(out["created"], [])
        self.assertEqual(len(out["rejected"]), 4)
        reasons = " ".join(r["reason"] for r in out["rejected"])
        self.assertIn("名称", reasons)
        self.assertIn("来源定位", reasons)
        self.assertIn("置信度", reasons)
        listed = run_cli(self.data_dir, "kp", "list", "--course", self.course)
        self.assertEqual(listed["knowledge_points"], [])

    def test_inferred_knowledge_points_are_marked(self):
        item = self.sample_items()[0]
        item["inferred"] = True
        out = self.add([item])
        self.assertTrue(out["created"][0]["inferred"])


if __name__ == "__main__":
    unittest.main()
