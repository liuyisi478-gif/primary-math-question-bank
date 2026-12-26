"""打包绿色版：把项目 + Python 运行时打成一个 zip，新电脑解压即用。

不需要在新电脑上安装 Python，也不需要管理员权限。

用法：
    python tools/make_portable.py            生成到 绿色版\\ 目录
    python tools/make_portable.py --no-zip   只生成目录，不压缩（快，便于先试跑）
"""

from __future__ import annotations

import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
OUT_ROOT = APP_ROOT / "绿色版"
NAME = "奥数题库绿色版"

EXCLUDE_DIRS = {
    "tmp",
    ".snapshot-batch1",
    "__pycache__",
    ".git",
    "迁移包",
    "绿色版",
    ".venv",
    "node_modules",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo"}
# Python 运行时里可以安全删掉的部分（减小体积）
PY_TRIM = [
    "Lib/test",
    "Lib/tkinter",
    "Lib/turtledemo",
    "Lib/idlelib",
    "Lib/lib2to3",
    "Lib/ensurepip",
    "include",
    "Libs",
    "tcl",
    "Scripts/__pycache__",
]


def human(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024:
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


def dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def copy_project(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)

    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored = set()
        base = Path(directory)
        for name in names:
            full = base / name
            if full.is_dir() and name in EXCLUDE_DIRS:
                ignored.add(name)
            elif full.is_file() and full.suffix.lower() in EXCLUDE_SUFFIX:
                ignored.add(name)
        return ignored

    shutil.copytree(APP_ROOT, dest, ignore=ignore, dirs_exist_ok=True)
    # data/backups 里的历史备份不必带走，太占地方
    backups = dest / "data" / "backups"
    if backups.is_dir():
        shutil.rmtree(backups, ignore_errors=True)


def copy_python(dest: Path) -> None:
    source = Path(sys.executable).resolve().parent
    print(f"  运行时来源：{source}")
    shutil.copytree(source, dest, ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    for relative in PY_TRIM:
        target = dest / relative
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.is_file():
            target.unlink(missing_ok=True)


def write_launcher(root: Path) -> None:
    """绿色版根目录的启动脚本：直接用内置运行时，不依赖系统 Python。"""
    content = """@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY=%~dp0python\\python.exe"
if not exist "%PY%" (
  echo.
  echo [启动失败] 找不到内置 Python：%PY%
  echo 请确认 python 文件夹和 题库程序 文件夹都在这个目录里。
  echo.
  pause
  exit /b 1
)

"%PY%" -c "import docx, PIL, reportlab, pypdf" >nul 2>nul
if errorlevel 1 (
  echo.
  echo [启动失败] 内置 Python 缺少依赖库，绿色版可能不完整。
  echo.
  pause
  exit /b 1
)

cd "%~dp0题库程序"
"%PY%" app.py --port 8766
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if "%EXIT_CODE%"=="2" goto :already
if not "%EXIT_CODE%"=="0" goto :failed
echo [已退出] 题库服务已停止。
goto :end
:already
echo [已在运行] 题库已经在跑了，没有重复启动。
echo 浏览器若没有自动打开，请手动访问：http://127.0.0.1:8766
goto :end
:failed
echo [启动失败] 退出码 %EXIT_CODE%，请把上面的报错信息发给开发人员。
:end
echo.
pause
"""
    path = root / "启动题库.bat"
    path.write_bytes(content.replace("\n", "\r\n").encode("utf-8"))


def write_checker(root: Path) -> None:
    """根目录的环境检测脚本：判断本机能不能跑（重点查是否被加密）。"""
    content = """@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY=%~dp0python\\python.exe"
if not exist "%PY%" (
  echo.
  echo [检测失败] 找不到内置 Python：%PY%
  echo.
  pause
  exit /b 1
)

"%PY%" "%~dp0题库程序\\tools\\selfcheck.py"
pause
"""
    path = root / "环境检测.bat"
    path.write_bytes(content.replace("\n", "\r\n").encode("utf-8"))


def write_readme(root: Path) -> None:
    text = """奥数题库 · 绿色版
================================================

【怎么用】

双击「启动题库.bat」，浏览器会自动打开。
第一次启动可能需要几秒（要初始化数据库）。

关闭那个黑色命令行窗口，题库就停了。


【为什么叫绿色版】

这个包里自带 Python 运行环境（python 文件夹），
你的电脑上不需要安装 Python，也不需要管理员权限。
整个文件夹可以放在任意位置：桌面、D 盘、U 盘都行。

换位置或换电脑后，路径会自动修复，图片不会丢。


【文件说明】

  启动题库.bat      双击启动
  python\\           内置 Python 运行环境，不要删
  题库程序\\         程序本体和数据
    data\\题库.db      你的题目、考点、组卷都在这里
    data\\standard_imports\\   题目插图
    config\\knowledge_points.json   知识点目录
    迁移工具.bat      两台电脑之间搬数据用


【出问题的时候】

1. 双击没反应 / 闪一下就关
   → 右键「启动题库.bat」→ 以管理员身份运行试试
   → 或者打开命令行，把 bat 拖进去回车，看报错信息

2. 报错里有 SyntaxError、乱码、不是内部命令
   → 很可能公司装了文件加密软件（如亿赛通 E-SafeNet），
     把 .py 文件加密了，Python 读不了。
   → 找 IT 申请把这个文件夹加入「不加密目录」，或者解密外发。

3. 图片显示不出来
   → 启动一次就会自动修复路径；如果还是不行，说明 data\\standard_imports 没拷全。


【备份】

在题库的「设置与备份」页可以一键备份。
建议把备份文件另存到 U 盘或另一个盘，不要只放在同一个盘里。
"""
    (root / "使用说明.txt").write_bytes(text.replace("\n", "\r\n").encode("utf-8"))


def make_zip(source: Path, target: Path) -> None:
    items = [p for p in source.rglob("*") if p.is_file()]
    total = len(items)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for index, path in enumerate(items, 1):
            if index % 500 == 0 or index == total:
                print(f"\r  压缩中 {index}/{total}", end="", flush=True)
            archive.write(path, Path(NAME) / path.relative_to(source))
        print()


def main() -> int:
    make_zip_flag = "--no-zip" not in sys.argv

    print("=" * 60)
    print("打包绿色版")
    print("=" * 60)

    stage = OUT_ROOT / NAME
    if stage.exists():
        print(f"  清理旧的打包目录…")
        shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)

    print("  复制题库程序（不含 tmp、快照、历史备份）…")
    copy_project(stage / "题库程序")

    print("  复制 Python 运行时（会删掉用不到的部分）…")
    copy_python(stage / "python")

    write_launcher(stage)
    write_checker(stage)
    write_readme(stage)

    size = dir_size(stage)
    print()
    print(f"  打包目录：{stage}")
    print(f"  大小：{human(size)}")

    if make_zip_flag:
        OUT_ROOT.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d")
        target = OUT_ROOT / f"{NAME}-{stamp}.zip"
        target.unlink(missing_ok=True)
        print("  正在压缩（体积大，需要几分钟）…")
        make_zip(stage, target)
        print()
        print(f"  zip 已生成：{target}")
        print(f"  大小：{human(target.stat().st_size)}")

    print()
    print("=" * 60)
    print("下一步：")
    print(f"  1. 把整个文件夹（或 zip）拷到新电脑，任意位置都行")
    print(f"  2. 双击「启动题库.bat」")
    print("  3. 新电脑不需要装 Python，也不需要管理员权限")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
