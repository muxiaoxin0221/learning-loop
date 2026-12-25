"""Ticket 04: 教材增量更新。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skill" / "scripts" / "cli.py"

CH1 = "# 第一章 概述\n\n## 1.1 基本概念\n\n网络可以分为局域网、城域网和广域网。\n"
CH2 = "# 第二章 体系结构\n\nOSI 模型分为七层。\n"
CH1_UPDATED = (
    "# 第一章 概述\n\n## 1.1 基本概念\n\n"
    "网络可以分为局域网、城域网和广域网。\n\n新增段落：网络协议是通信规则的集合。\n"
)


def run_cli(data_dir, *args, expect=(0,)):
    env = dict(os.environ, LL_DATA_DIR=str(data_dir))
    proc = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=env)
    assert proc.returncode in expect, (
        f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


class UpdateTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "learning_data"
        self.course = run_cli(self.data_dir, "course", "init", "--name", "计算机网络")["course"][
            "course_id"
        ]
        self.original = self.tmp / "network.txt"
        self.original.write_text("v1", encoding="utf-8")
        ingest = {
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
                    "title": "概述",
                    "markdown": CH1,
                    "sections": [],
                },
                {
                    "number": "2",
                    "title": "体系结构",
                    "markdown": CH2,
                    "sections": [],
                },
            ],
        }
        out = run_cli(
            self.data_dir, "source", "ingest", "--json", json.dumps(ingest, ensure_ascii=False)
        )
        self.source_id = out["source_id"]
        self.ch1 = out["chapters"][0]["chapter_id"]
        self.ch2 = out["chapters"][1]["chapter_id"]

        kps = {
            "course_id": self.course,
            "knowledge_points": [
                {
                    "chapter_id": self.ch1,
                    "name": "网络分类",
                    "description": "网络可以分为局域网、城域网和广域网",
                    "markdown_anchor": "网络可以分为局域网",
                    "extraction_confidence": 0.9,
                },
                {
                    "chapter_id": self.ch2,
                    "name": "OSI 七层模型",
                    "description": "OSI 模型分为七层",
                    "markdown_anchor": "OSI 模型分为七层",
                    "extraction_confidence": 0.9,
                },
            ],
        }
        kp_out = run_cli(self.data_dir, "kp", "add", "--json", json.dumps(kps, ensure_ascii=False))
        self.kp = {k["name"]: k["knowledge_id"] for k in kp_out["created"]}

    def tearDown(self):
        self._tmp.cleanup()

    def update_payload(self, chapters, kps=None, **extra):
        payload = {
            "course_id": self.course,
            "source_id": self.source_id,
            "source": {"filename": "network.txt", "original_path": str(self.original)},
            "chapters": chapters,
            "knowledge_points": kps or [],
        }
        payload.update(extra)
        return payload

    def update(self, payload, expect=(0,)):
        return run_cli(
            self.data_dir, "source", "update", "--json", json.dumps(payload, ensure_ascii=False),
            expect=expect,
        )

    def chapter_rows(self):
        return run_cli(self.data_dir, "source", "chapters", "--course", self.course)["chapters"]


class TestIncrementalUpdate(UpdateTestCase):
    def test_unchanged_source_reports_no_change_and_is_idempotent(self):
        out = self.update(self.update_payload([
            {"number": "1", "title": "概述", "markdown": CH1},
            {"number": "2", "title": "体系结构", "markdown": CH2},
        ]))
        self.assertFalse(out["changed"])
        self.assertIsNone(out["update_batch_id"])
        self.assertEqual(out["summary"]["chapters"]["added"], [])
        self.assertEqual(out["summary"]["chapters"]["modified"], [])

    def test_modified_chapter_is_updated_and_unchanged_chapter_keeps_ids(self):
        self.original.write_text("v2", encoding="utf-8")
        out = self.update(
            self.update_payload(
                [
                    {
                        "number": "1",
                        "title": "概述",
                        "markdown": CH1_UPDATED,
                    },
                    {
                        "number": "2",
                        "title": "体系结构",
                        "markdown": CH2,
                    },
                ],
                kps=[
                    {
                        "chapter_number": "1",
                        "name": "网络协议",
                        "description": "网络协议是通信规则的集合",
                        "markdown_anchor": "网络协议是通信规则",
                        "extraction_confidence": 0.9,
                    },
                    {
                        "chapter_number": "2",
                        "name": "OSI 七层模型",
                        "description": "OSI 模型分为七层",
                        "markdown_anchor": "OSI 模型分为七层",
                        "extraction_confidence": 0.9,
                    },
                ],
            )
        )
        self.assertTrue(out["changed"])
        self.assertEqual(len(out["summary"]["chapters"]["modified"]), 1)
        self.assertEqual(out["summary"]["chapters"]["modified"][0]["number"], "1")
        self.assertEqual(out["summary"]["chapters"]["added"], [])
        self.assertEqual(out["summary"]["chapters"]["removed"], [])
        self.assertTrue(out["update_batch_id"])

        cdir = self.data_dir / self.course
        self.assertIn("新增段落", (cdir / "markdown" / "chapter_01.md").read_text(encoding="utf-8"))
        # 未变化章节内容与章节 ID 不变
        self.assertEqual((cdir / "markdown" / "chapter_02.md").read_text(encoding="utf-8"), CH2)
        rows = {r["number"]: r for r in self.chapter_rows()}
        self.assertEqual(rows["1"]["chapter_id"], self.ch1)
        self.assertEqual(rows["2"]["chapter_id"], self.ch2)

        # 历史源文件保留，新源文件另存
        originals = sorted(p.name for p in (cdir / "sources" / "original").iterdir())
        self.assertEqual(len(originals), 2)

        # 未变化章节下的知识点 ID 保留，新增知识点入索引
        kps = run_cli(self.data_dir, "kp", "list", "--course", self.course)["knowledge_points"]
        by_name = {k["name"]: k["knowledge_id"] for k in kps}
        self.assertEqual(by_name["OSI 七层模型"], self.kp["OSI 七层模型"])
        self.assertIn("网络协议", by_name)

    def test_removed_knowledge_point_is_logically_deleted_and_still_traceable(self):
        self.original.write_text("v2", encoding="utf-8")
        out = self.update(
            self.update_payload(
                [
                    {"number": "1", "title": "概述", "markdown": CH1},
                    {"number": "2", "title": "体系结构", "markdown": CH2},
                ],
                kps=[
                    {
                        "chapter_number": "2",
                        "name": "OSI 七层模型",
                        "description": "OSI 模型分为七层",
                        "markdown_anchor": "OSI 模型分为七层",
                        "extraction_confidence": 0.9,
                    }
                ],
            )
        )
        deleted = out["summary"]["knowledge_points"]["deleted"]
        self.assertEqual([d["name"] for d in deleted], ["网络分类"])
        shown = run_cli(
            self.data_dir, "kp", "show", "--course", self.course, "--knowledge", self.kp["网络分类"]
        )["knowledge_point"]
        self.assertEqual(shown["status"], "deleted")
        active = run_cli(
            self.data_dir, "kp", "list", "--course", self.course, "--status", "active"
        )["knowledge_points"]
        self.assertNotIn("网络分类", {k["name"] for k in active})

    def test_split_requires_confirmation_then_links_new_ids_to_history(self):
        self.original.write_text("v2", encoding="utf-8")
        split_units = [
            {
                "chapter_number": "1",
                "name": "局域网分类",
                "description": "局域网是覆盖较小的网络",
                "markdown_anchor": "网络可以分为局域网",
                "extraction_confidence": 0.9,
                "split_from": [self.kp["网络分类"]],
            },
            {
                "chapter_number": "1",
                "name": "城域网广域网分类",
                "description": "城域网和广域网覆盖更大范围",
                "markdown_anchor": "城域网和广域网覆盖更大范围",
                "extraction_confidence": 0.9,
                "split_from": [self.kp["网络分类"]],
            },
            {
                "chapter_number": "2",
                "name": "OSI 七层模型",
                "description": "OSI 模型分为七层",
                "markdown_anchor": "OSI 模型分为七层",
                "extraction_confidence": 0.9,
            },
        ]
        chapters = [
            {"number": "1", "title": "概述", "markdown": CH1},
            {"number": "2", "title": "体系结构", "markdown": CH2},
        ]

        pending = self.update(self.update_payload(chapters, kps=split_units), expect=(3,))
        self.assertTrue(pending["needs_confirmation"])
        self.assertTrue(pending["proposals"])
        # 未确认前不落库
        active = run_cli(
            self.data_dir, "kp", "list", "--course", self.course, "--status", "active"
        )["knowledge_points"]
        self.assertEqual({k["name"] for k in active}, {"网络分类", "OSI 七层模型"})

        confirmed = self.update(
            self.update_payload(chapters, kps=split_units, confirmed=True)
        )
        self.assertFalse(confirmed["needs_confirmation"])
        kps = run_cli(self.data_dir, "kp", "list", "--course", self.course)["knowledge_points"]
        by_name = {k["name"]: k for k in kps}
        self.assertEqual(by_name["网络分类"]["status"], "deleted")
        for name in ("局域网分类", "城域网广域网分类"):
            self.assertNotIn(by_name[name]["knowledge_id"], (self.kp["网络分类"],))
            self.assertEqual(by_name[name]["split_from"], [self.kp["网络分类"]])
        # 历史知识点仍可查，且新知识点已入索引
        self.assertEqual(confirmed["summary"]["knowledge_points"]["added"][0]["kind"], "split")

    def test_merge_requires_confirmation_and_records_relation(self):
        # 先加两个可被合并的知识点
        extra = run_cli(
            self.data_dir,
            "kp",
            "add",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "knowledge_points": [
                        {
                            "chapter_id": self.ch2,
                            "name": "OSI 模型层次",
                            "description": "OSI 模型分为七层",
                            "markdown_anchor": "OSI 模型分为七层",
                            "extraction_confidence": 0.9,
                        },
                        {
                            "chapter_id": self.ch2,
                            "name": "OSI 七层名称",
                            "description": "物理层到应用层",
                            "markdown_anchor": "OSI 模型分为七层",
                            "extraction_confidence": 0.9,
                        },
                    ],
                },
                ensure_ascii=False,
            ),
        )
        ids = {k["name"]: k["knowledge_id"] for k in extra["created"]}
        self.original.write_text("v2", encoding="utf-8")
        chapters = [
            {"number": "1", "title": "概述", "markdown": CH1},
            {"number": "2", "title": "体系结构", "markdown": CH2},
        ]
        merged = {
            "chapter_number": "2",
            "name": "OSI 模型总览",
            "description": "OSI 模型分为七层的整体说明",
            "markdown_anchor": "OSI 模型分为七层",
            "extraction_confidence": 0.9,
            "merged_from": [ids["OSI 模型层次"], ids["OSI 七层名称"]],
        }
        kps = [
            {
                "chapter_number": "1",
                "name": "网络分类",
                "description": "网络可以分为局域网、城域网和广域网",
                "markdown_anchor": "网络可以分为局域网",
                "extraction_confidence": 0.9,
            },
            merged,
        ]
        pending = self.update(self.update_payload(chapters, kps=kps), expect=(3,))
        self.assertTrue(pending["needs_confirmation"])
        confirmed = self.update(self.update_payload(chapters, kps=kps, confirmed=True))
        self.assertTrue(confirmed["changed"])
        kps_after = {
            k["name"]: k
            for k in run_cli(self.data_dir, "kp", "list", "--course", self.course)["knowledge_points"]
        }
        self.assertEqual(
            set(kps_after["OSI 模型总览"]["merged_from"]),
            {ids["OSI 模型层次"], ids["OSI 七层名称"]},
        )
        self.assertEqual(kps_after["OSI 模型层次"]["status"], "deleted")
        relations = run_cli(
            self.data_dir, "kp", "relations", "--course", self.course
        )["relations"]
        types = {r["relation_type"] for r in relations}
        self.assertIn("merged_from", types)

    def test_dry_run_shows_summary_without_writing(self):
        self.original.write_text("v2", encoding="utf-8")
        chapters = [
            {"number": "1", "title": "概述", "markdown": CH1_UPDATED},
            {"number": "2", "title": "体系结构", "markdown": CH2},
        ]
        out = self.update(self.update_payload(chapters, dry_run=True))
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["summary"]["chapters"]["modified"][0]["number"], "1")
        cdir = self.data_dir / self.course
        self.assertNotIn("新增段落", (cdir / "markdown" / "chapter_01.md").read_text(encoding="utf-8"))

    def test_auto_detected_split_requires_confirmation(self):
        # 不显式给 split_from，仅靠内容相似度识别「一拆多」
        old_desc = "OSI 七层模型包括物理层数据链路层网络层传输层会话层表示层应用层"
        extra = run_cli(
            self.data_dir,
            "kp",
            "add",
            "--json",
            json.dumps(
                {
                    "course_id": self.course,
                    "knowledge_points": [
                        {
                            "chapter_id": self.ch2,
                            "name": "OSI 模型",
                            "description": old_desc,
                            "markdown_anchor": "OSI 模型分为七层",
                            "extraction_confidence": 0.9,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
        )
        old_id = extra["created"][0]["knowledge_id"]
        self.original.write_text("v2", encoding="utf-8")
        chapters = [
            {"number": "1", "title": "概述", "markdown": CH1},
            {"number": "2", "title": "体系结构", "markdown": CH2},
        ]
        kps = [
            {
                "chapter_number": "1",
                "name": "网络分类",
                "description": "网络可以分为局域网、城域网和广域网",
                "markdown_anchor": "网络可以分为局域网",
                "extraction_confidence": 0.9,
            },
            {
                "chapter_number": "2",
                "name": "OSI 底层",
                "description": "OSI 七层模型包括物理层数据链路层网络层传输层",
                "markdown_anchor": "OSI 模型分为七层",
                "extraction_confidence": 0.9,
            },
            {
                "chapter_number": "2",
                "name": "OSI 高层",
                "description": "OSI 七层模型包括会话层表示层应用层",
                "markdown_anchor": "OSI 模型分为七层",
                "extraction_confidence": 0.9,
            },
        ]
        pending = self.update(self.update_payload(chapters, kps=kps), expect=(3,))
        self.assertTrue(pending["needs_confirmation"])
        kinds = {p["kind"] for p in pending["proposals"]}
        self.assertIn("split", kinds)
        self.assertIn(old_id, json.dumps(pending["proposals"]))


if __name__ == "__main__":
    unittest.main()
