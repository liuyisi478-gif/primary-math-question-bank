from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from .config import APP_VERSION, BACKUPS_DIR, CONFIG_DIR, DATA_DIR, DB_PATH


def list_backups() -> list[dict]:
    """按时间倒序列出已有备份，供设置页展示与清理。"""
    if not BACKUPS_DIR.is_dir():
        return []
    items = []
    for path in BACKUPS_DIR.glob("*.zip"):
        stat = path.stat()
        items.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "modified": stat.st_mtime,
            }
        )
    items.sort(key=lambda item: item["modified"], reverse=True)
    for item in items:
        item.pop("modified")
    return items


def prune_backups(keep: int = 5) -> dict:
    """只保留最近 N 份全量备份，避免备份目录无限增长。"""
    keep = max(1, min(50, keep))
    items = sorted(BACKUPS_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True) if BACKUPS_DIR.is_dir() else []
    removed = []
    for path in items[keep:]:
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            continue
    return {"kept": min(keep, len(items)), "removed": removed, "remaining": len(items) - len(removed)}


def create_backup() -> Path:
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = BACKUPS_DIR / f"奥数题库备份-{stamp}.zip"
    with tempfile.TemporaryDirectory() as temp_dir:
        snapshot = Path(temp_dir) / "题库.db"
        source = sqlite3.connect(DB_PATH)
        destination = sqlite3.connect(snapshot)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        manifest = {
            "format": "olympiad-bank-backup-1.0",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "app_version": APP_VERSION,
            "includes": ["data/题库.db", "data/standard_imports", "config"],
        }
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, "data/题库.db")
            archive.writestr("backup.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            for folder in ("standard_imports",):
                root = DATA_DIR / folder
                if root.is_dir():
                    for path in root.rglob("*"):
                        if path.is_file():
                            archive.write(path, PurePosixPath("data", folder, *path.relative_to(root).parts).as_posix())
            # config 一并备份：知识点目录改过之后，恢复旧的题目数据要能用回旧目录校验
            if CONFIG_DIR.is_dir():
                for path in CONFIG_DIR.rglob("*"):
                    if path.is_file():
                        archive.write(path, PurePosixPath("config", *path.relative_to(CONFIG_DIR).parts).as_posix())
    return target


def validate_backup(path: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {}
    try:
        with zipfile.ZipFile(path) as archive:
            names = {info.filename for info in archive.infolist() if not info.is_dir()}
            if "backup.json" not in names or "data/题库.db" not in names:
                errors.append("备份缺少 backup.json 或题库数据库。")
            for name in names:
                pure = PurePosixPath(name)
                if pure.is_absolute() or ".." in pure.parts or "\\" in name or ":" in name:
                    errors.append(f"备份包含不安全路径：{name}")
            if not errors:
                meta = json.loads(archive.read("backup.json").decode("utf-8-sig"))
                if meta.get("format") != "olympiad-bank-backup-1.0":
                    errors.append("备份格式不支持。")
                info = {
                    "created_at": meta.get("created_at", ""),
                    "app_version": meta.get("app_version", "未知"),
                }
                if info["app_version"] not in ("未知", APP_VERSION):
                    warnings.append(f"备份由 {info['app_version']} 版本创建，当前版本 {APP_VERSION}。")
                if not any(name.startswith("config/") for name in names):
                    warnings.append("这份备份不含知识点目录，恢复后将沿用当前目录。")
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError):
        errors.append("文件不是有效的题库备份。")
    return {"valid": not errors, "errors": errors, "warnings": warnings, "info": info}


def restore_backup(path: Path) -> Path:
    report = validate_backup(path)
    if not report["valid"]:
        raise ValueError("；".join(report["errors"]))
    safety = create_backup()
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_root = Path(temp_dir)
        with zipfile.ZipFile(path) as archive:
            archive.extractall(temp_root)
        candidate_db = temp_root / "data" / "题库.db"
        connection = sqlite3.connect(candidate_db)
        try:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("备份中的数据库校验失败。")
        finally:
            connection.close()
        for folder in ("standard_imports",):
            source = temp_root / "data" / folder
            if source.is_dir():
                target = DATA_DIR / folder
                target.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source, target, dirs_exist_ok=True)
        config_source = temp_root / "config"
        if config_source.is_dir():
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copytree(config_source, CONFIG_DIR, dirs_exist_ok=True)
        Path(str(DB_PATH) + "-wal").unlink(missing_ok=True)
        Path(str(DB_PATH) + "-shm").unlink(missing_ok=True)
        shutil.copy2(candidate_db, DB_PATH)
    return safety
