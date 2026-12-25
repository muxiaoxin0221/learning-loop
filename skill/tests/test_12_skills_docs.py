"""Ticket 12: 各专业 Skill 文档契约。"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "skill"
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import cli  # noqa: E402


def known_commands() -> set[tuple[str, str]]:
    parser = cli.build_parser()
    pairs = set()
    for action in parser._actions:
        if hasattr(action, "choices") and isinstance(action.choices, dict):
            for group, sub in action.choices.items():
                for sub_action in sub._actions:
                    if hasattr(sub_action, "choices") and isinstance(sub_action.choices, dict):
                        for name in sub_action.choices:
                            pairs.add((group, name))
    return pairs


class TestSpecialistSkillDocs(unittest.TestCase):
    def read(self, name: str) -> str:
        path = SKILL_DIR / name / "SKILL.md"
        self.assertTrue(path.is_file(), f"缺少 {path}")
        return path.read_text(encoding="utf-8")

    def test_all_specialist_skills_declare_write_boundary(self):
        expectations = {
            "ll-parse": ["只写自己负责的数据"],
            "ll-teach": ["不写任何业务数据"],
            "ll-paper-generate": ["只写 Paper"],
            "ll-paper-grade": ["只写 Attempt"],
            "ll-diagnose": ["只写 Mastery 与诊断记录"],
        }
        for name, needles in expectations.items():
            text = self.read(name)
            self.assertIn(f"name: {name}", text)
            for needle in needles:
                self.assertIn(needle, text, f"{name} 缺少写边界说明：{needle}")

    def test_parse_doc_covers_quality_gate_and_incremental_update(self):
        text = self.read("ll-parse")
        for needle in ("quality_report", "low", "暂停", "confirmed", "逻辑删除", "不虚构位置", "回复用户", "不要直接贴 CLI 返回的 JSON", "不要汇报幂等验证"):
            self.assertIn(needle, text, needle)

    def test_paper_generate_doc_covers_types_defaults_and_variants(self):
        text = self.read("ll-paper-generate")
        for needle in ("单选", "多选", "判断", "填空", "简答", "计算", "默认值", "primary_knowledge_point_id", "3～5 题", "grading_rubric", "前置门禁", "不要自行解析教材", "不要自动调用 `ll-parse`"):
            self.assertIn(needle, text, needle)

    def test_paper_grade_doc_covers_low_confidence_and_versions(self):
        text = self.read("ll-paper-grade")
        for needle in ("pending_review", "unreadable", "判定要点", "is_correct", "版本", "error_cause_certainty", "diagnose"):
            self.assertIn(needle, text, needle)

    def test_diagnose_doc_covers_levels_and_evidence_rules(self):
        text = self.read("ll-diagnose")
        for needle in ("unassessed", "weak", "basic", "mastered", "pending_review", "primary_knowledge_point_id", "未评估的知识点不能被当作已掌握", "report_markdown", "固定输出格式"):
            self.assertIn(needle, text, needle)

    def test_all_docs_reference_real_cli_commands(self):
        known = known_commands()
        for name in ("ll-parse", "ll-paper-generate", "ll-paper-grade", "ll-diagnose"):
            text = self.read(name)
            for match in re.finditer(r"cli\.py\s+([a-z]+)\s+([a-z]+)", text):
                pair = (match.group(1), match.group(2))
                # paper/attempt 等命令用过简写如 `paper answers`，这里仍要求真实存在
                self.assertIn(pair, known, f"{name} 引用了不存在的命令：{' '.join(pair)}")
            self.assertIn("cli.py", text)


if __name__ == "__main__":
    unittest.main()
