"""Ticket 01: 课程初始化与存储基座。"""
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

PRD_TABLES = {
    "sources",
    "chapters",
    "knowledge_points",
    "knowledge_relations",
    "papers",
    "questions",
    "paper_attempts",
    "attempts",
    "mastery",
    "update_batches",
    "diagnoses",
}


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "learning_data"

    def tearDown(self):
        self._tmp.cleanup()

    def cli(self, *args, expect=(0,)):
        env = dict(os.environ, LL_DATA_DIR=str(self.data_dir))
        proc = subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            env=env,
        )
        if proc.returncode not in expect:
            self.fail(
                f"exit {proc.returncode} (expected {expect})\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
            )
        return json.loads(proc.stdout) if proc.stdout.strip() else {}


class TestCourseInit(CliTestCase):
    def test_init_creates_course_storage_with_full_schema(self):
        out = self.cli("course", "init", "--name", "计算机网络")
        course_id = out["course"]["course_id"]
        self.assertEqual(course_id, "COURSE001")

        course_dir = self.data_dir / course_id
        self.assertFalse((course_dir / "course.json").exists())
        db = course_dir / "learning.db"
        self.assertTrue(db.is_file())
        self.assertTrue((course_dir / "sources" / "original").is_dir())
        self.assertTrue((course_dir / "markdown").is_dir())

        conn = sqlite3.connect(db)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        self.assertTrue(PRD_TABLES <= tables, PRD_TABLES - tables)

        catalog_db = self.data_dir / "catalog.db"
        self.assertTrue(catalog_db.is_file())
        self.assertFalse((self.data_dir / "catalog.json").exists())
        conn = sqlite3.connect(catalog_db)
        courses = conn.execute("SELECT course_id, name FROM courses").fetchall()
        conn.close()
        self.assertEqual(courses, [("COURSE001", "计算机网络")])

    def test_repeated_init_is_idempotent(self):
        first = self.cli("course", "init", "--name", "计算机网络")
        second = self.cli("course", "init", "--name", "计算机网络")
        self.assertEqual(first["course"]["course_id"], second["course"]["course_id"])
        listing = self.cli("course", "list")
        self.assertEqual(len(listing["courses"]), 1)

    def test_courses_are_isolated_and_listable(self):
        a = self.cli("course", "init", "--name", "计算机网络")["course"]["course_id"]
        b = self.cli("course", "init", "--name", "操作系统")["course"]["course_id"]
        self.assertNotEqual(a, b)
        listing = self.cli("course", "list")
        self.assertEqual({c["course_id"]: c["name"] for c in listing["courses"]},
                         {a: "计算机网络", b: "操作系统"})
        shown = self.cli("course", "show", "--course", a)
        self.assertEqual(shown["course"]["name"], "计算机网络")
        self.assertNotIn("schema_version", shown["course"])
        self.assertIn("data_version", shown["course"])
        # 各自独立的数据库文件
        self.assertTrue((self.data_dir / a / "learning.db").is_file())
        self.assertTrue((self.data_dir / b / "learning.db").is_file())

    def test_unknown_course_is_rejected(self):
        out = self.cli("course", "show", "--course", "COURSE999", expect=(2,))
        self.assertIn("error", out)




if __name__ == "__main__":
    unittest.main()
