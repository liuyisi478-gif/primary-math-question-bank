from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from olympiad_bank.backup import create_backup, restore_backup, validate_backup
from olympiad_bank.db import Database
from olympiad_bank.exports import export_paper_docx, export_paper_pdf


class BankWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = Database(self.root / "data" / "题库.db")
        self.db.initialize()
        self.storage = self.root / "imports" / "batch"
        self.storage.mkdir(parents=True)
        self.manifest = {
            "schema_version": "1.0",
            "sources": [{"source_id": "s1", "name": "2026测试学校001", "school_name": "测试学校", "year": 2026}],
            "questions": [
                {
                    "question_id": "q1", "source_id": "s1", "original_number": "1",
                    "question_type": "填空题", "stem": "计算 $\\frac{1}{2}+\\frac{1}{3}$。",
                    "answer": "$\\frac{5}{6}$", "analysis": "通分计算。",
                    "difficulty": "基础", "source_pages": [1], "images": [],
                    "knowledge_points": [{"level_1": "计算", "level_2": "分数巧算", "level_3": "分数加减巧算"}],
                },
                {
                    "question_id": "q2", "source_id": "s1", "original_number": "2",
                    "question_type": "解答题", "stem": "求一个数。", "answer": "42",
                    "analysis": "列式。", "difficulty": "进阶", "source_pages": [1],
                    "images": [], "knowledge_points": [],
                },
            ],
        }
        self.db.import_standard_package(
            package_sha256="a" * 64, original_filename="test.zip", manifest=self.manifest,
            report_json="{}", storage_path=str(self.storage),
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_search_edit_review_and_soft_delete(self) -> None:
        found = self.db.search_bank_questions({"year": 2026, "difficulty": "基础"})
        self.assertEqual(found["total"], 1)
        question_id = found["items"][0]["id"]
        detail = self.db.get_bank_question(question_id)
        self.assertEqual(detail["source_name"], "2026测试学校001")
        self.assertEqual(detail["school_name"], "测试学校")
        self.db.update_bank_question(question_id, {
            "original_number": "1", "question_type": "填空题", "stem": detail["stem_markdown"],
            "answer": detail["answer_markdown"], "analysis": detail["analysis_markdown"],
            "difficulty": "基础", "review_status": "审核通过", "answer_origin": "原卷",
            "knowledge_points": detail["knowledge_points"],
        })
        self.assertEqual(self.db.get_bank_question(question_id)["review_status"], "审核通过")
        self.db.soft_delete_bank_question(question_id)
        self.assertIsNone(self.db.get_bank_question(question_id))

    def test_school_filter_and_old_source_backfill(self) -> None:
        found = self.db.search_bank_questions({"school": "测试学校"})
        self.assertEqual(found["total"], 2)
        self.assertTrue(all(item["school_name"] == "测试学校" for item in found["items"]))
        self.assertEqual(self.db.search_bank_questions({"school": "别的学校"})["total"], 0)
        options = self.db.list_filter_options()
        self.assertIn("测试学校", options["schools"])

        old_db = Database(self.root / "old" / "题库.db")
        old_db.initialize()
        old_manifest = json.loads(json.dumps(self.manifest, ensure_ascii=False))
        old_manifest["sources"][0].pop("school_name")
        old_db.import_standard_package(
            package_sha256="b" * 64, original_filename="old.zip", manifest=old_manifest,
            report_json="{}", storage_path=str(self.storage),
        )
        old_db.initialize()
        self.assertEqual(old_db.search_bank_questions({"school": "测试学校"})["total"], 2)

    def test_assembly_exports_docx_and_pdf(self) -> None:
        ids = [item["id"] for item in self.db.search_bank_questions({"page_size": 10})["items"]]
        paper_id = self.db.create_paper("导出测试")
        self.db.update_paper(paper_id, {"title": "导出测试", "include_answers": True, "question_ids": ids})
        export_dir = self.root / "exports"
        with patch("olympiad_bank.exports.EXPORTS_DIR", export_dir):
            docx_path, _docx_warnings = export_paper_docx(self.db, paper_id)
            pdf_path, pdf_warnings = export_paper_pdf(self.db, paper_id)
        self.assertGreater(docx_path.stat().st_size, 1000)
        self.assertGreater(pdf_path.stat().st_size, 1000)
        self.assertTrue(pdf_warnings)

    def test_backup_is_complete_and_valid(self) -> None:
        backups = self.root / "backups"
        with (
            patch("olympiad_bank.backup.BACKUPS_DIR", backups),
            patch("olympiad_bank.backup.DATA_DIR", self.root / "data"),
            patch("olympiad_bank.backup.DB_PATH", self.db.path),
        ):
            path = create_backup()
            self.assertTrue(validate_backup(path)["valid"])
            self.db.create_paper("备份后新增")
            restore_backup(path)
        restored = Database(self.db.path)
        restored.initialize()
        self.assertEqual(restored.list_papers(), [])


if __name__ == "__main__":
    unittest.main()
