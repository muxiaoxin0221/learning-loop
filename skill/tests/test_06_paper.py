"""Ticket 06: 按范围生成试卷。"""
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


class PaperTestCase(unittest.TestCase):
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
        self.source_id = out["source_id"]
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

    def questions(self):
        return [
            {
                "question_type": "single_choice",
                "question_content": "下列哪一项属于局域网？",
                "options": ["A. LAN", "B. WAN", "C. MAN", "D. 以上都不是"],
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "easy",
                "answer": "A",
                "explanation": "局域网即 LAN。",
                "grading_rubric": None,
                "source_references": [{"markdown_path": "markdown/chapter_01.md", "anchor": "网络可以分为局域网"}],
            },
            {
                "question_type": "short_answer",
                "question_content": "简述 OSI 七层模型包含哪些层。",
                "knowledge_point_ids": [self.kp["OSI 七层模型"]],
                "difficulty": "medium",
                "answer": "物理层、数据链路层、网络层、传输层、会话层、表示层、应用层",
                "explanation": "见教材第二章。",
                "grading_rubric": "答出全部七层为答对，缺少任意一层为答错。",
                "source_references": [{"markdown_path": "markdown/chapter_02.md", "anchor": "OSI 模型分为七层"}],
            },
        ]

    def make_payload(self, **overrides):
        payload = {
            "course_id": self.course,
            "title": "第二章测试",
            "scope": {"type": "chapter", "ids": [self.ch2]},
            "params": {
                "count": 2,
                "question_types": ["single_choice", "short_answer"],
                "difficulty": "medium",
                "coverage": "even",
                "mode": "comprehensive",
            },
            "questions": self.questions(),
        }
        payload.update(overrides)
        return payload

    def create(self, payload=None, expect=(0,)):
        return run_cli(
            self.data_dir,
            "paper",
            "create",
            "--json",
            json.dumps(payload or self.make_payload(), ensure_ascii=False),
            expect=expect,
        )


class TestPaperGeneration(PaperTestCase):
    def test_create_paper_with_defaults_and_separate_views(self):
        payload = self.make_payload(params={})
        out = self.create(payload)
        self.assertTrue(out["paper_id"].startswith("P"))
        self.assertEqual(out["paper"]["mode"], "comprehensive")
        self.assertEqual(out["paper"]["params"]["difficulty"], "medium")
        self.assertEqual(out["paper"]["params"]["count"], 2)
        self.assertTrue(out["defaults_applied"])
        self.assertNotIn("max_score", out)

        # 生成试卷时同步落盘 Markdown（试卷与答案各一份）
        paper_md = Path(out["paper_markdown_path"])
        answers_md = Path(out["answers_markdown_path"])
        self.assertTrue(paper_md.is_file())
        self.assertTrue(answers_md.is_file())
        self.assertEqual(paper_md.name, f"{out['paper_id']}.md")
        self.assertEqual(answers_md.name, f"{out['paper_id']}-answers.md")
        self.assertEqual(paper_md.parent.name, "papers")
        paper_text = paper_md.read_text(encoding="utf-8")
        answers_text = answers_md.read_text(encoding="utf-8")
        self.assertIn("下列哪一项属于局域网", paper_text)
        self.assertIn("## 一、单项选择题（共 1 题）", paper_text)
        self.assertIn("## 二、简答题（共 1 题）", paper_text)
        self.assertIn("**1. 下列哪一项属于局域网？**", paper_text)
        self.assertIn("- A. LAN", paper_text)
        self.assertIn("2. 简述 OSI 七层模型包含哪些层。", paper_text)
        self.assertNotIn("**2. 简述 OSI 七层模型包含哪些层。**", paper_text)
        self.assertIn("**答：**", paper_text)
        self.assertNotIn("局域网即 LAN", paper_text)
        self.assertIn("局域网即 LAN", answers_text)
        self.assertIn("- **标准答案：** A", answers_text)
        self.assertIn("- **知识点：** 网络分类", answers_text)
        self.assertIn("- **知识点：** OSI 七层模型", answers_text)
        self.assertNotIn(self.kp["网络分类"], answers_text)
        self.assertIn("缺少任意一层为答错", answers_text)

        qs = out["questions"]
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0]["question_id"][0], "Q")
        self.assertEqual(qs[0]["primary_knowledge_point_id"], self.kp["网络分类"])

        shown = run_cli(
            self.data_dir, "paper", "show", "--course", self.course, "--paper", out["paper_id"]
        )
        for q in shown["questions"]:
            self.assertNotIn("answer", q)
            self.assertNotIn("explanation", q)
            self.assertNotIn("grading_rubric", q)
            self.assertTrue(q["knowledge_point_ids"])
            self.assertNotIn("total_score", q)
        self.assertNotIn("max_score", shown["paper"])

        answers = run_cli(
            self.data_dir, "paper", "answers", "--course", self.course, "--paper", out["paper_id"]
        )
        self.assertEqual(answers["questions"][0]["answer"], "A")
        self.assertIn("grading_rubric", answers["questions"][1])

        exported = run_cli(
            self.data_dir, "paper", "export", "--course", self.course, "--paper", out["paper_id"]
        )
        self.assertIn("下列哪一项属于局域网", exported["paper_markdown"])
        self.assertNotIn("局域网即 LAN", exported["paper_markdown"])
        self.assertIn("局域网即 LAN", exported["answers_markdown"])
        self.assertIn("缺少任意一层为答错", exported["answers_markdown"])
        self.assertEqual(Path(exported["paper_markdown_path"]), paper_md)
        self.assertEqual(Path(exported["answers_markdown_path"]), answers_md)
        self.assertEqual(exported["paper_markdown"], paper_md.read_text(encoding="utf-8"))

    def test_question_must_reference_knowledge_points(self):
        qs = self.questions()
        qs[0]["knowledge_point_ids"] = []
        out = self.create(self.make_payload(questions=qs), expect=(2,))
        self.assertIn("知识点", out["error"])

    def test_unknown_knowledge_point_is_rejected(self):
        qs = self.questions()
        qs[1]["knowledge_point_ids"] = ["K0000000000"]
        out = self.create(self.make_payload(questions=qs), expect=(2,))
        self.assertIn("K0000000000", out["error"])

    def test_composite_question_requires_primary_knowledge_point(self):
        qs = self.questions()
        qs[0]["knowledge_point_ids"] = [self.kp["网络分类"], self.kp["OSI 七层模型"]]
        out = self.create(self.make_payload(questions=qs), expect=(2,))
        self.assertIn("主要", out["error"])
        qs[0]["primary_knowledge_point_id"] = self.kp["网络分类"]
        out = self.create(self.make_payload(questions=qs))
        self.assertEqual(
            out["questions"][0]["primary_knowledge_point_id"], self.kp["网络分类"]
        )

    def test_subjective_question_requires_grading_rubric(self):
        qs = self.questions()
        qs[1]["grading_rubric"] = ""
        out = self.create(self.make_payload(questions=qs), expect=(2,))
        self.assertIn("判定要点", out["error"])

    def test_question_must_trace_to_source_material(self):
        qs = self.questions()
        qs[0]["source_references"] = []
        out = self.create(self.make_payload(questions=qs), expect=(2,))
        self.assertIn("出处", out["error"])

    def test_all_six_question_types_are_supported(self):
        types = [
            "single_choice",
            "multiple_choice",
            "true_false",
            "fill_blank",
            "short_answer",
            "calculation",
        ]
        qs = []
        for i, qtype in enumerate(types):
            qs.append(
                {
                    "question_type": qtype,
                    "question_content": f"题目 {i + 1}",
                    "options": ["A. 1", "B. 2"] if qtype in ("single_choice", "multiple_choice") else None,
                    "knowledge_point_ids": [self.kp["网络分类"]],
                    "difficulty": "medium",
                    "answer": "A",
                    "explanation": "解析",
                    "grading_rubric": "答对/答错判定要点" if qtype in ("short_answer", "calculation") else None,
                    "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
                }
            )
        out = self.create(self.make_payload(questions=qs, params={"count": 6}))
        self.assertEqual({q["question_type"] for q in out["questions"]}, set(types))

    def test_scope_must_exist(self):
        out = self.create(
            self.make_payload(scope={"type": "chapter", "ids": ["CH999"]}), expect=(2,)
        )
        self.assertIn("CH999", out["error"])

    def test_grouped_question_numbers_are_sequential_across_types(self):
        qs = [
            {
                "question_type": "single_choice",
                "question_content": "单选一",
                "options": ["A. 对", "B. 错"],
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "easy",
                "answer": "A",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
            {
                "question_type": "true_false",
                "question_content": "判断一",
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "easy",
                "answer": "对",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
            {
                "question_type": "single_choice",
                "question_content": "单选二",
                "options": ["A. 对", "B. 错"],
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "easy",
                "answer": "A",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
            {
                "question_type": "fill_blank",
                "question_content": "填空一",
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "easy",
                "answer": "答案",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
        ]
        out = self.create(self.make_payload(questions=qs, params={"count": 4}))
        exported = run_cli(
            self.data_dir, "paper", "export", "--course", self.course, "--paper", out["paper_id"]
        )
        paper_md = exported["paper_markdown"]
        self.assertIn("**1. 单选一**", paper_md)
        self.assertIn("**2. 单选二**", paper_md)
        self.assertIn("3. 判断一", paper_md)
        self.assertIn("4. 填空一", paper_md)
        answers_md = exported["answers_markdown"]
        self.assertIn("### 1. 单选一", answers_md)
        self.assertIn("### 2. 单选二", answers_md)
        self.assertIn("### 3. 判断一", answers_md)
        self.assertIn("### 4. 填空一", answers_md)

    def test_question_type_prefixes_are_removed(self):
        qs = self.questions()
        qs[0]["question_content"] = "单选：不属于局域网的是？"
        qs[0]["question_type"] = "single_choice"
        qs[1]["question_content"] = "答：不是题型前缀不应处理"
        extra = [
            {
                "question_type": "true_false",
                "question_content": "判断：这是判断题",
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "easy",
                "answer": "对",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
            {
                "question_type": "fill_blank",
                "question_content": "填空:这是填空题",
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "easy",
                "answer": "答案",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
            {
                "question_type": "short_answer",
                "question_content": "简答：请说明",
                "knowledge_point_ids": [self.kp["网络分类"]],
                "difficulty": "medium",
                "answer": "说明",
                "grading_rubric": "答对要点为正确",
                "source_references": [{"markdown_path": "markdown/chapter_01.md"}],
            },
        ]
        qs = [qs[0]] + extra
        out = self.create(self.make_payload(questions=qs, params={"count": 4}))
        contents = {q["question_type"]: q["question_content"] for q in out["questions"]}
        self.assertEqual(contents["single_choice"], "单选：不属于局域网的是？")
        self.assertEqual(contents["true_false"], "这是判断题")
        self.assertEqual(contents["fill_blank"], "这是填空题")
        self.assertEqual(contents["short_answer"], "简答：请说明")
        exported = run_cli(
            self.data_dir, "paper", "export", "--course", self.course, "--paper", out["paper_id"]
        )
        self.assertNotIn("判断：这是判断题", exported["paper_markdown"])
        self.assertNotIn("填空:这是填空题", exported["paper_markdown"])
        self.assertIn("这是判断题", exported["paper_markdown"])
        self.assertIn("这是填空题", exported["paper_markdown"])


if __name__ == "__main__":
    unittest.main()
