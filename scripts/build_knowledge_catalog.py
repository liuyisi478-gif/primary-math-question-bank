from __future__ import annotations

import argparse
import json
from pathlib import Path


def parse_markdown_tables(text: str) -> list[dict]:
    rows: list[dict] = []
    in_knowledge_table = False
    headers: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("|"):
            in_knowledge_table = False
            headers = []
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if any("一级" in cell for cell in cells) and any("二级" in cell for cell in cells) and any("三级" in cell for cell in cells):
            headers = cells
            in_knowledge_table = True
            continue
        if not in_knowledge_table or all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        if len(cells) < 3:
            continue
        row = {
            "level_1": cells[0],
            "level_2": cells[1],
            "level_3": cells[2],
            "typical_question": cells[3] if len(cells) > 3 else "",
            "applicable_grade": cells[4] if len(cells) > 4 else "",
            "default_difficulty": cells[5] if len(cells) > 5 else "",
        }
        if all(row[key] for key in ("level_1", "level_2", "level_3")):
            rows.append(row)

    unique: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        key = (row["level_1"], row["level_2"], row["level_3"])
        unique.setdefault(key, row)
    return list(unique.values())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    entries = parse_markdown_tables(args.source.read_text(encoding="utf-8-sig"))
    if not entries:
        raise SystemExit("没有从 Markdown 中解析到知识点。")
    payload = {
        "catalog_version": "1.0",
        "source_name": args.source.name,
        "entries": entries,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已生成 {len(entries)} 条知识点：{args.output}")


if __name__ == "__main__":
    main()
