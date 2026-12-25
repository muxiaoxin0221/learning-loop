"""Ticket 02: 教材解析为章节 Markdown。"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skill" / "scripts" / "cli.py"


def run_cli(data_dir, *args, expect=(0,)):
    env = dict(os.environ, LL_DATA_DIR=str(data_dir))
    proc = subprocess.run(
        [sys.executable, str(CLI), *args], capture_output=True, text=True, env=env
    )
    assert proc.returncode in expect, (
        f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


CHAPTER_ONE = (
    "# 第一章 计算机网络概述\n\n"
    "计算机网络是把地理位置不同的计算机连接起来的系统。\n\n"
    "## 1.1 网络基本概念\n\n"
    "网络可以分为局域网、城域网和广域网。\n"
)

CHAPTER_TWO = (
    "# 第二章 网络体系结构\n\n"
    "## 2.1 OSI 七层模型\n\n"
    "OSI 模型分为七层：物理层、数据链路层、网络层、传输层、会话层、表示层、应用层。\n"
)


class ParseTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "learning_data"
        self.course = run_cli(self.data_dir, "course", "init", "--name", "计算机网络")["course"][
            "course_id"
        ]
        self.original = self.tmp / "network.txt"
        self.original.write_text("原始教材内容", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def ingest_payload(self, **overrides):
        payload = {
            "course_id": self.course,
            "source": {
                "filename": "network.txt",
                "file_type": "txt",
                "original_path": str(self.original),
                "confidence": "high",
            },
            "chapters": [
                {
                    "number": "1",
                    "title": "计算机网络概述",
                    "markdown": CHAPTER_ONE,
                    "inferred": False,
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
                    "inferred": False,
                    "sections": [],
                },
            ],
            "conversion": {
                "tables": {"total": 2, "failed": 0},
                "formulas": {"total": 3, "failed": 0},
                "images": {"total": 1, "failed": 0},
            },
        }
        payload.update(overrides)
        return payload

    def ingest(self, payload, expect=(0,)):
        return run_cli(
            self.data_dir,
            "source",
            "ingest",
            "--json",
            json.dumps(payload, ensure_ascii=False),
            expect=expect,
        )


class TestParseIngest(ParseTestCase):
    def test_ingest_writes_chapter_markdown_and_quality_report(self):
        out = self.ingest(self.ingest_payload())
        self.assertFalse(out["paused"])
        self.assertEqual(out["confidence"], "high")

        cdir = self.data_dir / self.course
        # 原始教材被保留且可对照哈希
        original_copy = cdir / "sources" / "original" / "network.txt"
        self.assertTrue(original_copy.is_file())
        self.assertEqual(original_copy.read_text(encoding="utf-8"), "原始教材内容")

        # 每章一个 Markdown 文件
        self.assertTrue((cdir / "markdown" / "chapter_01.md").is_file())
        self.assertTrue((cdir / "markdown" / "chapter_02.md").is_file())
        self.assertIn("局域网", (cdir / "markdown" / "chapter_01.md").read_text(encoding="utf-8"))

        report = out["quality_report"]
        self.assertEqual(len(report["chapters"]), 2)
        first = report["chapters"][0]
        self.assertFalse(first["empty"])
        self.assertFalse(first["suspected_truncation"])
        self.assertEqual(first["paragraph_count"], 4)
        self.assertTrue(first["headings"])
        self.assertEqual(report["overall_confidence"], "high")
        self.assertEqual(out["source"]["file_hash"], out["sources"][0]["file_hash"])

    def test_inferred_structure_is_flagged(self):
        payload = self.ingest_payload()
        payload["chapters"][1]["inferred"] = True
        out = self.ingest(payload)
        second = out["chapters"][1]
        self.assertTrue(second["inferred"])
        self.assertEqual(out["confidence"], "medium")
        report = out["quality_report"]
        self.assertTrue(any("inferred" in w or "推断" in w for w in report["warnings"]))

    def test_truncated_and_unconverted_content_is_reported(self):
        payload = self.ingest_payload()
        payload["chapters"][0]["markdown"] = CHAPTER_ONE + "\n公式转换失败，详见原图，"
        payload["conversion"]["tables"] = {"total": 2, "failed": 1}
        out = self.ingest(payload)
        report = out["quality_report"]
        first = report["chapters"][0]
        self.assertTrue(first["suspected_truncation"])
        self.assertEqual(report["conversion"]["failed"], 1)
        self.assertEqual(report["overall_confidence"], "medium")
        self.assertTrue(report["warnings"])

    def test_low_confidence_pauses_without_persisting(self):
        payload = self.ingest_payload()
        payload["chapters"][0]["markdown"] = ""  # 空章节 -> 低置信度
        out = self.ingest(payload, expect=(3,))
        self.assertTrue(out["paused"])
        self.assertEqual(out["confidence"], "low")
        self.assertIn("quality_report", out)
        self.assertTrue(out["prompt"])
        cdir = self.data_dir / self.course
        self.assertFalse((cdir / "markdown" / "chapter_01.md").exists())

        # 未落库：再交付一份合格解析时，源编号仍从 S001 开始
        good = self.ingest(self.ingest_payload())
        self.assertEqual(good["source_id"], "S001")


    def test_source_without_page_metadata_does_not_pause(self):
        payload = self.ingest_payload()
        out = self.ingest(payload)
        self.assertFalse(out["paused"])
        self.assertEqual(out["confidence"], "high")
        report = out["quality_report"]
        self.assertEqual(report["low_confidence_reasons"], [])
        cdir = self.data_dir / self.course
        self.assertTrue((cdir / "markdown" / "chapter_01.md").is_file())
        self.assertTrue((cdir / "sources" / "original" / "network.txt").is_file())

    def test_explicit_low_confidence_also_pauses(self):
        payload = self.ingest_payload()
        payload["source"]["confidence"] = "low"
        out = self.ingest(payload, expect=(3,))
        self.assertTrue(out["paused"])


if __name__ == "__main__":
    unittest.main()
