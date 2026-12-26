from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from .config import KNOWLEDGE_CATALOG_PATH, STANDARD_IMPORTS_DIR
from .db import Database


MAX_FILES = 5000
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
DIFFICULTIES = {"", "基础", "进阶", "高阶"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_member_path(value: str) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and ".." not in path.parts and "." not in path.parts


def _knowledge_paths(catalog_path: Path = KNOWLEDGE_CATALOG_PATH) -> set[tuple[str, str, str]]:
    payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    return {
        (item["level_1"], item["level_2"], item["level_3"])
        for item in payload["entries"]
    }


def validate_standard_package(zip_path: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    manifest: dict = {}
    source_summaries: list[dict] = []
    package_sha256 = _sha256(zip_path)

    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        return {
            "valid": False,
            "errors": ["文件不是有效的 ZIP 压缩包。"],
            "warnings": [],
            "package_sha256": package_sha256,
            "source_count": 0,
            "question_count": 0,
            "sources": [],
            "manifest": {},
        }

    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES:
            errors.append(f"压缩包文件数量超过上限 {MAX_FILES}。")
        total_size = sum(info.file_size for info in infos)
        if total_size > MAX_UNCOMPRESSED_BYTES:
            errors.append("压缩包解压后总大小超过 2 GB。")
        names = {info.filename for info in infos if not info.is_dir()}
        for name in names:
            if not _safe_member_path(name):
                errors.append(f"压缩包包含不安全路径：{name}")
        if "manifest.json" not in names:
            errors.append("ZIP 根目录缺少 manifest.json。")
        else:
            info = archive.getinfo("manifest.json")
            if info.file_size > MAX_MANIFEST_BYTES:
                errors.append("manifest.json 超过 10 MB。")
            else:
                try:
                    manifest = json.loads(archive.read("manifest.json").decode("utf-8-sig"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    errors.append(f"manifest.json 不是有效的 UTF-8 JSON：{exc}")

        if manifest:
            _validate_manifest(manifest, names, errors, warnings)
            for source in manifest.get("sources", []):
                if isinstance(source, dict):
                    source_id = source.get("source_id")
                    count = sum(
                        1
                        for question in manifest.get("questions", [])
                        if isinstance(question, dict) and question.get("source_id") == source_id
                    )
                    source_summaries.append(
                        {
                            "source_id": source_id,
                            "name": source.get("name", ""),
                            "school_name": source.get("school_name", ""),
                            "question_count": count,
                        }
                    )

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "package_sha256": package_sha256,
        "schema_version": manifest.get("schema_version") if manifest else None,
        "source_count": len(manifest.get("sources", [])) if manifest else 0,
        "question_count": len(manifest.get("questions", [])) if manifest else 0,
        "sources": source_summaries,
        "manifest": manifest,
    }


def _validate_manifest(
    manifest: object, names: set[str], errors: list[str], warnings: list[str]
) -> None:
    if not isinstance(manifest, dict):
        errors.append("manifest.json 顶层必须是对象。")
        return
    allowed_top = {"schema_version", "sources", "questions"}
    unknown_top = set(manifest) - allowed_top
    if unknown_top:
        errors.append(f"顶层包含未知字段：{', '.join(sorted(unknown_top))}")
    if manifest.get("schema_version") != "1.0":
        errors.append("schema_version 必须为 1.0。")
    sources = manifest.get("sources")
    questions = manifest.get("questions")
    if not isinstance(sources, list) or not sources:
        errors.append("sources 必须是非空数组。")
        sources = []
    if not isinstance(questions, list) or not questions:
        errors.append("questions 必须是非空数组。")
        questions = []

    source_ids: set[str] = set()
    source_metadata: dict[str, tuple[str, str]] = {}
    allowed_source = {"source_id", "name", "school_name", "year", "original_file"}
    for index, source in enumerate(sources, 1):
        label = f"题源[{index}]"
        if not isinstance(source, dict):
            errors.append(f"{label}必须是对象。")
            continue
        unknown = set(source) - allowed_source
        if unknown:
            errors.append(f"{label}包含未知字段：{', '.join(sorted(unknown))}")
        source_id = source.get("source_id")
        if not isinstance(source_id, str) or not ID_PATTERN.fullmatch(source_id):
            errors.append(f"{label}.source_id 只能包含字母、数字、下划线和连字符。")
        elif source_id in source_ids:
            errors.append(f"题源编号重复：{source_id}")
        else:
            source_ids.add(source_id)
        if not isinstance(source.get("name"), str) or not source["name"].strip():
            errors.append(f"{label}.name 不能为空。")
        school_name = source.get("school_name", "")
        if not isinstance(school_name, str):
            errors.append(f"{label}.school_name 必须是字符串；无法确认时填写空字符串。")
            school_name = ""
        if isinstance(source_id, str):
            source_metadata[source_id] = (source.get("name", ""), school_name)
        year = source.get("year")
        if year is not None and (not isinstance(year, int) or year < 1900 or year > 2100):
            errors.append(f"{label}.year 必须是 1900—2100 之间的整数。")
        original_file = source.get("original_file")
        if original_file is not None:
            if not _safe_member_path(original_file):
                errors.append(f"{label}.original_file 路径不安全。")
            elif original_file not in names:
                errors.append(f"{label}.original_file 在 ZIP 中不存在：{original_file}")
            elif Path(original_file).suffix.lower() != ".pdf":
                errors.append(f"{label}.original_file 必须是 PDF。")

    catalog = _knowledge_paths()
    question_ids: set[str] = set()
    allowed_question = {
        "question_id", "source_id", "original_number", "question_type", "stem",
        "source_name", "school_name", "answer", "analysis", "answer_origin", "knowledge_points", "difficulty", "source_pages", "images",
    }
    source_number_keys: set[tuple[str, str]] = set()
    for index, question in enumerate(questions, 1):
        label = f"题目[{index}]"
        if not isinstance(question, dict):
            errors.append(f"{label}必须是对象。")
            continue
        unknown = set(question) - allowed_question
        if unknown:
            errors.append(f"{label}包含未知字段：{', '.join(sorted(unknown))}")
        question_id = question.get("question_id")
        if not isinstance(question_id, str) or not ID_PATTERN.fullmatch(question_id):
            errors.append(f"{label}.question_id 格式无效。")
        elif question_id in question_ids:
            errors.append(f"题目编号重复：{question_id}")
        else:
            question_ids.add(question_id)
        if question.get("source_id") not in source_ids:
            errors.append(f"{label}.source_id 没有对应题源：{question.get('source_id')}")
        else:
            expected_name, expected_school = source_metadata.get(question["source_id"], ("", ""))
            if "source_name" in question:
                if not isinstance(question["source_name"], str):
                    errors.append(f"{label}.source_name 必须是字符串。")
                elif question["source_name"] != expected_name:
                    errors.append(f"{label}.source_name 必须与对应题源的 name 完全一致：{expected_name}")
            if "school_name" in question:
                if not isinstance(question["school_name"], str):
                    errors.append(f"{label}.school_name 必须是字符串；无法确认时填写空字符串。")
                elif question["school_name"] != expected_school:
                    errors.append(f"{label}.school_name 必须与对应题源的 school_name 完全一致：{expected_school}")
        if not isinstance(question.get("original_number"), str) or not question["original_number"].strip():
            errors.append(f"{label}.original_number 不能为空。")
        else:
            source_number = (str(question.get("source_id", "")), question["original_number"].strip())
            if source_number in source_number_keys:
                errors.append(f"{label}与同一题源中的其他题目原题号重复：{question['original_number']}")
            source_number_keys.add(source_number)
        stem = question.get("stem", "")
        images = question.get("images", [])
        if not isinstance(stem, str):
            errors.append(f"{label}.stem 必须是字符串。")
            stem = ""
        if not isinstance(images, list):
            errors.append(f"{label}.images 必须是数组。")
            images = []
        if not stem.strip() and not images:
            errors.append(f"{label}必须至少提供题干文字或一张题目图片。")
        for image_path in images:
            if not _safe_member_path(image_path):
                errors.append(f"{label}图片路径不安全：{image_path}")
            elif image_path not in names:
                errors.append(f"{label}图片在 ZIP 中不存在：{image_path}")
            elif Path(image_path).suffix.lower() not in IMAGE_EXTENSIONS:
                errors.append(f"{label}图片格式不支持：{image_path}")
        for field in ("question_type", "answer", "analysis"):
            if field in question and not isinstance(question[field], str):
                errors.append(f"{label}.{field} 必须是字符串。")
        if question.get("answer_origin") not in (None, "原卷", "AI生成", "无答案"):
            errors.append(f"{label}.answer_origin 只能是原卷、AI生成、无答案或省略。")
        difficulty = question.get("difficulty", "")
        if difficulty not in DIFFICULTIES:
            errors.append(f"{label}.difficulty 只能是基础、进阶、高阶或空。")
        pages = question.get("source_pages", [])
        if not isinstance(pages, list) or any(not isinstance(page, int) or page < 1 for page in pages):
            errors.append(f"{label}.source_pages 必须是正整数数组。")
        points = question.get("knowledge_points", [])
        if not isinstance(points, list):
            errors.append(f"{label}.knowledge_points 必须是数组。")
            points = []
        seen_points: set[tuple[str, str, str]] = set()
        for point_index, point in enumerate(points, 1):
            if not isinstance(point, dict) or set(point) != {"level_1", "level_2", "level_3"}:
                errors.append(f"{label}知识点[{point_index}]必须完整包含三级路径。")
                continue
            path = (point["level_1"], point["level_2"], point["level_3"])
            if not all(isinstance(value, str) and value.strip() for value in path):
                errors.append(f"{label}知识点[{point_index}]路径不能为空。")
            elif path not in catalog:
                errors.append(f"{label}包含知识点目录中不存在的路径：{' > '.join(path)}")
            elif path in seen_points:
                warnings.append(f"{label}重复标注知识点：{' > '.join(path)}")
            seen_points.add(path)


def commit_standard_package(
    db: Database, zip_path: Path, original_filename: str, report: dict
) -> dict:
    if not report.get("valid"):
        raise ValueError("预检未通过，不能导入。")
    sha256 = report["package_sha256"]
    existing = db.find_standard_batch_by_sha(sha256)
    if existing:
        return {**existing, "already_imported": True}
    batch_folder = STANDARD_IMPORTS_DIR / f"{sha256[:16]}_{uuid.uuid4().hex[:8]}"
    batch_folder.mkdir(parents=True, exist_ok=False)
    try:
        with zipfile.ZipFile(zip_path) as archive:
            referenced = {"manifest.json"}
            for source in report["manifest"]["sources"]:
                if source.get("original_file"):
                    referenced.add(source["original_file"])
            for question in report["manifest"]["questions"]:
                referenced.update(question.get("images", []))
            for name in referenced:
                target = batch_folder.joinpath(*PurePosixPath(name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source_stream, target.open("wb") as target_stream:
                    shutil.copyfileobj(source_stream, target_stream)
        public_report = {key: value for key, value in report.items() if key != "manifest"}
        return db.import_standard_package(
            package_sha256=sha256,
            original_filename=original_filename,
            manifest=report["manifest"],
            report_json=json.dumps(public_report, ensure_ascii=False),
            storage_path=str(batch_folder),
        )
    except Exception:
        shutil.rmtree(batch_folder, ignore_errors=True)
        raise
