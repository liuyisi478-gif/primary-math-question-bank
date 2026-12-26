"""题库数据搬运工具：打包带走 / 接收数据包 / 环境自检。

两台电脑交替使用时，用它把「最新数据」在设备之间搬运。
只用标准库，未装第三方依赖时也能运行。

用法：
    python tools/transfer.py            菜单模式
    python tools/transfer.py export     只打包
    python tools/transfer.py import 文件.zip
    python tools/transfer.py check      只做自检
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = APP_ROOT / "data"
DB_PATH = DATA_DIR / "题库.db"
CONFIG_DIR = APP_ROOT / "config"
IMPORTS_DIR = DATA_DIR / "standard_imports"
BACKUP_DIR = DATA_DIR / "backups"
FORMAT = "olympiad-bank-transfer-1"
REQUIRED_LIBS = ["docx", "PIL", "reportlab", "pypdf"]


# ---------- 基础 ----------

def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024:
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


def fingerprint(conn: sqlite3.Connection) -> dict:
    def scalar(sql: str, default=0):
        try:
            row = conn.execute(sql).fetchone()
            return row[0] if row and row[0] is not None else default
        except sqlite3.Error:
            return default

    return {
        "questions": scalar("SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL"),
        "approved": scalar(
            "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL AND review_status='审核通过'"
        ),
        "batches": scalar("SELECT COUNT(*) FROM standard_import_batches"),
        "images": scalar("SELECT COUNT(*) FROM standard_question_images"),
        "knowledge_refs": scalar("SELECT COUNT(*) FROM standard_question_knowledge"),
        "papers": scalar("SELECT COUNT(*) FROM papers"),
    }


def local_fingerprint() -> dict:
    if not DB_PATH.is_file():
        return {}
    conn = sqlite3.connect(DB_PATH)
    try:
        return fingerprint(conn)
    finally:
        conn.close()


def catalog_count() -> int:
    path = CONFIG_DIR / "knowledge_points.json"
    if not path.is_file():
        return 0
    try:
        return len(json.loads(path.read_text(encoding="utf-8")).get("entries", []))
    except (OSError, json.JSONDecodeError):
        return 0


def port_busy(port: int) -> bool:
    import socket

    with socket.socket() as probe:
        probe.settimeout(0.4)
        return probe.connect_ex(("127.0.0.1", port)) == 0


# ---------- 导出 ----------

def do_export(out_dir: str | os.PathLike | None = None) -> Path:
    if not DB_PATH.is_file():
        raise SystemExit(f"找不到数据库：{DB_PATH}")

    out_dir = Path(out_dir) if out_dir else APP_ROOT / "迁移包"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    target = out_dir / f"题库数据包-{stamp}.zip"

    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "题库.db"
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)          # 一致性快照，避免 WAL 未落盘
        finally:
            dst.close()
            src.close()

        conn = sqlite3.connect(snap)
        try:
            fp = fingerprint(conn)
        finally:
            conn.close()

        manifest = {
            "format": FORMAT,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "device": os.environ.get("COMPUTERNAME", ""),
            "app_root": str(APP_ROOT),
            "fingerprint": fp,
            "catalog_count": catalog_count(),
        }

        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(snap, "data/题库.db")
            archive.writestr("transfer.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            if CONFIG_DIR.is_dir():
                for path in CONFIG_DIR.rglob("*"):
                    if path.is_file() and ".bak" not in path.name:
                        archive.write(path, "config/" + path.relative_to(CONFIG_DIR).as_posix())
            if IMPORTS_DIR.is_dir():
                for path in IMPORTS_DIR.rglob("*"):
                    if path.is_file():
                        archive.write(
                            path, "data/standard_imports/" + path.relative_to(IMPORTS_DIR).as_posix()
                        )

    print()
    print("=" * 60)
    print("数据包已生成：")
    print(f"  {target}")
    print(f"  大小 {human_size(target.stat().st_size)}")
    print()
    print("  内容：" + " · ".join(f"{k}={v}" for k, v in fp.items() if k != "approved"))
    print(f"  知识点目录 {manifest['catalog_count']} 条")
    print("=" * 60)
    print()
    print("把它拷到另一台电脑（U 盘 / 网盘都行），")
    print("在那台电脑上运行本工具选「2 接收数据包」。")
    return target


# ---------- 导入 ----------

def safe_extract(archive: zipfile.ZipFile, dest: Path) -> None:
    dest = dest.resolve()
    for member in archive.infolist():
        target = (dest / member.filename).resolve()
        if not str(target).startswith(str(dest)):
            raise SystemExit(f"数据包里含有非法路径，已中止：{member.filename}")
        archive.extract(member, dest)


def do_import(zip_path: str | os.PathLike) -> None:
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise SystemExit(f"找不到文件：{zip_path}")

    for port in (8766, 8765):
        if port_busy(port):
            raise SystemExit(
                f"检测到端口 {port} 有题库正在运行。\n请先关闭那个题库窗口（关掉黑色命令行窗口），再执行导入。"
            )

    with zipfile.ZipFile(zip_path) as archive:
        if "transfer.json" not in archive.namelist():
            raise SystemExit("这不是题库数据包（缺少 transfer.json）。")
        manifest = json.loads(archive.read("transfer.json").decode("utf-8"))
        if manifest.get("format") != FORMAT:
            raise SystemExit("数据包格式不支持。")

    incoming = manifest.get("fingerprint", {})
    current = local_fingerprint()

    print()
    print("=" * 60)
    print("数据包信息")
    print(f"  导出时间：{manifest.get('exported_at')}   来自：{manifest.get('device') or '未知设备'}")
    print(f"  题目 {incoming.get('questions', 0)}（已通过 {incoming.get('approved', 0)}）"
          f" · 批次 {incoming.get('batches', 0)} · 插图 {incoming.get('images', 0)}"
          f" · 考点关联 {incoming.get('knowledge_refs', 0)} · 组卷 {incoming.get('papers', 0)}")
    print(f"  知识点目录 {manifest.get('catalog_count', 0)} 条")
    print()
    print("本机当前")
    if current:
        print(f"  题目 {current.get('questions', 0)}（已通过 {current.get('approved', 0)}）"
              f" · 批次 {current.get('batches', 0)} · 插图 {current.get('images', 0)}"
              f" · 考点关联 {current.get('knowledge_refs', 0)} · 组卷 {current.get('papers', 0)}")
        print(f"  知识点目录 {catalog_count()} 条")
    else:
        print("  还没有数据库（首次接收）")
    print("=" * 60)

    if current == incoming:
        print()
        print("两边数据完全一致，不需要导入。")
        return

    print()
    print("【注意】导入会用数据包里的内容**覆盖**本机的题目、考点、组卷和知识点目录。")
    print("         导入前会自动把本机数据备份一份到 data\\backups\\。")
    answer = input("确认导入吗？输入 yes 继续：").strip().lower()
    if answer not in ("yes", "y"):
        print("已取消，什么都没改。")
        return

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if DB_PATH.is_file():
        shutil.copy2(DB_PATH, BACKUP_DIR / f"导入前-{stamp}.db")
    if (CONFIG_DIR / "knowledge_points.json").is_file():
        shutil.copy2(CONFIG_DIR / "knowledge_points.json", BACKUP_DIR / f"导入前-知识点-{stamp}.json")
    print(f"  已备份本机数据到 data\\backups\\导入前-{stamp}.db")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        with zipfile.ZipFile(zip_path) as archive:
            safe_extract(archive, tmp_root)

        incoming_db = tmp_root / "data" / "题库.db"
        if not incoming_db.is_file():
            raise SystemExit("数据包里没有数据库。")
        for suffix in ("-wal", "-shm"):
            stale = Path(str(DB_PATH) + suffix)
            if stale.exists():
                stale.unlink()
        shutil.copy2(incoming_db, DB_PATH)

        incoming_config = tmp_root / "config" / "knowledge_points.json"
        if incoming_config.is_file():
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(incoming_config, CONFIG_DIR / "knowledge_points.json")

        incoming_imports = tmp_root / "data" / "standard_imports"
        merged = 0
        if incoming_imports.is_dir():
            IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
            for src_dir in incoming_imports.iterdir():
                if not src_dir.is_dir():
                    continue
                dst_dir = IMPORTS_DIR / src_dir.name
                if not dst_dir.exists():
                    shutil.copytree(src_dir, dst_dir)
                    merged += 1
                else:
                    for path in src_dir.rglob("*"):
                        if path.is_file():
                            target = dst_dir / path.relative_to(src_dir)
                            target.parent.mkdir(parents=True, exist_ok=True)
                            if not target.exists():
                                shutil.copy2(path, target)

    sys.path.insert(0, str(APP_ROOT))
    from olympiad_bank.db import Database

    database = Database(DB_PATH)
    database.initialize()          # 会自动把路径重定位到本机
    stats = database.relocate_stored_paths()

    final = local_fingerprint()
    print()
    print("=" * 60)
    print("导入完成")
    print(f"  题目 {final.get('questions', 0)}（已通过 {final.get('approved', 0)}）"
          f" · 批次 {final.get('batches', 0)} · 插图 {final.get('images', 0)}"
          f" · 考点关联 {final.get('knowledge_refs', 0)} · 组卷 {final.get('papers', 0)}")
    print(f"  知识点目录 {catalog_count()} 条")
    print(f"  新增资源目录 {merged} 个 · 路径修复 {stats.get('fixed', 0)} 条 · 仍缺失 {stats.get('missing', 0)} 条")
    if stats.get("missing"):
        print("  有路径找不到文件，可能是数据包不完整；打开题库后图片会显示不出来。")
    print("=" * 60)
    print()
    print("现在可以双击「启动题库.bat」了。")


# ---------- 自检 ----------

def do_check() -> None:
    import platform

    print()
    print("=" * 60)
    print("环境自检")
    print(f"  系统      {platform.system()} {platform.release()}")
    print(f"  Python    {platform.python_version()}  ({sys.executable})")
    missing = []
    for lib in REQUIRED_LIBS:
        try:
            __import__(lib)
            print(f"  {lib:10s}已安装")
        except ImportError:
            print(f"  {lib:10s}** 未安装 **")
            missing.append(lib)
    if missing:
        print()
        print("  缺少依赖，请双击「安装依赖.bat」补齐后重试。")

    print()
    print("数据自检")
    if not DB_PATH.is_file():
        print(f"  ** 找不到数据库：{DB_PATH}")
        return
    conn = sqlite3.connect(DB_PATH)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fp = fingerprint(conn)
    finally:
        conn.close()
    print(f"  数据库完整性 {integrity}")
    print(f"  题目 {fp['questions']}（已通过 {fp['approved']}）· 批次 {fp['batches']}"
          f" · 插图 {fp['images']} · 考点关联 {fp['knowledge_refs']} · 组卷 {fp['papers']}")

    total = broken = 0
    for tbl, col in [
        ("standard_question_images", "stored_path"),
        ("standard_sources", "original_file_path"),
        ("standard_import_batches", "storage_path"),
    ]:
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = [r[0] for r in conn.execute(f"SELECT {col} FROM {tbl} WHERE {col} IS NOT NULL AND {col} != ''")]
        finally:
            conn.close()
        missing_files = sum(1 for p in rows if not Path(p).exists())
        total += len(rows)
        broken += missing_files
        print(f"    {tbl:28s} {len(rows):3d} 条，缺失 {missing_files}")

    print(f"  知识点目录 {catalog_count()} 条")
    print(f"  路径总计 {total} 条，缺失 {broken} 条")
    if broken:
        print()
        print("  有路径指向不存在的文件。若刚拷贝过目录，启动一次题库即可自动修复；")
        print("  若仍缺失，说明资源文件没拷全。")
    print("=" * 60)


# ---------- 菜单 ----------

def menu() -> None:
    while True:
        print()
        print("=" * 60)
        print("  题库数据搬运工具")
        print("=" * 60)
        print("  1  打包带走     把最新数据打成 zip，拷到另一台电脑")
        print("  2  接收数据包   读取 zip，覆盖本机数据（会先自动备份）")
        print("  3  环境自检     检查 Python、依赖库、数据与路径")
        print("  0  退出")
        print("=" * 60)
        choice = input("请选择：").strip()
        if choice == "1":
            do_export()
        elif choice == "2":
            raw = input("把 zip 拖到这里再回车（或直接输入完整路径）：").strip().strip('"')
            if not raw:
                print("没有输入路径。")
                continue
            try:
                do_import(raw)
            except SystemExit as exc:
                print(f"\n{exc}")
            except Exception as exc:  # noqa: BLE001
                print(f"\n导入失败：{exc}")
        elif choice == "3":
            do_check()
        elif choice in ("0", "q", "Q"):
            return
        else:
            print("无效选项，请输入 1、2、3 或 0。")


def main() -> int:
    args = sys.argv[1:]
    if not args:
        menu()
        return 0
    command = args[0].lower()
    try:
        if command == "export":
            do_export(args[1] if len(args) > 1 else None)
        elif command == "import":
            if len(args) < 2:
                print("用法: python tools/transfer.py import 数据包.zip")
                return 2
            do_import(args[1])
        elif command == "check":
            do_check()
        else:
            print(__doc__)
            return 2
    except SystemExit as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
