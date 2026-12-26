from __future__ import annotations

import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import KNOWLEDGE_CATALOG_PATH


def load_knowledge_catalog(path: Path | None = None) -> list[dict]:
    """读取三级知识点目录。目录是唯一来源，编辑端与筛选端都必须以它为准。"""
    path = path or KNOWLEDGE_CATALOG_PATH
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries: list[dict] = []
    for item in payload.get("entries", []):
        entry = {
            "level_1": str(item["level_1"]),
            "level_2": str(item["level_2"]),
            "level_3": str(item["level_3"]),
        }
        for key in ("typical_question", "applicable_grade", "default_difficulty"):
            if item.get(key):
                entry[key] = str(item[key])
        entries.append(entry)
    return entries


def load_knowledge_payload(path: Path | None = None) -> dict:
    """读取完整目录文件，保留 catalog_version / source_name 等元信息。"""
    path = path or KNOWLEDGE_CATALOG_PATH
    if not path.is_file():
        return {"catalog_version": "1.0", "source_name": "", "entries": []}
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.setdefault("entries", [])
    return payload


def save_knowledge_payload(payload: dict, path: Path | None = None) -> None:
    """写回目录文件。写前留一份 .bak，避免误操作丢失目录。"""
    path = path or KNOWLEDGE_CATALOG_PATH
    if path.is_file():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    path.write_text(text + "\n", encoding="utf-8")


def knowledge_catalog_set(path: Path | None = None) -> set[tuple[str, str, str]]:
    return {(e["level_1"], e["level_2"], e["level_3"]) for e in load_knowledge_catalog(path)}


SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS standard_import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    package_sha256 TEXT NOT NULL UNIQUE,
    original_filename TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '待审核',
    source_count INTEGER NOT NULL,
    question_count INTEGER NOT NULL,
    report_json TEXT NOT NULL DEFAULT '{}',
    storage_path TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS standard_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES standard_import_batches(id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    name TEXT NOT NULL,
    school_name TEXT NOT NULL DEFAULT '',
    year INTEGER,
    original_file_path TEXT,
    UNIQUE(batch_id, external_id)
);

CREATE TABLE IF NOT EXISTS standard_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES standard_import_batches(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES standard_sources(id) ON DELETE RESTRICT,
    external_id TEXT NOT NULL,
    original_number TEXT NOT NULL,
    question_type TEXT NOT NULL DEFAULT '',
    stem_markdown TEXT NOT NULL DEFAULT '',
    answer_markdown TEXT NOT NULL DEFAULT '',
    analysis_markdown TEXT NOT NULL DEFAULT '',
    difficulty TEXT NOT NULL DEFAULT '',
    source_pages_json TEXT NOT NULL DEFAULT '[]',
    review_status TEXT NOT NULL DEFAULT '待审核',
    answer_origin TEXT NOT NULL DEFAULT '原卷',
    deleted_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(batch_id, external_id)
);

CREATE TABLE IF NOT EXISTS standard_question_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL REFERENCES standard_questions(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS standard_question_knowledge (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL REFERENCES standard_questions(id) ON DELETE CASCADE,
    level_1 TEXT NOT NULL,
    level_2 TEXT NOT NULL,
    level_3 TEXT NOT NULL,
    UNIQUE(question_id, level_1, level_2, level_3)
);

CREATE TABLE IF NOT EXISTS papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '未命名试卷',
    include_answers INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS paper_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES standard_questions(id) ON DELETE RESTRICT,
    sort_order INTEGER NOT NULL,
    UNIQUE(paper_id, question_id)
);

CREATE INDEX IF NOT EXISTS idx_standard_questions_review ON standard_questions(review_status);
CREATE INDEX IF NOT EXISTS idx_standard_questions_difficulty ON standard_questions(difficulty);
CREATE INDEX IF NOT EXISTS idx_standard_questions_source ON standard_questions(source_id);
CREATE INDEX IF NOT EXISTS idx_standard_knowledge_levels ON standard_question_knowledge(level_1, level_2, level_3);
CREATE INDEX IF NOT EXISTS idx_standard_question_images_question ON standard_question_images(question_id);
CREATE INDEX IF NOT EXISTS idx_standard_questions_deleted ON standard_questions(deleted_at);
CREATE INDEX IF NOT EXISTS idx_standard_questions_type ON standard_questions(question_type);
CREATE INDEX IF NOT EXISTS idx_paper_items_question ON paper_items(question_id);
"""


def _unpack_knowledge(item: dict) -> dict:
    """把 SQL 里聚合的考点字符串还原成结构化列表，让列表页能直接显示考点。"""
    raw = item.pop("knowledge_packed", "") or ""
    points: list[dict] = []
    for chunk in raw.split("\x1e"):
        if not chunk:
            continue
        parts = chunk.split("\x1f")
        if len(parts) == 3:
            points.append(
                {"level_1": parts[0], "level_2": parts[1], "level_3": parts[2]}
            )
    item["knowledge_points"] = points
    return item


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._ensure_column(conn, "standard_sources", "year", "INTEGER")
            self._ensure_column(conn, "standard_sources", "school_name", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "standard_questions", "answer_origin", "TEXT NOT NULL DEFAULT '原卷'")
            self._ensure_column(conn, "standard_questions", "deleted_at", "TEXT")
            self._ensure_column(conn, "standard_questions", "updated_at", "TEXT")
            self._ensure_column(conn, "papers", "export_options", "TEXT NOT NULL DEFAULT '{}'")
            conn.execute(
                "UPDATE standard_questions SET updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)"
            )
            for source_id, source_name in conn.execute(
                "SELECT id, name FROM standard_sources WHERE TRIM(COALESCE(school_name, '')) = ''"
            ):
                school_name = self._infer_school_name(source_name)
                if school_name:
                    conn.execute(
                        "UPDATE standard_sources SET school_name=? WHERE id=?",
                        (school_name, source_id),
                    )
        self.relocate_stored_paths()

    def relocate_stored_paths(self) -> dict:
        """把记录里的绝对路径重定位到当前 data 目录。

        整个目录被搬到别的位置（换盘、换电脑、换文件夹）后，数据库里存的
        老绝对路径会全部失效，图片读不出来。这里按 standard_imports 之后的
        相对部分重新拼接，能让题库在新位置自动恢复。
        """
        marker = "standard_imports"
        data_root = Path(self.path).resolve().parent
        stats = {"fixed": 0, "missing": 0, "untouched": 0}
        targets = [
            ("standard_question_images", "stored_path"),
            ("standard_sources", "original_file_path"),
            ("standard_import_batches", "storage_path"),
            ("documents", "stored_path"),
            ("pages", "image_path"),
            ("question_images", "image_path"),
        ]
        # 不单独遗留一个 sqlite3 连接；Windows 会因此一直锁住 db/-wal 文件，
        # 影响备份恢复、临时测试数据库清理和换机迁移。
        probe = sqlite3.connect(self.path)
        try:
            existing_tables = {
                row[0] for row in probe.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        finally:
            probe.close()
        with self.connect() as conn:
            for table, column in targets:
                if table not in existing_tables:
                    continue
                try:
                    rows = conn.execute(f"SELECT id, {column} FROM {table}").fetchall()
                except sqlite3.OperationalError:
                    continue
                for row in rows:
                    old = row[column]
                    if not old:
                        continue
                    normalized = str(old).replace("\\", "/")
                    index = normalized.find(marker)
                    if index < 0:
                        stats["untouched"] += 1
                        continue
                    candidate = data_root / Path(normalized[index:])
                    new_value = str(candidate)
                    if new_value == str(old):
                        stats["untouched"] += 1
                        continue
                    if candidate.exists():
                        conn.execute(
                            f"UPDATE {table} SET {column} = ? WHERE id = ?", (new_value, row["id"])
                        )
                        stats["fixed"] += 1
                    else:
                        stats["missing"] += 1
        return stats

    @staticmethod
    def _ensure_column(
        conn: sqlite3.Connection, table: str, column: str, definition: str
    ) -> None:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def find_standard_batch_by_sha(self, sha256: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM standard_import_batches WHERE package_sha256 = ?",
                (sha256,),
            ).fetchone()
        return dict(row) if row else None

    def list_standard_batches(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT b.id, b.original_filename, b.schema_version, b.status, b.source_count,
                       b.question_count, b.imported_at,
                       (SELECT COUNT(*) FROM standard_questions q
                          WHERE q.batch_id = b.id AND q.deleted_at IS NULL) AS alive_count,
                       (SELECT COUNT(*) FROM standard_questions q
                          WHERE q.batch_id = b.id AND q.deleted_at IS NULL
                            AND q.review_status = '审核通过') AS approved_count
                FROM standard_import_batches b
                ORDER BY b.id DESC
                """
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            alive = item["alive_count"]
            approved = item["approved_count"]
            # 状态随审核进度走，不再恒为「待审核」
            if alive == 0:
                item["status"] = "已清空"
            elif approved >= alive:
                item["status"] = "已审核"
            elif approved:
                item["status"] = f"审核中 {approved}/{alive}"
            else:
                item["status"] = "待审核"
            result.append(item)
        return result

    def import_standard_package(
        self,
        *,
        package_sha256: str,
        original_filename: str,
        manifest: dict,
        report_json: str,
        storage_path: str,
    ) -> dict:
        existing = self.find_standard_batch_by_sha(package_sha256)
        if existing:
            return {**existing, "already_imported": True}

        with self.connect() as conn:
            batch_cursor = conn.execute(
                """
                INSERT INTO standard_import_batches
                    (package_sha256, original_filename, schema_version, status,
                     source_count, question_count, report_json, storage_path)
                VALUES (?, ?, ?, '待审核', ?, ?, ?, ?)
                """,
                (
                    package_sha256,
                    original_filename,
                    manifest["schema_version"],
                    len(manifest["sources"]),
                    len(manifest["questions"]),
                    report_json,
                    storage_path,
                ),
            )
            batch_id = int(batch_cursor.lastrowid)
            source_ids: dict[str, int] = {}
            for source in manifest["sources"]:
                original_file = source.get("original_file")
                stored_file = str(Path(storage_path) / original_file) if original_file else None
                cursor = conn.execute(
                    """
                    INSERT INTO standard_sources
                        (batch_id, external_id, name, school_name, year, original_file_path)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        source["source_id"],
                        source["name"],
                        source.get("school_name", ""),
                        source.get("year") or self._infer_year(source["name"]),
                        stored_file,
                    ),
                )
                source_ids[source["source_id"]] = int(cursor.lastrowid)

            for question in manifest["questions"]:
                cursor = conn.execute(
                    """
                    INSERT INTO standard_questions
                        (batch_id, source_id, external_id, original_number,
                         question_type, stem_markdown, answer_markdown,
                         analysis_markdown, difficulty, source_pages_json,
                         answer_origin)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        source_ids[question["source_id"]],
                        question["question_id"],
                        question["original_number"],
                        question.get("question_type", ""),
                        question.get("stem", ""),
                        question.get("answer", ""),
                        question.get("analysis", ""),
                        question.get("difficulty", ""),
                        json.dumps(question.get("source_pages", []), ensure_ascii=False),
                        question.get("answer_origin") or (
                            "原卷" if question.get("answer") or question.get("analysis") else "无答案"
                        ),
                    ),
                )
                question_id = int(cursor.lastrowid)
                for order, relative_path in enumerate(question.get("images", [])):
                    conn.execute(
                        """
                        INSERT INTO standard_question_images
                            (question_id, relative_path, stored_path, sort_order)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            question_id,
                            relative_path,
                            str(Path(storage_path) / relative_path),
                            order,
                        ),
                    )
                for knowledge in question.get("knowledge_points", []):
                    conn.execute(
                        """
                        INSERT INTO standard_question_knowledge
                            (question_id, level_1, level_2, level_3)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            question_id,
                            knowledge["level_1"],
                            knowledge["level_2"],
                            knowledge["level_3"],
                        ),
                    )
        batch = self.find_standard_batch_by_sha(package_sha256)
        assert batch is not None
        return {**batch, "already_imported": False}

    @staticmethod
    def _infer_year(name: str) -> int | None:
        match = re.search(r"(?:19|20)\d{2}", name)
        return int(match.group()) if match else None

    @staticmethod
    def _infer_school_name(name: str) -> str:
        """从“2026年工大附中001”一类卷名中提取学校名；不明确时留空。"""
        value = re.sub(r"^\s*(?:19|20)\d{2}年?\s*", "", str(name or ""))
        if value == str(name or "").strip():
            return ""
        value = re.sub(r"\s*(?:[-_ ]?(?:第)?\d{3}(?:套|卷)?)\s*$", "", value)
        return value.strip(" -_—")

    def duplicate_question_keys(self, manifest: dict) -> list[str]:
        """返回与正式题库冲突的“题源 + 原题号”。"""
        source_names = {s["source_id"]: s["name"] for s in manifest.get("sources", [])}
        keys = {(source_names.get(q.get("source_id"), ""), q.get("original_number", "")) for q in manifest.get("questions", [])}
        if not keys:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT ss.name, sq.original_number
                FROM standard_questions sq
                JOIN standard_sources ss ON ss.id = sq.source_id
                WHERE sq.deleted_at IS NULL
                """
            ).fetchall()
        existing = {(row["name"], row["original_number"]) for row in rows}
        return [f"{name} / 第 {number} 题" for name, number in sorted(keys & existing)]

    def dashboard_stats(self) -> dict:
        with self.connect() as conn:
            question_count = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL"
            ).fetchone()[0]
            source_count = conn.execute("SELECT COUNT(*) FROM standard_sources").fetchone()[0]
            pending_count = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL AND review_status != '审核通过'"
            ).fetchone()[0]
            knowledge_count = conn.execute(
                "SELECT COUNT(DISTINCT level_1 || char(31) || level_2 || char(31) || level_3) FROM standard_question_knowledge"
            ).fetchone()[0]
            approved_count = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL AND review_status = '审核通过'"
            ).fetchone()[0]
            needs_fix_count = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL AND review_status = '需要修改'"
            ).fetchone()[0]
            papers_count = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
            untagged_count = conn.execute(
                """
                SELECT COUNT(*) FROM standard_questions q
                WHERE q.deleted_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM standard_question_knowledge k WHERE k.question_id = q.id)
                """
            ).fetchone()[0]
        return {
            "question_count": question_count,
            "source_count": source_count,
            "pending_count": pending_count,
            "approved_count": approved_count,
            "needs_fix_count": needs_fix_count,
            "knowledge_count": knowledge_count,
            "papers_count": papers_count,
            "untagged_count": untagged_count,
        }

    def list_filter_options(self) -> dict:
        with self.connect() as conn:
            sources = [dict(row) for row in conn.execute(
                "SELECT DISTINCT name, school_name, year FROM standard_sources ORDER BY year DESC, name"
            )]
            schools = [row[0] for row in conn.execute(
                "SELECT DISTINCT school_name FROM standard_sources WHERE TRIM(school_name) != '' ORDER BY school_name"
            )]
            types = [row[0] for row in conn.execute(
                "SELECT DISTINCT question_type FROM standard_questions WHERE question_type != '' ORDER BY question_type"
            )]
            batches = [dict(row) for row in conn.execute(
                "SELECT id, original_filename FROM standard_import_batches ORDER BY id DESC"
            )]
        return {
            "sources": sources,
            "schools": schools,
            "question_types": types,
            "batches": batches,
            # 考点下拉以全量目录为准，只有已用考点会导致没标注过的考点选不到。
            "knowledge_points": load_knowledge_catalog(),
        }

    def knowledge_catalog(self) -> dict:
        """返回全量三级目录树，以及每个考点已关联的题目数，供编辑端联动选择与覆盖率统计。"""
        entries = load_knowledge_catalog()
        tree: dict[str, dict[str, list[str]]] = {}
        for item in entries:
            tree.setdefault(item["level_1"], {}).setdefault(item["level_2"], []).append(item["level_3"])
        with self.connect() as conn:
            counts: dict[tuple[str, str, str], int] = {}
            for row in conn.execute(
                """
                SELECT k.level_1, k.level_2, k.level_3, COUNT(DISTINCT k.question_id) AS n
                FROM standard_question_knowledge k
                JOIN standard_questions q ON q.id = k.question_id AND q.deleted_at IS NULL
                GROUP BY k.level_1, k.level_2, k.level_3
                """
            ):
                counts[(row["level_1"], row["level_2"], row["level_3"])] = row["n"]
            total_questions = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL"
            ).fetchone()[0]
            untagged = conn.execute(
                """
                SELECT COUNT(*) FROM standard_questions q
                WHERE q.deleted_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM standard_question_knowledge k WHERE k.question_id = q.id)
                """
            ).fetchone()[0]
        levels = [
            {
                "level_1": level_1,
                "children": [
                    {"level_2": level_2, "level_3_list": level_3_list}
                    for level_2, level_3_list in children.items()
                ],
            }
            for level_1, children in tree.items()
        ]
        flat = [
            {**item, "question_count": counts.get((item["level_1"], item["level_2"], item["level_3"]), 0)}
            for item in entries
        ]
        used = sum(1 for item in entries if item["level_3"] and counts.get((item["level_1"], item["level_2"], item["level_3"]), 0) > 0)
        return {
            "total": len(entries),
            "used": used,
            "levels": levels,
            "entries": flat,
            "question_count": total_questions,
            "untagged_questions": untagged,
        }

    # ===== 知识点目录维护（增删改、导入导出）=====

    def knowledge_manage_data(self) -> dict:
        """管理页用的目录树：三级都带题数，叶子带典型题/年级/难度。"""
        payload = load_knowledge_payload()
        entries = load_knowledge_catalog()
        with self.connect() as conn:
            leaf_counts = {
                (r["level_1"], r["level_2"], r["level_3"]): r["n"]
                for r in conn.execute(
                    """
                    SELECT k.level_1, k.level_2, k.level_3, COUNT(DISTINCT k.question_id) AS n
                    FROM standard_question_knowledge k
                    JOIN standard_questions q ON q.id = k.question_id AND q.deleted_at IS NULL
                    GROUP BY k.level_1, k.level_2, k.level_3
                    """
                )
            }
            l2_counts = {
                (r["level_1"], r["level_2"]): r["n"]
                for r in conn.execute(
                    """
                    SELECT k.level_1, k.level_2, COUNT(DISTINCT k.question_id) AS n
                    FROM standard_question_knowledge k
                    JOIN standard_questions q ON q.id = k.question_id AND q.deleted_at IS NULL
                    GROUP BY k.level_1, k.level_2
                    """
                )
            }
            l1_counts = {
                r["level_1"]: r["n"]
                for r in conn.execute(
                    """
                    SELECT k.level_1, COUNT(DISTINCT k.question_id) AS n
                    FROM standard_question_knowledge k
                    JOIN standard_questions q ON q.id = k.question_id AND q.deleted_at IS NULL
                    GROUP BY k.level_1
                    """
                )
            }
            untagged = conn.execute(
                """
                SELECT COUNT(*) FROM standard_questions q
                WHERE q.deleted_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM standard_question_knowledge k WHERE k.question_id = q.id)
                """
            ).fetchone()[0]
        grouped: dict[str, dict[str, list[dict]]] = {}
        for item in entries:
            grouped.setdefault(item["level_1"], {}).setdefault(item["level_2"], []).append(item)
        tree: list[dict] = []
        for level_1, children in grouped.items():
            l2_nodes = []
            for level_2, leaves in children.items():
                l2_nodes.append(
                    {
                        "level_2": level_2,
                        "question_count": l2_counts.get((level_1, level_2), 0),
                        "children": [
                            {
                                **leaf,
                                "question_count": leaf_counts.get(
                                    (leaf["level_1"], leaf["level_2"], leaf["level_3"]), 0
                                ),
                            }
                            for leaf in leaves
                        ],
                    }
                )
            tree.append(
                {
                    "level_1": level_1,
                    "question_count": l1_counts.get(level_1, 0),
                    "children": l2_nodes,
                }
            )
        return {
            "total": len(entries),
            "used": sum(1 for v in leaf_counts.values() if v > 0),
            "untagged_questions": untagged,
            "catalog_version": payload.get("catalog_version", "1.0"),
            "source_name": payload.get("source_name", ""),
            "tree": tree,
            "level_1_list": list(grouped.keys()),
            "level_2_list": sorted({e["level_2"] for e in entries}),
        }

    def add_knowledge_point(self, payload: dict) -> dict:
        l1 = str(payload.get("level_1", "")).strip()
        l2 = str(payload.get("level_2", "")).strip()
        l3 = str(payload.get("level_3", "")).strip()
        if not (l1 and l2 and l3):
            raise ValueError("一级、二级、三级考点都必须填写。")
        data = load_knowledge_payload()
        entries = data.get("entries", [])
        if any(
            e["level_1"] == l1 and e["level_2"] == l2 and e["level_3"] == l3 for e in entries
        ):
            raise ValueError(f"考点「{l1} › {l2} › {l3}」已存在。")
        entry = {"level_1": l1, "level_2": l2, "level_3": l3}
        for key in ("typical_question", "applicable_grade", "default_difficulty"):
            value = str(payload.get(key, "") or "").strip()
            if value:
                entry[key] = value
        entries.append(entry)
        data["entries"] = entries
        save_knowledge_payload(data)
        return {"ok": True, "entry": entry, "total": len(entries)}

    def rename_knowledge_point(self, level: int, target: dict, new_name: str) -> dict:
        """改名并级联更新已标注的题目，避免目录与数据库对不上成为脏数据。"""
        new_name = str(new_name or "").strip()
        if not new_name:
            raise ValueError("新名称不能为空。")
        if level not in (1, 2, 3):
            raise ValueError("层级无效。")
        l1 = str(target.get("level_1", "")).strip()
        l2 = str(target.get("level_2", "")).strip()
        l3 = str(target.get("level_3", "")).strip()
        field = f"level_{level}"
        data = load_knowledge_payload()
        entries = data.get("entries", [])
        old_name = l1 if level == 1 else l2 if level == 2 else l3

        def in_scope(e: dict) -> bool:
            if level >= 1 and e["level_1"] != l1:
                return False
            if level >= 2 and e["level_2"] != l2:
                return False
            if level >= 3 and e["level_3"] != l3:
                return False
            return e[field] == old_name

        matched_idx = [i for i, e in enumerate(entries) if in_scope(e)]
        if not matched_idx:
            raise ValueError("没有找到要改名的考点。")
        if new_name == old_name:
            raise ValueError("新名称与原名称相同。")
        # 同级重名检查：只看同一父节点下的其他条目
        others = [e for i, e in enumerate(entries) if i not in set(matched_idx)]
        if level == 1:
            conflict = any(e["level_1"] == new_name for e in others)
        elif level == 2:
            conflict = any(e["level_1"] == l1 and e["level_2"] == new_name for e in others)
        else:
            conflict = any(
                e["level_1"] == l1 and e["level_2"] == l2 and e["level_3"] == new_name
                for e in others
            )
        if conflict:
            raise ValueError(f"「{new_name}」在这一层已经存在，请换一个名字。")
        for i in matched_idx:
            entries[i][field] = new_name
        data["entries"] = entries
        save_knowledge_payload(data)
        # 级联更新数据库引用
        clauses = []
        params: list[object] = []
        if level >= 1:
            clauses.append("level_1 = ?")
            params.append(l1)
        if level >= 2:
            clauses.append("level_2 = ?")
            params.append(l2)
        if level >= 3:
            clauses.append("level_3 = ?")
            params.append(l3)
        with self.connect() as conn:
            cursor = conn.execute(
                f"UPDATE standard_question_knowledge SET {field} = ? WHERE {' AND '.join(clauses)}",
                [new_name, *params],
            )
            affected = cursor.rowcount
        return {"ok": True, "renamed": len(matched_idx), "affected_questions_rows": affected}

    def delete_knowledge_point(self, level: int, target: dict) -> dict:
        """删除某层级及其下所有条目，同时移除题目的相关考点引用。"""
        if level not in (1, 2, 3):
            raise ValueError("层级无效。")
        l1 = str(target.get("level_1", "")).strip()
        l2 = str(target.get("level_2", "")).strip()
        l3 = str(target.get("level_3", "")).strip()
        data = load_knowledge_payload()
        entries = data.get("entries", [])

        def hit(e: dict) -> bool:
            if e["level_1"] != l1:
                return False
            if level >= 2 and e["level_2"] != l2:
                return False
            if level >= 3 and e["level_3"] != l3:
                return False
            return True

        removed = [e for e in entries if hit(e)]
        if not removed:
            raise ValueError("没有找到要删除的考点。")
        data["entries"] = [e for e in entries if not hit(e)]
        save_knowledge_payload(data)
        clauses = ["level_1 = ?"]
        params: list[object] = [l1]
        if level >= 2:
            clauses.append("level_2 = ?")
            params.append(l2)
        if level >= 3:
            clauses.append("level_3 = ?")
            params.append(l3)
        with self.connect() as conn:
            affected_questions = conn.execute(
                f"SELECT COUNT(DISTINCT question_id) FROM standard_question_knowledge WHERE {' AND '.join(clauses)}",
                params,
            ).fetchone()[0]
            conn.execute(
                f"DELETE FROM standard_question_knowledge WHERE {' AND '.join(clauses)}", params
            )
        return {
            "ok": True,
            "removed_entries": len(removed),
            "affected_questions": affected_questions,
            "total": len(data["entries"]),
        }

    def import_knowledge_points(self, payload: dict, mode: str = "merge") -> dict:
        """导入目录文件。merge 只补新增，replace 完全替换。"""
        incoming = payload.get("entries")
        if not isinstance(incoming, list) or not incoming:
            raise ValueError("导入内容里没有 entries 列表。")
        cleaned: list[dict] = []
        for item in incoming:
            if not isinstance(item, dict):
                raise ValueError("entries 里存在非对象条目。")
            l1 = str(item.get("level_1", "")).strip()
            l2 = str(item.get("level_2", "")).strip()
            l3 = str(item.get("level_3", "")).strip()
            if not (l1 and l2 and l3):
                raise ValueError("存在缺少 level_1/2/3 的条目。")
            entry = {"level_1": l1, "level_2": l2, "level_3": l3}
            for key in ("typical_question", "applicable_grade", "default_difficulty"):
                value = str(item.get(key, "") or "").strip()
                if value:
                    entry[key] = value
            cleaned.append(entry)
        if mode == "replace":
            data = load_knowledge_payload()
            data["entries"] = cleaned
            save_knowledge_payload(data)
            return {"ok": True, "mode": "replace", "total": len(cleaned), "added": len(cleaned)}
        data = load_knowledge_payload()
        existing = {
            (e["level_1"], e["level_2"], e["level_3"]) for e in data.get("entries", [])
        }
        added = 0
        for entry in cleaned:
            key = (entry["level_1"], entry["level_2"], entry["level_3"])
            if key in existing:
                continue
            data["entries"].append(entry)
            existing.add(key)
            added += 1
        save_knowledge_payload(data)
        return {"ok": True, "mode": "merge", "total": len(data["entries"]), "added": added}

    def reorder_knowledge_points(self, level: int, parent: dict, order: list) -> dict:
        """同级重排。order 必须是该父节点下完整的名字列表，防止误传导致条目丢失。"""
        if level not in (1, 2, 3):
            raise ValueError("层级无效。")
        if not isinstance(order, list) or not order:
            raise ValueError("顺序列表不能为空。")
        l1 = str(parent.get("level_1", "")).strip()
        l2 = str(parent.get("level_2", "")).strip()
        data = load_knowledge_payload()
        entries = data.get("entries", [])
        if not entries:
            raise ValueError("目录为空。")
        l1_order: list[str] = []
        l2_order: dict[str, list[str]] = {}
        l3_order: dict[tuple[str, str], list[str]] = {}
        bucket: dict[tuple[str, str, str], dict] = {}
        for e in entries:
            a, b, c = e["level_1"], e["level_2"], e["level_3"]
            if a not in l1_order:
                l1_order.append(a)
                l2_order[a] = []
            if b not in l2_order[a]:
                l2_order[a].append(b)
                l3_order[(a, b)] = []
            if c not in l3_order[(a, b)]:
                l3_order[(a, b)].append(c)
            bucket[(a, b, c)] = e
        if level == 1:
            current = l1_order
        elif level == 2:
            if l1 not in l2_order:
                raise ValueError("没有找到这个一级分类。")
            current = l2_order[l1]
        else:
            if (l1, l2) not in l3_order:
                raise ValueError("没有找到这个二级分类。")
            current = l3_order[(l1, l2)]
        if len(order) != len(current) or set(order) != set(current):
            raise ValueError("顺序列表与现有条目不一致，已取消。")
        if level == 1:
            l1_order = [str(x) for x in order]
        elif level == 2:
            l2_order[l1] = [str(x) for x in order]
        else:
            l3_order[(l1, l2)] = [str(x) for x in order]
        rebuilt: list[dict] = []
        for a in l1_order:
            for b in l2_order[a]:
                for c in l3_order[(a, b)]:
                    rebuilt.append(bucket[(a, b, c)])
        data["entries"] = rebuilt
        save_knowledge_payload(data)
        return {"ok": True, "total": len(rebuilt)}

    def export_knowledge_text(self) -> tuple[str, str]:
        """导出目录文件内容，供下载后覆盖到 skill 的 references 目录。"""
        payload = load_knowledge_payload()
        filename = "knowledge_points.json"
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n", filename

    def review_progress(self) -> dict:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       SUM(CASE WHEN review_status = '审核通过' THEN 1 ELSE 0 END) AS approved,
                       SUM(CASE WHEN review_status = '需要修改' THEN 1 ELSE 0 END) AS needs_fix
                FROM standard_questions WHERE deleted_at IS NULL
                """
            ).fetchone()
            no_answer = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL AND TRIM(answer_markdown) = ''"
            ).fetchone()[0]
            no_analysis = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL AND TRIM(analysis_markdown) = ''"
            ).fetchone()[0]
        total = row["total"] or 0
        approved = row["approved"] or 0
        needs_fix = row["needs_fix"] or 0
        return {
            "total": total,
            "approved": approved,
            "needs_fix": needs_fix,
            "pending": total - approved,
            "percent": round(approved * 100 / total) if total else 0,
            "no_answer": no_answer,
            "no_analysis": no_analysis,
        }

    def search_bank_questions(self, filters: dict) -> dict:
        where = ["sq.deleted_at IS NULL"]
        params: list[object] = []
        keyword = str(filters.get("keyword", "")).strip()
        if keyword:
            where.append("(sq.stem_markdown LIKE ? OR sq.answer_markdown LIKE ? OR sq.analysis_markdown LIKE ? OR sq.original_number LIKE ?)")
            like = f"%{keyword}%"
            params.extend([like, like, like, like])
        simple = {
            "year": "ss.year = ?", "school": "ss.school_name = ?", "source": "ss.name = ?",
            "question_type": "sq.question_type = ?", "difficulty": "sq.difficulty = ?",
            "review_status": "sq.review_status = ?", "batch_id": "sq.batch_id = ?",
            "source_id": "ss.id = ?",
        }
        for key, clause in simple.items():
            value = filters.get(key)
            if value not in (None, ""):
                where.append(clause)
                params.append(int(value) if key in ("year", "batch_id", "source_id") else value)
        for key, column in (("level_1", "sk.level_1"), ("level_2", "sk.level_2"), ("level_3", "sk.level_3")):
            value = filters.get(key)
            if value:
                where.append(f"{column} = ?")
                params.append(value)
        if filters.get("has_image") in (True, "true", "1"):
            where.append("EXISTS (SELECT 1 FROM standard_question_images si WHERE si.question_id = sq.id)")
        elif filters.get("has_image") in (False, "false", "0"):
            where.append("NOT EXISTS (SELECT 1 FROM standard_question_images si WHERE si.question_id = sq.id)")
        if filters.get("has_answer") in (True, "true", "1"):
            where.append("TRIM(sq.answer_markdown) != ''")
        elif filters.get("has_answer") in (False, "false", "0"):
            where.append("TRIM(sq.answer_markdown) = ''")
        # 质检快捷筛选：只看无考点 / 无解析 的题目
        if filters.get("has_knowledge") in (True, "true", "1"):
            where.append("EXISTS (SELECT 1 FROM standard_question_knowledge k WHERE k.question_id = sq.id)")
        elif filters.get("has_knowledge") in (False, "false", "0"):
            where.append("NOT EXISTS (SELECT 1 FROM standard_question_knowledge k WHERE k.question_id = sq.id)")
        if filters.get("has_analysis") in (True, "true", "1"):
            where.append("TRIM(sq.analysis_markdown) != ''")
        elif filters.get("has_analysis") in (False, "false", "0"):
            where.append("TRIM(sq.analysis_markdown) = ''")
        page = max(1, int(filters.get("page", 1)))
        page_size = min(100, max(1, int(filters.get("page_size", 24))))
        base = """
            FROM standard_questions sq
            JOIN standard_sources ss ON ss.id = sq.source_id
            LEFT JOIN standard_question_knowledge sk ON sk.question_id = sq.id
        """
        with self.connect() as conn:
            total = conn.execute(
                "SELECT COUNT(DISTINCT sq.id) " + base + " WHERE " + " AND ".join(where), params
            ).fetchone()[0]
            rows = conn.execute(
                """SELECT sq.id, sq.external_id, sq.original_number, sq.question_type,
                          sq.stem_markdown, sq.answer_markdown, sq.analysis_markdown,
                          sq.difficulty, sq.review_status, sq.answer_origin,
                          ss.name AS source_name, ss.school_name, ss.year,
                          COUNT(DISTINCT si.id) AS image_count,
                          MIN(si.id) AS preview_image_id,
                          (SELECT GROUP_CONCAT(
                                  k.level_1 || char(31) || k.level_2 || char(31) || k.level_3,
                                  char(30))
                             FROM (SELECT level_1, level_2, level_3
                                     FROM standard_question_knowledge
                                    WHERE question_id = sq.id
                                    ORDER BY id) k) AS knowledge_packed
                   """ + base +
                " LEFT JOIN standard_question_images si ON si.question_id = sq.id " +
                " WHERE " + " AND ".join(where) +
                " GROUP BY sq.id ORDER BY ss.year DESC, ss.name, sq.id LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        return {
            "items": [_unpack_knowledge(dict(row)) for row in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    def get_bank_question(self, question_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT sq.*, ss.name AS source_name, ss.school_name, ss.year,
                       ss.original_file_path AS source_pdf_path
                FROM standard_questions sq
                JOIN standard_sources ss ON ss.id = sq.source_id
                WHERE sq.id = ? AND sq.deleted_at IS NULL
                """, (question_id,)
            ).fetchone()
            if not row:
                return None
            result = dict(row)
            result["source_pages"] = json.loads(result.pop("source_pages_json") or "[]")
            result["images"] = [dict(item) for item in conn.execute(
                "SELECT id, relative_path, stored_path, sort_order FROM standard_question_images WHERE question_id = ? ORDER BY sort_order, id",
                (question_id,),
            )]
            result["knowledge_points"] = [dict(item) for item in conn.execute(
                "SELECT level_1, level_2, level_3 FROM standard_question_knowledge WHERE question_id = ? ORDER BY id",
                (question_id,),
            )]
        return result

    def update_bank_question(self, question_id: int, payload: dict) -> None:
        statuses = {"待审核", "审核通过", "需要修改"}
        if payload.get("review_status") not in statuses:
            raise ValueError("审核状态无效。")
        points = self._validated_points(payload.get("knowledge_points", []))
        with self.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE standard_questions SET original_number=?, question_type=?,
                    stem_markdown=?, answer_markdown=?, analysis_markdown=?, difficulty=?,
                    review_status=?, answer_origin=?, updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND deleted_at IS NULL
                """,
                (
                    str(payload.get("original_number", "")).strip(),
                    str(payload.get("question_type", "")).strip(),
                    str(payload.get("stem", "")), str(payload.get("answer", "")),
                    str(payload.get("analysis", "")), str(payload.get("difficulty", "")),
                    payload["review_status"], str(payload.get("answer_origin", "原卷")), question_id,
                ),
            )
            if cursor.rowcount != 1:
                raise FileNotFoundError("题目不存在。")
            conn.execute("DELETE FROM standard_question_knowledge WHERE question_id=?", (question_id,))
            for point in points:
                conn.execute(
                    "INSERT INTO standard_question_knowledge(question_id,level_1,level_2,level_3) VALUES (?,?,?,?)",
                    (question_id, point["level_1"], point["level_2"], point["level_3"]),
                )

    @staticmethod
    def _validated_points(raw: object, *, allow_unknown: bool = False) -> list[dict]:
        """编辑端也必须过目录校验，否则会写进 275 条目录之外的脏考点。"""
        if not isinstance(raw, list):
            return []
        catalog = knowledge_catalog_set()
        points: list[dict] = []
        invalid: list[str] = []
        seen: set[tuple[str, str, str]] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            path = (
                str(item.get("level_1", "")).strip(),
                str(item.get("level_2", "")).strip(),
                str(item.get("level_3", "")).strip(),
            )
            if not all(path):
                continue
            if catalog and path not in catalog:
                if not allow_unknown:
                    invalid.append(" › ".join(path))
                continue
            if path in seen:
                continue
            seen.add(path)
            points.append({"level_1": path[0], "level_2": path[1], "level_3": path[2]})
        if invalid:
            raise ValueError(
                "以下考点不在知识点目录中，请从下拉里选择：" + "；".join(invalid[:5])
            )
        return points

    def soft_delete_bank_question(self, question_id: int) -> None:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE standard_questions SET deleted_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND deleted_at IS NULL",
                (question_id,),
            )
            if cursor.rowcount != 1:
                raise FileNotFoundError("题目不存在或已删除。")
            conn.execute("DELETE FROM paper_items WHERE question_id=?", (question_id,))

    def bulk_update_questions(
        self,
        ids: list[int],
        *,
        review_status: str | None = None,
        difficulty: str | None = None,
        question_type: str | None = None,
        knowledge_points: list[dict] | None = None,
        knowledge_mode: str = "append",
    ) -> int:
        if not ids:
            return 0
        assignments = ["updated_at=CURRENT_TIMESTAMP"]
        params: list[object] = []
        if review_status:
            if review_status not in {"待审核", "审核通过", "需要修改"}:
                raise ValueError("审核状态无效。")
            assignments.append("review_status=?")
            params.append(review_status)
        if difficulty is not None:
            assignments.append("difficulty=?")
            params.append(difficulty)
        if question_type is not None:
            assignments.append("question_type=?")
            params.append(question_type)
        points = self._validated_points(knowledge_points or []) if knowledge_points else []
        if len(assignments) == 1 and not points:
            return 0
        marks = ",".join("?" for _ in ids)
        with self.connect() as conn:
            cursor = conn.execute(
                f"UPDATE standard_questions SET {', '.join(assignments)} WHERE deleted_at IS NULL AND id IN ({marks})",
                [*params, *ids],
            )
            count = cursor.rowcount
            if points:
                if knowledge_mode == "replace":
                    conn.execute(
                        f"DELETE FROM standard_question_knowledge WHERE question_id IN ({marks})", ids
                    )
                conn.executemany(
                    "INSERT OR IGNORE INTO standard_question_knowledge(question_id,level_1,level_2,level_3) VALUES (?,?,?,?)",
                    [
                        (question_id, point["level_1"], point["level_2"], point["level_3"])
                        for question_id in ids
                        for point in points
                    ],
                )
        return count

    def delete_standard_batch(self, batch_id: int) -> dict:
        """整批回滚：软删除该批次下所有题目，移除组卷引用与考点，再删除批次与磁盘目录。"""
        with self.connect() as conn:
            batch = conn.execute(
                "SELECT * FROM standard_import_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if not batch:
                raise FileNotFoundError("批次不存在。")
            storage_path = batch["storage_path"]
            question_ids = [
                row[0] for row in conn.execute(
                    "SELECT id FROM standard_questions WHERE batch_id=? AND deleted_at IS NULL", (batch_id,)
                )
            ]
            source_ids = [row[0] for row in conn.execute("SELECT id FROM standard_sources WHERE batch_id=?", (batch_id,))]
            conn.execute(
                "UPDATE standard_questions SET deleted_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE batch_id=? AND deleted_at IS NULL",
                (batch_id,),
            )
            if question_ids:
                marks = ",".join("?" for _ in question_ids)
                conn.execute(f"DELETE FROM paper_items WHERE question_id IN ({marks})", question_ids)
                conn.execute(f"DELETE FROM standard_question_knowledge WHERE question_id IN ({marks})", question_ids)
            conn.execute("DELETE FROM standard_questions WHERE batch_id=?", (batch_id,))
            conn.execute("DELETE FROM standard_sources WHERE batch_id=?", (batch_id,))
            conn.execute("DELETE FROM standard_import_batches WHERE id=?", (batch_id,))
        removed_dir = False
        folder = Path(storage_path) if storage_path else None
        if folder and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            removed_dir = not folder.exists()
        return {
            "batch_id": batch_id,
            "questions": len(question_ids),
            "sources": len(source_ids),
            "folder_removed": removed_dir,
        }

    @staticmethod
    def _normalize_export_options(raw: object) -> dict:
        """导出选项做白名单归一化，避免把任意字段写进数据库。"""
        source = raw if isinstance(raw, dict) else {}
        defaults = {
            "exam_time": "",      # 考试时间，如「90 分钟」
            "total_score": "",    # 试卷总分
            "points": "",         # 每题分值
            "show_header": True,  # 试卷头：学校 / 班级 / 姓名 / 得分
            "show_meta": False,   # 题号后标注考点与难度
            "answer_space": 0,    # 每题答题空间行数（0 表示不留）
            "show_page_number": True,
        }
        result = dict(defaults)
        for key in defaults:
            if key not in source:
                continue
            value = source[key]
            if key in ("show_header", "show_meta", "show_page_number"):
                result[key] = bool(value)
            elif key == "answer_space":
                try:
                    result[key] = max(0, min(20, int(value or 0)))
                except (TypeError, ValueError):
                    result[key] = 0
            else:
                result[key] = str(value).strip()[:40]
        return result

    def create_paper(self, title: str = "未命名试卷") -> int:
        with self.connect() as conn:
            cursor = conn.execute("INSERT INTO papers(title) VALUES (?)", (title.strip() or "未命名试卷",))
        return int(cursor.lastrowid)

    def list_papers(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT p.*, COUNT(pi.id) AS item_count FROM papers p LEFT JOIN paper_items pi ON pi.paper_id=p.id GROUP BY p.id ORDER BY p.updated_at DESC"
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["export_options"] = self._normalize_export_options(json.loads(item.get("export_options") or "{}"))
            result.append(item)
        return result

    def get_paper(self, paper_id: int) -> dict | None:
        with self.connect() as conn:
            paper = conn.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
            if not paper:
                return None
            item_ids = [row[0] for row in conn.execute(
                """SELECT pi.question_id FROM paper_items pi
                   JOIN standard_questions sq ON sq.id=pi.question_id
                   WHERE pi.paper_id=? AND sq.deleted_at IS NULL
                   ORDER BY pi.sort_order,pi.id""", (paper_id,)
            )]
        result = dict(paper)
        result["export_options"] = self._normalize_export_options(json.loads(result.get("export_options") or "{}"))
        result["items"] = [self.get_bank_question(item_id) for item_id in item_ids]
        return result

    def duplicate_paper(self, paper_id: int) -> int | None:
        """另存为一份新清单，避免只能新建或覆盖原标题。"""
        paper = self.get_paper(paper_id)
        if not paper:
            return None
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO papers(title, include_answers, export_options) VALUES (?,?,?)",
                (f"{paper['title']} 副本", paper["include_answers"], json.dumps(paper["export_options"], ensure_ascii=False)),
            )
            new_id = int(cursor.lastrowid)
            conn.executemany(
                "INSERT INTO paper_items(paper_id,question_id,sort_order) VALUES (?,?,?)",
                [(new_id, question["id"], index) for index, question in enumerate(paper["items"])],
            )
        return new_id

    def delete_paper(self, paper_id: int) -> None:
        with self.connect() as conn:
            cursor = conn.execute("DELETE FROM papers WHERE id=?", (paper_id,))
            if cursor.rowcount != 1:
                raise FileNotFoundError("组卷清单不存在。")
            conn.execute("DELETE FROM paper_items WHERE paper_id=?", (paper_id,))

    def update_paper(self, paper_id: int, payload: dict) -> None:
        ids = [int(value) for value in payload.get("question_ids", [])]
        options = self._normalize_export_options(payload.get("export_options"))
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE papers SET title=?, include_answers=?, export_options=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (
                    str(payload.get("title", "")).strip() or "未命名试卷",
                    1 if payload.get("include_answers") else 0,
                    json.dumps(options, ensure_ascii=False),
                    paper_id,
                ),
            )
            if cursor.rowcount != 1:
                raise FileNotFoundError("组卷清单不存在。")
            conn.execute("DELETE FROM paper_items WHERE paper_id=?", (paper_id,))
            conn.executemany(
                "INSERT INTO paper_items(paper_id,question_id,sort_order) VALUES (?,?,?)",
                [(paper_id, question_id, index) for index, question_id in enumerate(ids)],
            )
