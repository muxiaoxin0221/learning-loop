"""Ticket 14: Skill 打包为最小可执行 zip。"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_SCRIPT = ROOT / "scripts" / "package_skill.sh"
PACKAGE_ROOT = "ai-learning-loop"
SPECIALIST_SKILLS = (
    "ll-parse",
    "ll-teach",
    "ll-paper-generate",
    "ll-paper-grade",
    "ll-diagnose",
)
RUNTIME_SKILL = "ll-runtime"


def package(output: Path) -> None:
    proc = subprocess.run(
        ["bash", str(PACKAGE_SCRIPT), "--output", str(output)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"exit {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )


class TestPackageSkillZip(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.zip_path = self.tmp / "skill.zip"
        package(self.zip_path)
        with zipfile.ZipFile(self.zip_path) as zf:
            self.names = [n for n in zf.namelist() if not n.endswith("/")]
            self.contents = {n: zf.read(n) for n in self.names}

    def tearDown(self):
        self._tmp.cleanup()

    def test_contains_specialist_skill_docs(self):
        self.assertIn(f"{PACKAGE_ROOT}/{RUNTIME_SKILL}/SKILL.md", self.names)
        for skill in SPECIALIST_SKILLS:
            self.assertIn(f"{PACKAGE_ROOT}/{skill}/SKILL.md", self.names)

    def test_skills_are_discoverable_as_separate_directories(self):
        # Skill 根目录自身不能有 SKILL.md，否则 Pi 不会再递归发现子目录里的专业 Skill。
        self.assertNotIn(f"{PACKAGE_ROOT}/SKILL.md", self.names)
        skill_dirs = {
            name[len(PACKAGE_ROOT) + 1 : -len("/SKILL.md")]
            for name in self.names
            if name.endswith("/SKILL.md")
        }
        self.assertEqual(skill_dirs, {RUNTIME_SKILL, *SPECIALIST_SKILLS})

    def test_shared_runtime_scripts_are_packaged_once(self):
        # 共享脚本只打包一份放在 ll-runtime/scripts/，业务 Skill 用相对路径复用。
        for script in ("cli.py", "store.py", "papers.py"):
            self.assertIn(f"{PACKAGE_ROOT}/{RUNTIME_SKILL}/scripts/{script}", self.names)
        scripts = sorted(n for n in self.names if "/scripts/" in n)
        self.assertTrue(scripts)
        for name in scripts:
            self.assertTrue(
                name.startswith(f"{PACKAGE_ROOT}/{RUNTIME_SKILL}/scripts/"), name
            )
            self.assertTrue(name.endswith(".py"), name)
            self.assertFalse(Path(name).name.startswith("test_"), name)
        for skill in SPECIALIST_SKILLS:
            doc = self.contents[f"{PACKAGE_ROOT}/{skill}/SKILL.md"].decode("utf-8")
            self.assertIn("../ll-runtime/scripts/cli.py", doc)

    def test_excludes_tests_and_caches(self):
        for name in self.names:
            self.assertNotIn("__pycache__", name)
            self.assertNotIn("/tests/", name)
            self.assertFalse(name.endswith(".pyc"), name)
            self.assertFalse(Path(name).name.startswith("test_"), name)

    def test_manifest_lists_every_file_and_matches_content(self):
        manifest_name = f"{PACKAGE_ROOT}/MANIFEST.json"
        self.assertIn(manifest_name, self.names)
        manifest = json.loads(self.contents[manifest_name].decode("utf-8"))
        self.assertEqual(manifest["name"], PACKAGE_ROOT)
        self.assertTrue(manifest.get("version"))

        listed = {entry["path"]: entry for entry in manifest["files"]}
        payload = {n.removeprefix(f"{PACKAGE_ROOT}/") for n in self.names} - {"MANIFEST.json"}
        self.assertEqual(set(listed), payload)

        for rel, entry in listed.items():
            data = self.contents[f"{PACKAGE_ROOT}/{rel}"]
            self.assertEqual(entry["size"], len(data), rel)
            self.assertEqual(
                entry["sha256"], hashlib.sha256(data).hexdigest(), rel
            )

    def test_packaging_is_reproducible(self):
        second = self.tmp / "skill-2.zip"
        package(second)
        with zipfile.ZipFile(second) as zf:
            second_names = [n for n in zf.namelist() if not n.endswith("/")]
            second_contents = {n: zf.read(n) for n in second_names}
        self.assertEqual(second_names, self.names)
        for name in self.names:
            self.assertEqual(second_contents[name], self.contents[name], name)
        self.assertEqual(second.read_bytes(), self.zip_path.read_bytes())

    def test_extracted_package_runs_cli(self):
        target = self.tmp / "install"
        with zipfile.ZipFile(self.zip_path) as zf:
            zf.extractall(target)
        cli = target / PACKAGE_ROOT / RUNTIME_SKILL / "scripts" / "cli.py"
        data_dir = target / "learning_data"
        env = dict(os.environ, LL_DATA_DIR=str(data_dir))
        proc = subprocess.run(
            [sys.executable, str(cli), "course", "init", "--name", "计算机网络"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["course"]["name"], "计算机网络")


if __name__ == "__main__":
    unittest.main()
