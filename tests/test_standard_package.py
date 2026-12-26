from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from olympiad_bank.db import Database
from olympiad_bank.standard_package import (
    commit_standard_package,
    validate_standard_package,
)


class StandardPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app_root = Path(__file__).resolve().parents[1]
        cls.example_manifest = json.loads(
            (cls.app_root / "examples" / "标准题库包示例" / "manifest.json").read_text(
                encoding="utf-8"
            )
        )

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_zip(self, manifest: dict, extra_files: dict[str, bytes] | None = None) -> Path:
        path = self.root / "package.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2)
            )
            for name, content in (extra_files or {}).items():
                archive.writestr(name, content)
        return path

    def test_example_package_is_valid(self) -> None:
        report = validate_standard_package(self.make_zip(self.example_manifest))
        self.assertTrue(report["valid"], report["errors"])
        self.assertEqual(report["source_count"], 2)
        self.assertEqual(report["question_count"], 3)

    def test_unknown_knowledge_path_is_rejected(self) -> None:
        manifest = json.loads(json.dumps(self.example_manifest, ensure_ascii=False))
        manifest["questions"][0]["knowledge_points"][0]["level_3"] = "不存在的知识点"
        report = validate_standard_package(self.make_zip(manifest))
        self.assertFalse(report["valid"])
        self.assertTrue(any("知识点目录中不存在" in error for error in report["errors"]))

    def test_skill_source_fields_are_accepted_and_checked(self) -> None:
        manifest = json.loads(json.dumps(self.example_manifest, ensure_ascii=False))
        for source in manifest["sources"]:
            source["school_name"] = "工大附中" if source["source_id"] == "s001" else ""
        for question in manifest["questions"]:
            source = next(item for item in manifest["sources"] if item["source_id"] == question["source_id"])
            question["source_name"] = source["name"]
            question["school_name"] = source["school_name"]

        report = validate_standard_package(self.make_zip(manifest))
        self.assertTrue(report["valid"], report["errors"])

        manifest["questions"][0]["school_name"] = "错误学校"
        mismatch = validate_standard_package(self.make_zip(manifest))
        self.assertFalse(mismatch["valid"])
        self.assertTrue(any("school_name 必须与对应题源" in error for error in mismatch["errors"]))

    def test_unsafe_zip_path_is_rejected(self) -> None:
        path = self.make_zip(self.example_manifest, {"../escape.txt": b"blocked"})
        report = validate_standard_package(path)
        self.assertFalse(report["valid"])
        self.assertTrue(any("不安全路径" in error for error in report["errors"]))

    def test_valid_package_enters_pending_review_once(self) -> None:
        path = self.make_zip(self.example_manifest)
        report = validate_standard_package(path)
        db = Database(self.root / "test.db")
        db.initialize()
        imports_dir = self.root / "imports"
        with patch("olympiad_bank.standard_package.STANDARD_IMPORTS_DIR", imports_dir):
            first = commit_standard_package(db, path, "示例.zip", report)
            second = commit_standard_package(db, path, "示例.zip", report)
        self.assertFalse(first["already_imported"])
        self.assertTrue(second["already_imported"])
        self.assertEqual(first["status"], "待审核")
        self.assertEqual(len(db.list_standard_batches()), 1)


if __name__ == "__main__":
    unittest.main()
