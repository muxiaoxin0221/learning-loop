"""Ticket 07: 变式题与专项题生成。"""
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


class TestVariantQuestions(unittest.TestCase):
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
                    "name": "网络分类",
                    "description": "网络分为局域网、城域网和广域网",
                    "markdown_path": "markdown/chapter_01.md",
                    "markdown_anchor": "网络可以分为局域网",
                    "extraction_confidence": 0.9,
                }
            ],
        }
        kp_out = run_cli(self.data_dir, "kp", "add", "--json", json.dumps(kps, ensure_ascii=False))
        self.kp_id = kp_out["created"][0]["knowledge_id"]

    def tearDown(self):
        self._tmp.cleanup()

    def question(self, idx: int, content: str | None = None):
        return {
            "question_type": "single_choice",
            "question_content": content or f"关于网络分类，下列说法 {idx} 正确的是？",
            "options": ["A. 局域网", "B. 城域网", "C. 广域网", "D. 都不是"],
            "knowledge_point_ids": [self.kp_id],
            "difficulty": "medium",
            "total_score": 5,
            "answer": "A",
            "explanation": "见教材第一章。",
            "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
        }

    def create_original_paper(self):
        payload = {
            "course_id": self.course,
            "title": "第一章测试",
            "scope": {"type": "knowledge_points", "ids": [self.kp_id]},
            "params": {"count": 1},
            "questions": [self.question(0, "下列哪一项属于局域网？")],
        }
        return run_cli(
            self.data_dir, "paper", "create", "--json", json.dumps(payload, ensure_ascii=False)
        )

    def variant(self, payload, expect=(0,)):
        return run_cli(
            self.data_dir,
            "variant",
            "create",
            "--json",
            json.dumps(payload, ensure_ascii=False),
            expect=expect,
        )

    def test_variant_defaults_and_is_saved_as_separate_paper(self):
        run_cli(
            self.data_dir,
            "paper",
            "create",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "scope": {"type": "knowledge_points", "ids": [self.kp_id]},
                    "params": {"count": 1},
                    "questions": [self.question(0, "下列哪一项属于局域网？")],
                },
                ensure_ascii=False,
            ),
        )
        out = self.variant(
            {
                "course_id": self.course,
                "knowledge_point_ids": [self.kp_id],
                "questions": [self.question(1), self.question(2), self.question(3), self.question(4)],
            }
        )
        self.assertEqual(out["paper"]["mode"], "variant")
        self.assertEqual(out["paper"]["params"]["count"], 4)
        self.assertIn("count", out["defaults_applied"])
        self.assertEqual(out["paper"]["scope"]["ids"], [self.kp_id])
        self.assertEqual(len(out["questions"]), 4)
        self.assertTrue(out["paper_id"])

        all_papers = run_cli(self.data_dir, "paper", "list", "--course", self.course)["papers"]
        self.assertEqual(len(all_papers), 2)
        variants = run_cli(
            self.data_dir, "paper", "list", "--course", self.course, "--mode", "variant"
        )["papers"]
        self.assertEqual([p["paper_id"] for p in variants], [out["paper_id"]])
        # 原有试卷未被混入新题
        original = [p for p in all_papers if p["paper_id"] != out["paper_id"]][0]
        self.assertEqual(original["question_count"], 1)

    def test_exact_duplicate_of_historical_question_is_rejected(self):
        self.create_original_paper()
        out = self.variant(
            {
                "course_id": self.course,
                "knowledge_point_ids": [self.kp_id],
                "questions": [self.question(0, "下列哪一项属于局域网？"), self.question(1)],
            },
            expect=(2,),
        )
        self.assertIn("重复", out["error"])
        self.assertEqual(
            len(run_cli(self.data_dir, "paper", "list", "--course", self.course)["papers"]), 1
        )

    def test_near_duplicate_is_rejected(self):
        self.create_original_paper()
        # 与历史题目几乎相同（仅有极小的标点/措辞差异）
        out = self.variant(
            {
                "course_id": self.course,
                "knowledge_point_ids": [self.kp_id],
                "questions": [
                    {"question_content": "下列哪一项属于局域网?", **{
                        k: v for k, v in self.question(0, "下列哪一项属于局域网？").items()
                        if k != "question_content"
                    }},
                    self.question(2),
                ],
            },
            expect=(2,),
        )
        self.assertIn("重复", out["error"])

    def test_questions_must_target_given_knowledge_points(self):
        out = self.variant(
            {
                "course_id": self.course,
                "knowledge_point_ids": ["K0000000000"],
                "questions": [self.question(1)],
            },
            expect=(2,),
        )
        self.assertIn("K0000000000", out["error"])

    def test_special_mode_is_recorded(self):
        out = self.variant(
            {
                "course_id": self.course,
                "knowledge_point_ids": [self.kp_id],
                "mode": "special",
                "questions": [self.question(1), self.question(2)],
            }
        )
        self.assertEqual(out["paper"]["mode"], "special")


if __name__ == "__main__":
    unittest.main()
