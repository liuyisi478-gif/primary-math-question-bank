"""知识点目录维护测试：增删改、级联更新、同级重排、导入合并。

原 test_core.py 测的是已移除的「原卷拆题」功能（pdf_tools / ocr / candidate_detection），
随该功能一起删除；这里改为覆盖现有系统的知识点管理。
"""

from __future__ import annotations

import gc
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from olympiad_bank import db as db_module
from olympiad_bank.db import Database


class KnowledgeManageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_catalog = Path(__file__).resolve().parents[1] / "config" / "knowledge_points.json"

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.catalog = self.root / "knowledge_points.json"
        shutil.copy2(self.real_catalog, self.catalog)
        self._patch = patch.object(db_module, "KNOWLEDGE_CATALOG_PATH", self.catalog)
        self._patch.start()
        self.db = Database(self.root / "test.db")
        self.db.initialize()

    def tearDown(self) -> None:
        self._patch.stop()
        # Windows 上 SQLite 的 -wal/-shm 句柄释放有延迟，清理失败不影响测试结论
        gc.collect()
        try:
            self.temp.cleanup()
        except (PermissionError, OSError):
            pass

    # ---------- 工具 ----------

    def entries(self) -> list[dict]:
        return json.loads(self.catalog.read_text(encoding="utf-8"))["entries"]

    def triples(self) -> set[tuple[str, str, str]]:
        return {(e["level_1"], e["level_2"], e["level_3"]) for e in self.entries()}

    def add_question_with_kp(self, kp: tuple[str, str, str]) -> int:
        conn = sqlite3.connect(self.root / "test.db")
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO standard_import_batches(package_sha256, original_filename, schema_version, "
            "status, source_count, question_count, storage_path) VALUES ('sha','t.zip','1.0','已导入',1,1,'p.zip')"
        )
        batch_id = cur.lastrowid
        cur.execute(
            "INSERT INTO standard_sources(batch_id, external_id, name, original_file_path, year) "
            "VALUES (?,?,?,?,?)",
            (batch_id, "s1", "测试卷", "", 2026),
        )
        source_id = cur.lastrowid
        cur.execute(
            "INSERT INTO standard_questions(batch_id, external_id, source_id, original_number, "
            "stem_markdown, answer_markdown, difficulty, question_type, review_status) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (batch_id, "q1", source_id, "1", "题干", "答案", "基础", "填空题", "待审核"),
        )
        qid = cur.lastrowid
        cur.execute(
            "INSERT INTO standard_question_knowledge(question_id, level_1, level_2, level_3) VALUES (?,?,?,?)",
            (qid, *kp),
        )
        conn.commit()
        conn.close()
        return qid

    def kp_rows(self, qid: int) -> list[tuple]:
        conn = sqlite3.connect(self.root / "test.db")
        rows = conn.execute(
            "SELECT level_1, level_2, level_3 FROM standard_question_knowledge WHERE question_id=?", (qid,)
        ).fetchall()
        conn.close()
        return rows

    # ---------- 新增 ----------

    def test_add_point_increases_catalog(self) -> None:
        before = len(self.entries())
        result = self.db.add_knowledge_point(
            {"level_1": "测试分类", "level_2": "测试二级", "level_3": "测试三级",
             "applicable_grade": "1—2", "default_difficulty": "基础"}
        )
        self.assertEqual(result["total"], before + 1)
        self.assertIn(("测试分类", "测试二级", "测试三级"), self.triples())

    def test_add_rejects_duplicate(self) -> None:
        payload = {"level_1": "测试分类", "level_2": "测试二级", "level_3": "测试三级"}
        self.db.add_knowledge_point(payload)
        with self.assertRaises(ValueError):
            self.db.add_knowledge_point(payload)

    def test_add_requires_all_three_levels(self) -> None:
        with self.assertRaises(ValueError):
            self.db.add_knowledge_point({"level_1": "测试分类", "level_2": "测试二级"})

    # ---------- 改名与级联 ----------

    def test_rename_level3_cascades_to_question_refs(self) -> None:
        kp = ("计算", "整数巧算", "凑整法")
        qid = self.add_question_with_kp(kp)
        self.assertEqual(self.kp_rows(qid), [kp])

        result = self.db.rename_knowledge_point(
            3, {"level_1": kp[0], "level_2": kp[1], "level_3": kp[2]}, "凑整法（改）"
        )
        self.assertEqual(result["affected_questions_rows"], 1)
        self.assertEqual(self.kp_rows(qid), [("计算", "整数巧算", "凑整法（改）")])
        self.assertIn(("计算", "整数巧算", "凑整法（改）"), self.triples())
        self.assertNotIn(kp, self.triples())

    def test_rename_level1_cascades_every_ref_under_it(self) -> None:
        kp = ("计算", "整数巧算", "凑整法")
        qid = self.add_question_with_kp(kp)
        self.db.rename_knowledge_point(1, {"level_1": "计算"}, "计算（改）")
        self.assertEqual(self.kp_rows(qid), [("计算（改）", "整数巧算", "凑整法")])
        # 该一级下所有条目都应改名
        self.assertFalse(any(e["level_1"] == "计算" for e in self.entries()))
        self.assertTrue(any(e["level_1"] == "计算（改）" for e in self.entries()))

    def test_rename_rejects_existing_sibling(self) -> None:
        with self.assertRaises(ValueError):
            self.db.rename_knowledge_point(
                3, {"level_1": "计算", "level_2": "分数巧算", "level_3": "分数加减巧算"}, "分数乘除巧算"
            )

    def test_rename_rejects_same_name(self) -> None:
        with self.assertRaises(ValueError):
            self.db.rename_knowledge_point(
                3, {"level_1": "计算", "level_2": "整数巧算", "level_3": "凑整法"}, "凑整法"
            )

    # ---------- 删除 ----------

    def test_delete_level2_removes_children_and_refs(self) -> None:
        kp = ("计算", "整数巧算", "凑整法")
        qid = self.add_question_with_kp(kp)
        result = self.db.delete_knowledge_point(2, {"level_1": "计算", "level_2": "整数巧算"})
        self.assertGreaterEqual(result["removed_entries"], 5)
        self.assertEqual(result["affected_questions"], 1)
        self.assertEqual(self.kp_rows(qid), [])
        self.assertFalse(any(e["level_2"] == "整数巧算" and e["level_1"] == "计算" for e in self.entries()))

    # ---------- 同级重排 ----------

    def test_reorder_level3(self) -> None:
        before = [e["level_3"] for e in self.entries() if e["level_1"] == "计算" and e["level_2"] == "整数巧算"]
        self.assertGreater(len(before), 1)
        new_order = list(reversed(before))
        self.db.reorder_knowledge_points(3, {"level_1": "计算", "level_2": "整数巧算"}, new_order)
        after = [e["level_3"] for e in self.entries() if e["level_1"] == "计算" and e["level_2"] == "整数巧算"]
        self.assertEqual(after, new_order)

    def test_reorder_level1(self) -> None:
        before: list[str] = []
        for e in self.entries():
            if e["level_1"] not in before:
                before.append(e["level_1"])
        new_order = before[1:] + before[:1]
        total_before = len(self.entries())
        self.db.reorder_knowledge_points(1, {}, new_order)
        self.assertEqual(len(self.entries()), total_before)
        after: list[str] = []
        for e in self.entries():
            if e["level_1"] not in after:
                after.append(e["level_1"])
        self.assertEqual(after, new_order)

    def test_reorder_rejects_incomplete_list(self) -> None:
        with self.assertRaises(ValueError):
            self.db.reorder_knowledge_points(3, {"level_1": "计算", "level_2": "整数巧算"}, ["凑整法"])

    def test_reorder_rejects_unknown_name(self) -> None:
        before = [e["level_3"] for e in self.entries() if e["level_1"] == "计算" and e["level_2"] == "整数巧算"]
        bad = before[:-1] + ["压根不存在的考点"]
        with self.assertRaises(ValueError):
            self.db.reorder_knowledge_points(3, {"level_1": "计算", "level_2": "整数巧算"}, bad)

    # ---------- 导入 ----------

    def test_import_merge_only_adds_new(self) -> None:
        payload = {"entries": [{"level_1": "新分类", "level_2": "新二级", "level_3": "新三级"}]}
        first = self.db.import_knowledge_points(payload, "merge")
        self.assertEqual(first["added"], 1)
        second = self.db.import_knowledge_points(payload, "merge")
        self.assertEqual(second["added"], 0)

    def test_import_rejects_broken_entries(self) -> None:
        with self.assertRaises(ValueError):
            self.db.import_knowledge_points({"entries": [{"level_1": "只有一级"}]}, "merge")

    # ---------- 目录外考点校验 ----------

    def test_unknown_point_is_rejected_when_editing_question(self) -> None:
        qid = self.add_question_with_kp(("计算", "整数巧算", "凑整法"))
        with self.assertRaises(ValueError):
            self.db.update_bank_question(
                qid,
                {
                    "original_number": "1",
                    "question_type": "填空题",
                    "difficulty": "基础",
                    "review_status": "待审核",
                    "stem": "题干",
                    "answer": "答案",
                    "analysis": "",
                    "answer_origin": "原卷",
                    "knowledge_points": [{"level_1": "瞎编", "level_2": "乱造", "level_3": "不存在"}],
                },
            )

    # ---------- 前端约定 ----------

    def test_css_keeps_hidden_rule(self) -> None:
        css = (Path(__file__).resolve().parents[1] / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertIn("[hidden] { display: none !important; }", css)


if __name__ == "__main__":
    unittest.main()
