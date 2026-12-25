"""Ticket 13: 数据导出、迁移与幂等。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skill" / "scripts" / "cli.py"

CH1 = "# 第一章 概述\n\n网络可以分为局域网、城域网和广域网。\n"


def run_cli(data_dir, *args, expect=(0,)):
    env = dict(os.environ, LL_DATA_DIR=str(data_dir))
    proc = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=env)
    assert proc.returncode in expect, (
        f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


class TestExportMigrationIdempotency(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "learning_data"
        self.course = run_cli(self.data_dir, "course", "init", "--name", "计算机网络")["course"][
            "course_id"
        ]
        self.original = self.tmp / "network.txt"
        self.original.write_text("原始教材", encoding="utf-8")
        self.ingest_payload = {
            "course_id": self.course,
            "source": {
                "filename": "network.txt",
                "file_type": "txt",
                "original_path": str(self.original),
                "confidence": "high",
            },
            "chapters": [
                {"number": "1", "title": "概述", "markdown": CH1}
            ],
        }
        out = run_cli(
            self.data_dir,
            "source",
            "ingest",
            "--json",
            json.dumps(self.ingest_payload, ensure_ascii=False),
        )
        self.ch1 = out["chapters"][0]["chapter_id"]
        kps = {
            "course_id": self.course,
            "knowledge_points": [
                {
                    "chapter_id": self.ch1,
                    "name": "网络分类",
                    "description": "网络分为局域网、城域网和广域网",
                    "markdown_path": "markdown/chapter_01.md",
                    "markdown_anchor": "网络可以分为局域网",
                    "extraction_confidence": 0.9,
                }
            ],
        }
        self.kp_id = run_cli(
            self.data_dir, "kp", "add", "--json", json.dumps(kps, ensure_ascii=False)
        )["created"][0]["knowledge_id"]
        paper = run_cli(
            self.data_dir,
            "paper",
            "create",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "title": "测试",
                    "scope": {"type": "chapter", "ids": [self.ch1]},
                    "params": {"count": 1},
                    "questions": [
                        {
                            "question_type": "single_choice",
                            "question_content": "局域网英文缩写？",
                            "options": ["A. LAN", "B. WAN"],
                            "knowledge_point_ids": [self.kp_id],
                            "difficulty": "easy",
                            "total_score": 5,
                            "answer": "A",
                            "explanation": "解析",
                            "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
                        }
                    ],
                },
                ensure_ascii=False,
            ),
        )
        self.paper_id = paper["paper_id"]
        self.question_id = paper["questions"][0]["question_id"]
        submitted = run_cli(
            self.data_dir,
            "answer",
            "submit",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_id": self.paper_id,
                    "answers": [{"question_id": self.question_id, "answer": "A"}],
                },
                ensure_ascii=False,
            ),
        )
        self.pa = submitted["paper_attempt"]["paper_attempt_id"]
        run_cli(
            self.data_dir,
            "diagnose",
            "run",
            "--json",
            json.dumps({"course_id": self.course, "paper_attempt_id": self.pa}, ensure_ascii=False),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def export(self):
        return run_cli(
            self.data_dir, "export", "snapshot", "--course", self.course
        )

    def test_export_snapshot_produces_readable_markdown(self):
        out = self.export()
        self.assertNotIn("json_path", out)
        md_path = Path(out["markdown_path"])
        self.assertTrue(md_path.is_file())
        exports_dir = self.data_dir / self.course / "exports"
        self.assertFalse((exports_dir / "snapshot.json").exists())
        self.assertEqual([p.name for p in exports_dir.iterdir()], ["snapshot.md"])
        self.assertEqual(out["counts"]["sources"], 1)
        self.assertEqual(out["counts"]["chapters"], 1)
        self.assertEqual(out["counts"]["knowledge_points"], 1)
        self.assertEqual(out["counts"]["papers"], 1)
        self.assertEqual(out["counts"]["questions"], 1)
        self.assertEqual(out["counts"]["paper_attempts"], 1)
        self.assertEqual(out["counts"]["attempts"], 1)

        md = md_path.read_text(encoding="utf-8")
        self.assertIn("计算机网络", md)
        self.assertIn("网络分类", md)
        self.assertIn("P0001", md)
        self.assertIn("共 1 道题目", md)
        self.assertIn("weak", md)

        # 重复导出复用同一份快照，不产生重复文件
        again = self.export()
        self.assertEqual(again["markdown_path"], out["markdown_path"])
        self.assertEqual([p.name for p in exports_dir.iterdir()], ["snapshot.md"])

    def test_repeated_operations_do_not_duplicate_data(self):
        # 重复解析同一份教材：不新建来源与章节
        again = run_cli(
            self.data_dir,
            "source",
            "ingest",
            "--json",
            json.dumps(self.ingest_payload, ensure_ascii=False),
        )
        self.assertEqual(again["source_id"], "S001")
        self.assertTrue(again.get("deduplicated"))
        chapters = run_cli(
            self.data_dir, "source", "chapters", "--course", self.course
        )["chapters"]
        self.assertEqual(len(chapters), 1)

        # 重复提交同样的答案：复用同一作答批次
        resubmit = run_cli(
            self.data_dir,
            "answer",
            "submit",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_id": self.paper_id,
                    "answers": [{"question_id": self.question_id, "answer": "A"}],
                },
                ensure_ascii=False,
            ),
        )
        self.assertEqual(resubmit["paper_attempt"]["paper_attempt_id"], self.pa)
        self.assertTrue(resubmit.get("deduplicated"))

        # 重复诊断：复用同一诊断记录，掌握状态不重复累积
        d1 = run_cli(
            self.data_dir,
            "diagnose",
            "run",
            "--json",
            json.dumps({"course_id": self.course, "paper_attempt_id": self.pa}, ensure_ascii=False),
        )
        d2 = run_cli(
            self.data_dir,
            "diagnose",
            "run",
            "--json",
            json.dumps({"course_id": self.course, "paper_attempt_id": self.pa}, ensure_ascii=False),
        )
        self.assertEqual(d1["diagnosis_id"], d2["diagnosis_id"])
        mastery = run_cli(self.data_dir, "mastery", "show", "--course", self.course)["mastery"]
        self.assertEqual(len(mastery), 1)

        # 重复更新教材（内容未变）：不产生更新批次
        update = run_cli(
            self.data_dir,
            "source",
            "update",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "source_id": "S001",
                    "source": {"filename": "network.txt", "original_path": str(self.original)},
                    "chapters": self.ingest_payload["chapters"],
                },
                ensure_ascii=False,
            ),
        )
        self.assertFalse(update["changed"])
        self.assertIsNone(update["update_batch_id"])



if __name__ == "__main__":
    unittest.main()
