"""Ticket 08: 提交答案与客观题批改。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skill" / "scripts" / "cli.py"

CH1 = "# 第一章 概述\n\n网络可以分为局域网、城域网和广域网。圆周率约等于 3.14159。\n"


def run_cli(data_dir, *args, expect=(0,)):
    env = dict(os.environ, LL_DATA_DIR=str(data_dir))
    proc = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=env)
    assert proc.returncode in expect, (
        f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


class GradeTestCase(unittest.TestCase):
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

    def base(self, qtype, content, answer, **extra):
        item = {
            "question_type": qtype,
            "question_content": content,
            "knowledge_point_ids": [self.kp_id],
            "difficulty": "medium",
            "answer": answer,
            "explanation": "解析",
            "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
        }
        item.update(extra)
        return item

    def create_paper(self, questions):
        payload = {
            "course_id": self.course,
            "title": "第一章测试",
            "scope": {"type": "chapter", "ids": [self.ch1]},
            "params": {"count": len(questions)},
            "questions": questions,
        }
        return run_cli(
            self.data_dir, "paper", "create", "--json", json.dumps(payload, ensure_ascii=False)
        )

    def submit(self, payload, expect=(0,)):
        return run_cli(
            self.data_dir, "answer", "submit", "--json", json.dumps(payload, ensure_ascii=False),
            expect=expect,
        )

    def standard_paper(self):
        qs = [
            self.base("single_choice", "局域网英文缩写？", "A", options=["A. LAN", "B. WAN"]),
            self.base("multiple_choice", "下列属于网络分类的有？", ["A", "C"], options=["A. 局域网", "B. 路由器", "C. 城域网", "D. 协议"]),
            self.base("true_false", "广域网覆盖范围大于局域网。", "对"),
            self.base("fill_blank", "圆周率约等于 ____。", "3.14159"),
            self.base(
                "short_answer",
                "简述网络的三种分类。",
                "局域网、城域网、广域网",
                grading_rubric="答出三种分类为答对，缺少任意一种为答错。",
            ),
        ]
        out = self.create_paper(qs)
        return out["paper_id"], [q["question_id"] for q in out["questions"]]

    def test_submit_grades_objective_and_records_unanswered(self):
        paper_id, qids = self.standard_paper()
        single, multi, tf, fill, short = qids
        out = self.submit(
            {
                "course_id": self.course,
                "paper_id": paper_id,
                "submission_method": "dialogue",
                "answers": [
                    {"question_id": single, "answer": "A"},
                    {"question_id": multi, "answer": "C, A"},
                    {"question_id": tf, "answer": "正确"},
                    {"question_id": fill, "answer": "3.1416"},
                ],
            }
        )
        attempts = {a["question_id"]: a for a in out["attempts"]}
        for qid in (single, multi, tf, fill):
            self.assertIs(attempts[qid]["is_correct"], True, qid)
        self.assertEqual(attempts[short]["grading_status"], "pending_grading")
        self.assertIsNone(attempts[short]["is_correct"])
        self.assertEqual(out["paper_attempt"]["correct_count"], 4)
        self.assertEqual(out["paper_attempt"]["wrong_count"], 0)
        self.assertEqual(out["paper_attempt"]["total_count"], 5)
        self.assertEqual(out["paper_attempt"]["status"], "pending_grading")

        # 未提交的题记为未作答
        shown = run_cli(
            self.data_dir,
            "attempt",
            "show",
            "--course",
            self.course,
            "--paper-attempt",
            out["paper_attempt"]["paper_attempt_id"],
        )
        by_q = {a["question_id"]: a for a in shown["attempts"]}
        self.assertEqual(by_q[short]["answered"], 0)
        self.assertIsNone(by_q[short]["user_answer"])

        result = by_q[single]
        self.assertIs(result["is_correct"], True)
        self.assertNotIn("score", result)
        self.assertEqual(result["grading_status"], "graded")
        self.assertTrue(result["grading_basis"])
        self.assertEqual(result["knowledge_point_ids"], [self.kp_id])
        self.assertEqual(result["chapter_id"], self.ch1)

    def test_partial_and_wrong_answers_are_incorrect(self):
        paper_id, qids = self.standard_paper()
        single, multi, tf, fill, short = qids
        out = self.submit(
            {
                "course_id": self.course,
                "paper_id": paper_id,
                "answers": [
                    {"question_id": single, "answer": "B"},
                    {"question_id": multi, "answer": "A"},
                    {"question_id": tf, "answer": "错"},
                    {"question_id": fill, "answer": "3.0"},
                ],
            }
        )
        attempts = {a["question_id"]: a for a in out["attempts"]}
        for qid in (single, multi, tf, fill):
            self.assertIs(attempts[qid]["is_correct"], False, qid)
            self.assertEqual(attempts[qid]["grading_status"], "graded")
        self.assertEqual(out["paper_attempt"]["correct_count"], 0)
        self.assertEqual(out["paper_attempt"]["wrong_count"], 4)
        self.assertEqual(out["paper_attempt"]["total_count"], 5)

    def test_fill_blank_accepts_synonyms_and_numeric_tolerance(self):
        qs = [
            self.base("fill_blank", "圆周率的符号是 ____。", "π|圆周率|pi"),
            self.base("fill_blank", "圆周率约等于 ____。", "3.14159"),
        ]
        out = self.create_paper(qs)
        paper_id, qids = out["paper_id"], [q["question_id"] for q in out["questions"]]
        res = self.submit(
            {
                "course_id": self.course,
                "paper_id": paper_id,
                "answers": [
                    {"question_id": qids[0], "answer": "圆周率"},
                    {"question_id": qids[1], "answer": "3.14"},
                ],
            }
        )
        attempts = {a["question_id"]: a for a in res["attempts"]}
        self.assertIs(attempts[qids[0]]["is_correct"], True)
        self.assertIs(attempts[qids[1]]["is_correct"], True)

    def test_unreadable_image_answer_requires_user_reinput(self):
        paper_id, qids = self.standard_paper()
        out = self.submit(
            {
                "course_id": self.course,
                "paper_id": paper_id,
                "submission_method": "image",
                "answers": [{"question_id": qids[0], "unreadable": True}],
            },
            expect=(2,),
        )
        self.assertIn("无法可靠识别", out["error"])

    def test_unknown_question_id_is_rejected(self):
        paper_id, qids = self.standard_paper()
        out = self.submit(
            {
                "course_id": self.course,
                "paper_id": paper_id,
                "answers": [{"question_id": "Q9999", "answer": "A"}],
            },
            expect=(2,),
        )
        self.assertIn("Q9999", out["error"])


if __name__ == "__main__":
    unittest.main()
