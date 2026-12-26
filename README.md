# 本地奥数题库

Windows 本地小学奥数题库管理工具。Python 3.12 + SQLite + 本地网页界面。

支持标准 JSON/ZIP 导入、原始插图、LaTeX 预览、题目编辑与审核、学校及三级考点筛选、手动组卷、Word/PDF 导出、完整备份和恢复。需要与scan-pdf-to-question-package这个skill搭配使用

## 开发启动

安装 Python 3.12 后，双击 `安装依赖.bat`，再双击 `启动题库.bat`。浏览器地址为 http://127.0.0.1:8766 。

也可以运行：

```powershell
python -m pip install -r requirements.txt
python app.py --port 8766
```

## 数据与迁移

程序首次运行会建立 `data/`。数据库、题目图片、来源 PDF、备份和导出文件保存在本机，不提交至 GitHub。换电脑请使用界面中的完整备份与恢复，或使用包含内置运行环境的绿色版。

GitHub 用于维护程序代码，不能替代题库数据备份。

## 标准格式

采用 `standard-package-1.0`，结构见 `schemas/` 和 Skill 的 `references/`。支持题源及题目级 `source_name`、`school_name`，兼容缺少新字段的旧标准包。知识点必须匹配 `config/knowledge_points.json`。

## 便携包

在安装好依赖的独立 Python 环境中执行 `python tools/make_portable.py`。运行该脚本的 Python 不应位于输出的 `绿色版/` 目录内。

## 维护基线

本仓库初始源码来自 `D:\workbuddy\2026-10-25-16-15-02\题库程序`，包含学校筛选和题目编辑弹窗布局优化。原项目数据保留在原目录。
