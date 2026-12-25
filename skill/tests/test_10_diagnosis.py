"""Ticket 10: 学习掌握诊断。"""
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
CH2 = "# 第二章 体系结构\n\nOSI 模型分为七层。\n"


def run_cli(data_dir, *args, expect=(0,)):
    env = dict(os.environ, LL_DATA_DIR=str(data_dir))
    proc = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=env)
    assert proc.returncode in expect, (
        f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


class DiagnosisCase(unittest.TestCase):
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
                {"number": "1", "title": "概述", "markdown": CH1},
                {"number": "2", "title": "体系结构", "markdown": CH2},
            ],
        }
        out = run_cli(self.data_dir, "source", "ingest", "--json", json.dumps(ingest, ensure_ascii=False))
        self.ch1 = out["chapters"][0]["chapter_id"]
        self.ch2 = out["chapters"][1]["chapter_id"]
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
                },
                {
                    "chapter_id": self.ch1,
                    "name": "网络协议",
                    "description": "网络协议是通信规则的集合",
                    "markdown_path": "markdown/chapter_01.md",
                    "markdown_anchor": "网络协议",
                    "extraction_confidence": 0.9,
                },
                {
                    "chapter_id": self.ch2,
                    "name": "OSI 七层模型",
                    "description": "OSI 模型分为七层",
                    "markdown_path": "markdown/chapter_02.md",
                    "markdown_anchor": "OSI 模型分为七层",
                    "extraction_confidence": 0.9,
                },
            ],
        }
        kp_out = run_cli(self.data_dir, "kp", "add", "--json", json.dumps(kps, ensure_ascii=False))
        self.kp = {k["name"]: k["knowledge_id"] for k in kp_out["created"]}

    def tearDown(self):
        self._tmp.cleanup()

    def question(self, kp_id, difficulty, content, qtype="single_choice", **extra):
        item = {
            "question_type": qtype,
            "question_content": content,
            "options": ["A. 对", "B. 错"] if qtype in ("single_choice", "multiple_choice") else None,
            "knowledge_point_ids": [kp_id],
            "difficulty": difficulty,
            "answer": "A",
            "explanation": "解析",
            "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
        }
        item.update(extra)
        return item

    def make_paper(self, questions):
        out = run_cli(
            self.data_dir,
            "paper",
            "create",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "title": "诊断用卷",
                    "scope": {"type": "course", "ids": [self.course]},
                    "params": {"count": len(questions)},
                    "questions": questions,
                },
                ensure_ascii=False,
            ),
        )
        return out["paper_id"], [q["question_id"] for q in out["questions"]]

    def submit(self, paper_id, answers):
        out = run_cli(
            self.data_dir,
            "answer",
            "submit",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_id": paper_id,
                    "answers": [{"question_id": q, "answer": a} for q, a in answers.items()],
                },
                ensure_ascii=False,
            ),
        )
        return out["paper_attempt"]["paper_attempt_id"]

    def diagnose(self, paper_attempt_id=None):
        payload = {"course_id": self.course}
        if paper_attempt_id:
            payload["paper_attempt_id"] = paper_attempt_id
        return run_cli(
            self.data_dir,
            "diagnose",
            "run",
            "--json",
            json.dumps(payload, ensure_ascii=False),
        )

    def mastery_map(self):
        out = run_cli(self.data_dir, "mastery", "show", "--course", self.course)
        return {m["knowledge_id"]: m for m in out["mastery"]}


class TestMasteryDiagnosis(DiagnosisCase):
    def test_four_mastery_levels_and_chapter_rollup(self):
        qs = [
            self.question(self.kp["网络分类"], "easy", "简单题1"),
            self.question(self.kp["网络分类"], "medium", "中等题1"),
            self.question(self.kp["网络分类"], "hard", "困难题1"),
            self.question(self.kp["网络协议"], "easy", "简单题2"),
        ]
        paper_id, qids = self.make_paper(qs)
        pa = self.submit(paper_id, {q: "A" for q in qids})
        out = self.diagnose(pa)

        statuses = {k["knowledge_id"]: k["status"] for k in out["knowledge_points"]}
        self.assertEqual(statuses[self.kp["网络分类"]], "mastered")
        self.assertEqual(statuses[self.kp["网络协议"]], "weak")
        self.assertEqual(statuses[self.kp["OSI 七层模型"]], "unassessed")
        self.assertEqual(out["paper_attempt_id"], pa)
        self.assertTrue(out["diagnosis_id"].startswith("D"))

        # 章节汇总：未评估知识点不能被当作已掌握
        chapters = {c["chapter_id"]: c for c in out["chapters"]}
        self.assertNotEqual(chapters[self.ch1]["status"], "mastered")
        self.assertEqual(chapters[self.ch2]["status"], "unassessed")
        self.assertEqual(chapters[self.ch1]["counts"]["mastered"], 1)
        self.assertEqual(chapters[self.ch1]["counts"]["weak"], 1)

        # 薄弱知识点及其教材定位
        weak_ids = {w["knowledge_id"] for w in out["weak_knowledge_points"]}
        self.assertIn(self.kp["网络协议"], weak_ids)
        weak = [w for w in out["weak_knowledge_points"] if w["knowledge_id"] == self.kp["网络协议"]][0]
        self.assertEqual(weak["chapter_id"], self.ch1)
        self.assertEqual(weak["markdown_path"], "markdown/chapter_01.md")
        self.assertTrue(weak["markdown_anchor"])
        self.assertTrue(weak["suggestion"])
        unassessed_ids = {u["knowledge_id"] for u in out["unassessed_knowledge_points"]}
        self.assertIn(self.kp["OSI 七层模型"], unassessed_ids)

        # 诊断结果可追溯到答题证据，且不重复输出批改明细
        evidence = next(
            k for k in out["knowledge_points"] if k["knowledge_id"] == self.kp["网络分类"]
        )["evidence"]
        self.assertEqual(len(evidence), 3)
        self.assertTrue(all(e["attempt_id"].startswith("ATT") for e in evidence))
        self.assertNotIn("grading_details", out)

        # 落库并可查询
        mastery = self.mastery_map()
        self.assertEqual(mastery[self.kp["网络分类"]]["status"], "mastered")
        self.assertEqual(mastery[self.kp["网络协议"]]["status"], "weak")

    def test_pending_review_is_not_counted_until_confirmed(self):
        qs = [
            self.question(self.kp["网络分类"], "easy", "简单题"),
            self.question(self.kp["网络分类"], "medium", "中等题"),
            self.question(self.kp["网络分类"], "hard", "困难题"),
        ]
        paper_id, qids = self.make_paper(qs)
        pa = self.submit(paper_id, {q: "A" for q in qids})
        payload = {
            "course_id": self.course,
            "paper_attempt_id": pa,
            "grades": [
                {
                    "question_id": qids[2],
                    "is_correct": True,
                    "grading_basis": "存疑",
                    "confidence": 0.4,
                    "status": "pending_review",
                    "note": "待确认",
                }
            ],
        }
        run_cli(
            self.data_dir, "grade", "record", "--json", json.dumps(payload, ensure_ascii=False)
        )
        statuses = {k["knowledge_id"]: k["status"] for k in self.diagnose(pa)["knowledge_points"]}
        self.assertEqual(statuses[self.kp["网络分类"]], "basic")

        run_cli(
            self.data_dir,
            "grade",
            "review",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_attempt_id": pa,
                    "question_id": qids[2],
                    "confirmed": True,
                    "is_correct": True,
                },
                ensure_ascii=False,
            ),
        )
        statuses = {k["knowledge_id"]: k["status"] for k in self.diagnose(pa)["knowledge_points"]}
        self.assertEqual(statuses[self.kp["网络分类"]], "mastered")

    def test_latest_attempt_per_question_counts_once(self):
        paper_id, qids = self.make_paper(
            [
                self.question(self.kp["网络分类"], "easy", "简单题"),
                self.question(self.kp["网络分类"], "medium", "中等题"),
            ]
        )
        pa = self.submit(paper_id, {qids[0]: "A", qids[1]: "A"})
        statuses = {k["knowledge_id"]: k["status"] for k in self.diagnose(pa)["knowledge_points"]}
        self.assertEqual(statuses[self.kp["网络分类"]], "basic")

        # 同一题重新批改为错误：只保留最近一次有效结果，降级
        run_cli(
            self.data_dir,
            "grade",
            "record",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_attempt_id": pa,
                    "grades": [
                        {"question_id": qids[1], "is_correct": False, "grading_basis": "复评改判为错"}
                    ],
                },
                ensure_ascii=False,
            ),
        )
        statuses = {k["knowledge_id"]: k["status"] for k in self.diagnose(pa)["knowledge_points"]}
        self.assertEqual(statuses[self.kp["网络分类"]], "weak")

    def test_composite_question_only_counts_primary_knowledge_point(self):
        composite = self.question(
            self.kp["网络分类"], "hard", "综合题", primary_knowledge_point_id=self.kp["网络分类"]
        )
        composite["knowledge_point_ids"] = [self.kp["网络分类"], self.kp["OSI 七层模型"]]
        paper_id, qids = self.make_paper([composite])
        pa = self.submit(paper_id, {qids[0]: "A"})
        out = self.diagnose(pa)
        statuses = {k["knowledge_id"]: k["status"] for k in out["knowledge_points"]}
        self.assertNotEqual(statuses[self.kp["网络分类"]], "unassessed")
        self.assertEqual(statuses[self.kp["OSI 七层模型"]], "unassessed")
        evidence = next(
            k for k in out["knowledge_points"] if k["knowledge_id"] == self.kp["OSI 七层模型"]
        )["evidence"]
        self.assertEqual(evidence, [])

    def test_rules_are_configurable_and_recompute_without_touching_attempts(self):
        paper_id, qids = self.make_paper(
            [self.question(self.kp["网络分类"], "easy", "简单题")]
        )
        pa = self.submit(paper_id, {qids[0]: "A"})
        before = self.diagnose(pa)
        self.assertEqual(
            {k["knowledge_id"]: k["status"] for k in before["knowledge_points"]}[
                self.kp["网络分类"]
            ],
            "weak",
        )

        run_cli(
            self.data_dir,
            "course",
            "config",
            "--course",
            self.course,
            "--json",
            json.dumps({"mastery": {"levels": {"basic": {"easy": 1, "medium": 0}}}}),
        )
        after = self.diagnose(pa)
        self.assertEqual(
            {k["knowledge_id"]: k["status"] for k in after["knowledge_points"]}[
                self.kp["网络分类"]
            ],
            "basic",
        )
        # 原始答题记录未被修改
        attempts = run_cli(
            self.data_dir, "attempt", "show", "--course", self.course, "--paper-attempt", pa
        )["attempts"]
        self.assertIs(attempts[0]["is_correct"], True)
        self.assertEqual(attempts[0]["grading_status"], "graded")


    def test_repeated_diagnosis_has_identical_fixed_report_format(self):
        paper_id, qids = self.make_paper(
            [self.question(self.kp["网络分类"], "easy", "简单题")]
        )
        pa = self.submit(paper_id, {qids[0]: "A"})
        first = self.diagnose(pa)
        second = self.diagnose(pa)
        self.assertEqual(first["diagnosis_id"], second["diagnosis_id"])
        self.assertEqual(first["evaluated_at"], second["evaluated_at"])
        self.assertEqual(first["report_markdown"], second["report_markdown"])
        report = first["report_markdown"]
        for heading in (
            "## 诊断结果",
            "### 章节掌握情况",
            "### 知识点掌握情况",
            "### 重点复习（掌握不足）",
            "### 尚未评估",
        ):
            self.assertIn(heading, report, heading)

    def test_diagnosis_triggered_automatically_after_subjective_grading(self):
        qs = [
            self.question(self.kp["网络分类"], "easy", "简单题"),
            self.question(
                self.kp["网络分类"],
                "medium",
                "简单题二",
                qtype="short_answer",
                grading_rubric="答出要点为答对，否则为答错",
            ),
        ]
        paper_id, qids = self.make_paper(qs)
        pa = self.submit(paper_id, {qids[0]: "A", qids[1]: "局域网"})
        out = run_cli(
            self.data_dir,
            "grade",
            "record",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "paper_attempt_id": pa,
                    "grades": [
                        {
                            "question_id": qids[1],
                            "is_correct": True,
                            "grading_basis": "答出要点",
                            "confidence": 0.9,
                            "status": "graded",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
        )
        self.assertIsNotNone(out["diagnosis"])
        self.assertEqual(
            {k["knowledge_id"]: k["status"] for k in out["diagnosis"]["knowledge_points"]}[
                self.kp["网络分类"]
            ],
            "basic",
        )
        self.assertEqual(self.mastery_map()[self.kp["网络分类"]]["status"], "basic")


if __name__ == "__main__":
    unittest.main()
