"""环境自检：判断这套题库能不能在当前电脑上跑起来。

重点检测「文件是否被加密」——有些公司的终端加密软件（如亿赛通 E-SafeNet）
会把 .py / .db 之类文件透明加密，导致 Python 读不到明文，程序直接起不来。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
APP = ROOT / "题库程序"
BUILTIN_PY = ROOT / "python" / "python.exe"

problems: list[str] = []


def line(char: str = "=") -> None:
    print(char * 58)


print()
line()
print("  奥数题库 · 环境自检")
line()

print("\n[1] 内置 Python 运行环境")
print(f"    位置：{BUILTIN_PY}")
if BUILTIN_PY.is_file():
    print("    状态：存在")
else:
    print("    状态：** 缺失 **")
    problems.append("python 文件夹不见了，请确认解压完整")

print("\n[2] 依赖库")
print(f"    当前解释器：Python {sys.version.split()[0]}")
for lib, name in (("docx", "python-docx"), ("PIL", "Pillow"), ("reportlab", "reportlab"), ("pypdf", "pypdf")):
    try:
        __import__(lib)
        print(f"    {name:14s} 可用")
    except ImportError:
        print(f"    {name:14s} ** 缺失 **")
        problems.append(f"缺少 {name}")

print("\n[3] 源码可读性（检测是否被加密软件处理过）")
probe = APP / "app.py"
if probe.is_file():
    head = probe.read_bytes()[:120]
    try:
        text = head.decode("utf-8")
        normal = "import" in text
    except UnicodeDecodeError:
        normal = False
    print(f"    文件头：{head[:28]!r}")
    if normal:
        print("    判定：正常明文")
    else:
        print("    判定：** 异常，源码可能是密文 **")
        problems.append("app.py 读不到明文，本机可能装了文件加密软件")
else:
    print("    判定：** 找不到 app.py **")
    problems.append("题库程序目录不完整")

print("\n[4] 数据库")
db_path = APP / "data" / "题库.db"
if db_path.is_file():
    head = db_path.read_bytes()[:16]
    print(f"    文件头：{head!r}")
    if head.startswith(b"SQLite format"):
        print("    格式：正常 SQLite")
        try:
            conn = sqlite3.connect(db_path)
            questions = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL"
            ).fetchone()[0]
            approved = conn.execute(
                "SELECT COUNT(*) FROM standard_questions WHERE deleted_at IS NULL AND review_status='审核通过'"
            ).fetchone()[0]
            conn.close()
            print(f"    题目：{questions} 道（已通过 {approved} 道）")
        except sqlite3.Error as exc:
            print(f"    ** 读取失败：{exc} **")
            problems.append("数据库能识别但读取失败")
    else:
        print("    格式：** 异常，可能被加密 **")
        problems.append("题库.db 不是标准 SQLite 格式，可能被加密")
else:
    print("    格式：** 找不到题库.db **")
    problems.append("数据库文件缺失")

print("\n[5] 知识点目录")
catalog = APP / "config" / "knowledge_points.json"
if catalog.is_file():
    try:
        import json

        count = len(json.loads(catalog.read_text(encoding="utf-8")).get("entries", []))
        print(f"    条数：{count}")
    except Exception as exc:  # noqa: BLE001
        print(f"    ** 读取失败：{exc} **")
        problems.append("知识点目录读取失败")
else:
    print("    ** 找不到 knowledge_points.json **")
    problems.append("知识点目录缺失")

print()
line()
if problems:
    print("  结论：有 %d 个问题" % len(problems))
    for item in problems:
        print(f"    - {item}")
    print()
    print("  如果是「密文 / 加密」类问题：")
    print("    公司电脑可能装了终端加密软件。请找 IT 申请把这个文件夹")
    print("    加入「不加密目录」，或者让 IT 对这批文件做解密外发。")
    print("    也可以试试换到非加密盘（比如 D 盘根目录、桌面以外的位置）。")
elif __import__("os").environ.get("PYTHONPATH", "").find("python") < 0:
    print("  结论：一切正常，可以双击「启动题库.bat」")
else:
    print("  结论：一切正常，可以双击「启动题库.bat」")
line()
print()
