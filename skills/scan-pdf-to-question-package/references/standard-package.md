# 标准题库包 1.0

## ZIP 结构

ZIP 根目录必须有 UTF-8 编码的 `manifest.json`。推荐结构：

```text
manifest.json
sources/s001/original.pdf
images/s001/q0001_01.png
images/s001/q0002_01.png
images/s001/q0002_02.png
```

原 PDF 可选；题目截图强烈建议保留。所有路径使用 ZIP 内相对路径和 `/`，禁止绝对路径、反斜杠和 `..`。

## 字段

顶层只允许：

- `schema_version`：必须为字符串 `1.0`。
- `sources`：非空题源数组。
- `questions`：非空题目数组。

题源只允许：

- `source_id`：包内唯一，只能含英文字母、数字、下划线、连字符。
- `name`：题目出处/试卷名称，例如 `2026年工大附中001`。
- `school_name`：学校名称；从卷名中去掉开头年份和末尾序号，例如 `2026年工大附中001` 对应 `工大附中`。无法确认时填写空字符串。
- `original_file`：可选，原 PDF 在 ZIP 内的路径。

题目只允许：

- `question_id`：包内唯一，格式同 `source_id`。
- `source_id`：必须对应 `sources` 中的题源。
- `source_name`：完整卷子名称，必须与对应 `sources[].name` 完全一致。
- `school_name`：学校名称，必须与对应 `sources[].school_name` 完全一致。
- `original_number`：原卷题号，字符串，必填。
- `question_type`：可选字符串。
- `stem`、`answer`、`analysis`：Markdown 字符串，公式使用 LaTeX。
- `knowledge_points`：知识点数组；每项必须完整包含 `level_1`、`level_2`、`level_3`。
- `difficulty`：只能为 `基础`、`进阶`、`高阶` 或空字符串。
- `source_pages`：从 1 开始的正整数数组。
- `images`：按阅读顺序排列的图片路径数组；支持 PNG、JPG、JPEG、WEBP。

每题必须至少有非空 `stem` 或一张 `images` 图片。题目截图不是额外标签，而是保存原题版面、公式和图形的核对依据。

## 完整示例

```json
{
  "schema_version": "1.0",
  "sources": [
    {
      "source_id": "s001",
      "name": "2026年工大附中001",
      "original_file": "sources/s001/original.pdf"
    }
  ],
  "questions": [
    {
      "question_id": "q0001",
      "source_id": "s001",
      "original_number": "1",
      "question_type": "填空题",
      "stem": "计算 $\\frac{2}{3}+\\frac{1}{4}$。",
      "answer": "$\\frac{11}{12}$",
      "analysis": "先通分，再相加。",
      "knowledge_points": [
        {
          "level_1": "计算",
          "level_2": "分数巧算",
          "level_3": "分数加减巧算"
        }
      ],
      "difficulty": "基础",
      "source_pages": [1],
      "images": ["images/s001/q0001_01.png"]
    }
  ]
}
```

## 标识符约定

多套试卷按出现顺序使用 `s001`、`s002`。题目可全包连续编号为 `q0001`、`q0002`，也可使用 `s001_q001`；关键是包内唯一且引用正确。文件名不参与展示，可采用同一稳定编号。

## 知识点选择

使用同目录的 `knowledge_points.json`。它包含 275 条规范路径和辅助判断字段；导入包只写三级路径，不写示例题、适用年级或默认难度。允许一道题对应多个路径，也允许暂时为空数组。

## 校验与打包

在 Skill 根目录执行：

```powershell
python scripts/package_folder.py C:\path\to\package C:\path\to\result.zip
```

脚本拒绝符号链接、不安全路径、未知字段、缺失文件、错误知识点以及格式错误。退出码为 0 才表示通过。
