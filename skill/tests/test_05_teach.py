"""Ticket 05: 基于教材的知识讲解（skill 指令边界）。"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEACH = ROOT / "skill" / "ll-teach" / "SKILL.md"


class TestTeachSkillDoc(unittest.TestCase):
    def setUp(self):
        self.assertTrue(TEACH.is_file(), f"缺少 {TEACH}")
        self.text = TEACH.read_text(encoding="utf-8")

    def assertMentions(self, *needles):
        for needle in needles:
            self.assertIn(needle, self.text, f"SKILL.md 缺少约束：{needle}")

    def test_frontmatter_declares_skill_identity(self):
        self.assertTrue(self.text.startswith("---"))
        self.assertIn("name: ll-teach", self.text)

    def test_scope_resolution_covers_all_granularities(self):
        self.assertMentions("整本教材", "章节", "小节", "知识点")

    def test_answers_must_be_grounded_in_textbook_markdown(self):
        self.assertMentions("Markdown", "原始 PDF")

    def test_supplementary_content_must_be_marked(self):
        self.assertMentions("补充信息")

    def test_teach_does_not_write_business_data(self):
        self.assertMentions("不写", "掌握状态")

    def test_missing_scope_is_not_fabricated(self):
        self.assertMentions("不编造")

    def test_quick_check_delegates_to_paper_generate(self):
        self.assertMentions("ll-paper-generate", "3～5 题", "专项")


if __name__ == "__main__":
    unittest.main()
