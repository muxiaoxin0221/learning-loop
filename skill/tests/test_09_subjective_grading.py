"""Ticket 09: 主观题批改与低置信度处理。"""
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


class SubjectiveGradingCase(unittest.TestCase):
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
        self.kp_id = run_cli(
            self.data_dir, "kp", "add", "--json", json.dumps(kps, ensure_ascii=False)
        )["created"][0]["knowledge_id"]

        qs = [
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
            },
            {
                "question_type": "short_answer",
                "question_content": "简述网络的三种分类。",
                "knowledge_point_ids": [self.kp_id],
                "difficulty": "medium",
                "total_score": 10,
                "answer": "局域网、城域网、广域网",
                "explanation": "解析",
                "grading_rubric": "三种各 3 分，表达 1 分。",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
            {
                "question_type": "calculation",
                "question_content": "计算某网络地址的广播地址。",
                "knowledge_point_ids": [self.kp_id],
                "difficulty": "hard",
                "total_score": 10,
                "answer": "192.168.1.255",
                "explanation": "解析",
                "grading_rubric": "公式 3 分，过程 4 分，结果 3 分。",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
        ]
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
                    "params": {"count": 3},
                    "questions": qs,
                },
                ensure_ascii=False,
            ),
        )
        self.paper_id = paper["paper_id"]
        self.q_single, self.q_short, self.q_calc = [q["question_id"] for q in paper["questions"]]
        submitted = run_cli(
            self.data_dir,
            "answer",
            "submit",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_id": self.paper_id,
                    "answers": [
                        {"question_id": self.q_single, "answer": "A"},
                        {"question_id": self.q_short, "answer": "局域网和城域网"},
                        {"question_id": self.q_calc, "answer": "192.168.1.0"},
                    ],
                },
                ensure_ascii=False,
            ),
        )
        self.pa = submitted["paper_attempt"]["paper_attempt_id"]

    def tearDown(self):
        self._tmp.cleanup()

    def record(self, grades, expect=(0,)):
        return run_cli(
            self.data_dir,
            "grade",
            "record",
            "--json",
            json.dumps(
                {"course_id": self.course, "paper_attempt_id": self.pa, "grades": grades},
                ensure_ascii=False,
            ),
            expect=expect,
        )

    def review(self, payload, expect=(0,)):
        payload = {"course_id": self.course, "paper_attempt_id": self.pa, **payload}
        return run_cli(
            self.data_dir,
            "grade",
            "review",
            "--json",
            json.dumps(payload, ensure_ascii=False),
            expect=expect,
        )

    def show(self):
        return run_cli(
            self.data_dir, "attempt", "show", "--course", self.course, "--paper-attempt", self.pa
        )


class TestSubjectiveGrading(SubjectiveGradingCase):
    def test_record_partial_scores_with_basis_and_confidence(self):
        out = self.record(
            [
                {
                    "question_id": self.q_short,
                    "score": 7,
                    "grading_basis": "答出两种得 6 分，表达 1 分",
                    "confidence": 0.85,
                    "status": "graded",
                    "error_cause": "incomplete",
                    "error_cause_certainty": "certain",
                },
                {
                    "question_id": self.q_calc,
                    "score": 3,
                    "grading_basis": "只写出公式，未计算",
                    "confidence": 0.6,
                    "status": "graded",
                    "error_cause": "calculation",
                    "error_cause_certainty": "certain",
                },
            ]
        )
        grades = {g["question_id"]: g for g in out["grades"]}
        self.assertEqual(grades[self.q_short]["score"], 7)
        self.assertEqual(grades[self.q_short]["confidence"], 0.85)
        self.assertEqual(grades[self.q_short]["grading_status"], "graded")
        self.assertEqual(out["paper_attempt"]["status"], "graded")
        self.assertEqual(out["paper_attempt"]["total_score"], 15)
        self.assertEqual(out["paper_attempt"]["max_score"], 25)

        attempts = {a["question_id"]: a for a in self.show()["attempts"]}
        self.assertEqual(attempts[self.q_short]["grading_basis"], "答出两种得 6 分，表达 1 分")
        self.assertEqual(attempts[self.q_short]["error_cause"], "incomplete")
        self.assertEqual(attempts[self.q_short]["error_cause_certainty"], "certain")

    def test_pending_review_records_provisional_score_and_note(self):
        out = self.record(
            [
                {
                    "question_id": self.q_short,
                    "score": 6,
                    "grading_basis": "处于评分要点边界",
                    "confidence": 0.4,
                    "status": "pending_review",
                    "note": "表达有歧义，需用户确认",
                    "error_cause": "incomplete",
                    "error_cause_certainty": "uncertain",
                },
                {
                    "question_id": self.q_calc,
                    "score": 8,
                    "grading_basis": "过程正确，结果小数位不同",
                    "confidence": 0.9,
                    "status": "graded",
                },
            ]
        )
        grades = {g["question_id"]: g for g in out["grades"]}
        short = grades[self.q_short]
        self.assertEqual(short["grading_status"], "pending_review")
        self.assertTrue(short["provisional"])
        self.assertEqual(short["score"], 6)
        self.assertIn("需用户确认", short["grading_basis"])
        self.assertEqual(out["paper_attempt"]["status"], "pending_review")

        attempts = {a["question_id"]: a for a in self.show()["attempts"]}
        self.assertEqual(attempts[self.q_short]["grading_status"], "pending_review")
        self.assertEqual(attempts[self.q_short]["confidence"], 0.4)

    def test_unknown_error_cause_is_marked_uncertain(self):
        out = self.record(
            [
                {
                    "question_id": self.q_short,
                    "score": 4,
                    "grading_basis": "要点缺失",
                    "confidence": 0.7,
                    "status": "graded",
                },
                {
                    "question_id": self.q_calc,
                    "score": 0,
                    "grading_basis": "结果错误",
                    "confidence": 0.7,
                    "status": "graded",
                    "error_cause": "unknown",
                },
            ]
        )
        grades = {g["question_id"]: g for g in out["grades"]}
        for qid in (self.q_short, self.q_calc):
            self.assertEqual(grades[qid]["error_cause_certainty"], "uncertain")
            self.assertEqual(grades[qid]["error_cause"], "unknown")

    def test_regrading_creates_new_version_without_overwriting_history(self):
        self.record(
            [
                {"question_id": self.q_short, "score": 5, "grading_basis": "初评", "confidence": 0.6},
                {"question_id": self.q_calc, "score": 5, "grading_basis": "初评", "confidence": 0.6},
            ]
        )
        out = self.record(
            [
                {"question_id": self.q_short, "score": 8, "grading_basis": "复评", "confidence": 0.9},
            ]
        )
        self.assertEqual(out["paper_attempt"]["total_score"], 18)
        versions = [a for a in self.show()["attempts"] if a["question_id"] == self.q_short]
        # 提交时建的第 1 版 + 初评第 2 版 + 复评第 3 版，历史全部保留
        self.assertEqual(len(versions), 3)
        latest = [a for a in versions if a["is_latest"]]
        self.assertEqual(len(latest), 1)
        self.assertEqual(latest[0]["version"], 3)
        self.assertEqual(latest[0]["score"], 8)
        by_version = {a["version"]: a for a in versions}
        self.assertEqual(by_version[1]["grading_status"], "pending_grading")
        self.assertEqual(by_version[2]["score"], 5)
        self.assertEqual(by_version[2]["grading_basis"], "初评")

    def test_review_confirms_pending_review_and_updates_status(self):
        self.record(
            [
                {
                    "question_id": self.q_short,
                    "score": 6,
                    "grading_basis": "边界分",
                    "confidence": 0.4,
                    "status": "pending_review",
                    "note": "待确认",
                },
                {"question_id": self.q_calc, "score": 8, "grading_basis": "正确", "confidence": 0.9},
            ]
        )
        out = self.review({"question_id": self.q_short, "confirmed": True, "final_score": 9})
        self.assertEqual(out["grading_status"], "graded")
        self.assertEqual(out["score"], 9)
        self.assertEqual(out["paper_attempt"]["status"], "graded")
        self.assertEqual(out["paper_attempt"]["total_score"], 22)
        versions = [a for a in self.show()["attempts"] if a["question_id"] == self.q_short]
        self.assertEqual(len(versions), 3)
        by_version = {a["version"]: a for a in versions}
        self.assertEqual(by_version[2]["grading_status"], "pending_review")
        latest = [a for a in versions if a["is_latest"]][0]
        self.assertEqual(latest["grading_status"], "graded")
        self.assertEqual(latest["score"], 9)
        self.assertIn("确认", latest["grading_basis"])

    def test_review_without_confirmation_is_rejected(self):
        self.record(
            [
                {
                    "question_id": self.q_short,
                    "score": 6,
                    "grading_basis": "边界分",
                    "status": "pending_review",
                },
                {"question_id": self.q_calc, "score": 8, "grading_basis": "正确"},
            ]
        )
        out = self.review({"question_id": self.q_short}, expect=(2,))
        self.assertIn("确认", out["error"])

    def test_score_out_of_range_and_foreign_question_are_rejected(self):
        out = self.record([{"question_id": self.q_short, "score": 99}], expect=(2,))
        self.assertIn("得分超出范围", out["error"])
        out = self.record([{"question_id": "Q9999", "score": 1}], expect=(2,))
        self.assertIn("Q9999", out["error"])


if __name__ == "__main__":
    unittest.main()
