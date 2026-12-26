from __future__ import annotations

import re
import textwrap
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from docx.shared import RGBColor
from PIL import Image as PILImage
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .config import EXPORTS_DIR
from .db import Database


LATEX_PATTERN = re.compile(r"(\$\$.*?\$\$|\$[^$\n]+\$)", re.S)


def _safe_name(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    return cleaned[:80] or "未命名试卷"


def _export_path(title: str, suffix: str) -> Path:
    """文件名带时间戳，避免同名试卷反复导出时互相覆盖。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return EXPORTS_DIR / f"{_safe_name(title)}-{stamp}.{suffix}"


def _paper_options(paper: dict) -> dict:
    raw = paper.get("export_options") or {}
    return raw if isinstance(raw, dict) else {}


def _question_points(options: dict) -> str:
    value = str(options.get("points", "")).strip()
    return value


def _question_meta(question: dict) -> str:
    parts = []
    points = question.get("knowledge_points") or []
    if points:
        parts.append("、".join(
            f"{p['level_1']} › {p['level_2']} › {p['level_3']}" for p in points[:2]
        ))
    if question.get("difficulty"):
        parts.append(question["difficulty"])
    if question.get("question_type"):
        parts.append(question["question_type"])
    return " · ".join(parts)


def _set_chinese_font(run, name: str = "Microsoft YaHei") -> None:
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def _append_math(paragraph, latex: str) -> None:
    """用 Word 原生数学区保存线性 LaTeX。内容可编辑，复杂公式不会被静默丢弃。"""
    math = OxmlElement("m:oMath")
    math_run = OxmlElement("m:r")
    text = OxmlElement("m:t")
    text.text = _linear_math(latex)
    math_run.append(text)
    math.append(math_run)
    paragraph._p.append(math)


def _linear_math(value: str) -> str:
    """Convert common LaTeX commands to Word/PDF friendly editable linear math."""
    value = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", value)
    replacements = {
        r"\cdots": "⋯", r"\ldots": "…", r"^\circ": "°",
        r"\times": "×", r"\div": "÷", r"\cdot": "·", r"\circ": "°", r"\le": "≤", r"\ge": "≥",
        r"\ne": "≠", r"\pi": "π", r"\sqrt": "√",
    }
    for source, target in replacements.items():
        value = value.replace(source, target)
    return value.replace(r"\,", " ").replace(r"\ ", " ").replace("{", "").replace("}", "")


def _plain_latex(value: str) -> str:
    return LATEX_PATTERN.sub(lambda match: _linear_math(match.group(0).strip("$")), value or "").replace("**", "")


def _style_title(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    ppr = paragraph._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "nil")
    border.append(bottom)
    ppr.append(border)


def _add_markdown(paragraph, value: str, warnings: list[str]) -> None:
    parts = LATEX_PATTERN.split(value or "")
    for part in parts:
        if not part:
            continue
        if part.startswith("$$") and part.endswith("$$"):
            latex = part[2:-2].strip()
            _append_math(paragraph, latex)
            warnings.append(f"公式以 Word 可编辑线性数学格式保存：{latex[:40]}")
        elif part.startswith("$") and part.endswith("$"):
            latex = part[1:-1].strip()
            _append_math(paragraph, latex)
        else:
            run = paragraph.add_run(part.replace("**", ""))
            _set_chinese_font(run)


def _add_images_docx(document: Document, images: list[dict]) -> None:
    for item in images:
        path = Path(item["stored_path"])
        if not path.is_file():
            continue
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.keep_together = True
        try:
            with PILImage.open(path) as image:
                width_cm = min(13.5, max(3.0, image.width / max(image.height, 1) * 5.2))
            paragraph.add_run().add_picture(str(path), width=Cm(width_cm))
        except Exception:
            run = paragraph.add_run(f"[图片无法加载：{path.name}]")
            _set_chinese_font(run)


def _add_exam_header(document: Document, paper: dict, options: dict) -> None:
    """试卷头：考试信息行 + 学校/班级/姓名/得分填写栏。"""
    info = "　".join(
        part for part in (
            f"考试时间：{options['exam_time']}" if options.get("exam_time") else "",
            f"满分：{options['total_score']}" if options.get("total_score") else "",
            f"共 {len(paper['items'])} 题" if paper["items"] else "",
        ) if part
    )
    if info:
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(2)
        run = paragraph.add_run(info)
        run.font.size = Pt(10.5)
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
        _set_chinese_font(run)
    if not options.get("show_header"):
        return
    table = document.add_table(rows=1, cols=4)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for index, label in enumerate(("学校", "班级", "姓名", "得分")):
        cell = table.rows[0].cells[index]
        cell.text = ""
        paragraph = cell.paragraphs[0]
        run = paragraph.add_run(f"{label}：____________")
        run.font.size = Pt(10.5)
        _set_chinese_font(run)


def _add_answer_space(document: Document, lines: int) -> None:
    """在题目下方画若干条答题横线，留出书写空间。"""
    for _ in range(max(0, lines)):
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(4)
        paragraph.paragraph_format.line_spacing = Cm(0.9)
        ppr = paragraph._p.get_or_add_pPr()
        border = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "6")
        bottom.set(qn("w:space"), "1")
        bottom.set(qn("w:color"), "BFBFBF")
        border.append(bottom)
        ppr.append(border)


def _add_page_footer(section) -> None:
    """Word 页脚插入 PAGE 域，页码自动更新。"""
    footer = section.footer
    paragraph = footer.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run("第 ")
    _set_chinese_font(run)
    run.font.size = Pt(9)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    field_run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    field_run.append(text)
    field.append(field_run)
    paragraph._p.append(field)
    tail = paragraph.add_run(" 页")
    _set_chinese_font(tail)
    tail.font.size = Pt(9)


def export_paper_docx(db: Database, paper_id: int) -> tuple[Path, list[str]]:
    paper = db.get_paper(paper_id)
    if not paper:
        raise FileNotFoundError("组卷清单不存在。")
    if not paper["items"]:
        raise ValueError("组卷清单还没有题目。")
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    options = _paper_options(paper)
    points_text = _question_points(options)
    document = Document()
    section = document.sections[0]
    section.top_margin = Cm(1.8)
    section.bottom_margin = Cm(1.8)
    section.left_margin = Cm(2.0)
    section.right_margin = Cm(2.0)
    if options.get("show_page_number", True):
        _add_page_footer(section)
    title = document.add_paragraph(style="Title")
    _style_title(title)
    run = title.add_run(paper["title"])
    _set_chinese_font(run)
    run.font.size = Pt(18)
    run.font.color.rgb = RGBColor(0, 0, 0)
    _add_exam_header(document, paper, options)
    for index, question in enumerate(paper["items"], 1):
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(6)
        if question["images"]:
            paragraph.paragraph_format.keep_with_next = True
        number = paragraph.add_run(f"{index}. ")
        number.bold = True
        _set_chinese_font(number)
        if points_text:
            score = paragraph.add_run(f"（{points_text} 分）")
            score.font.size = Pt(10.5)
            score.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            _set_chinese_font(score)
        _add_markdown(paragraph, question["stem_markdown"], warnings)
        if options.get("show_meta"):
            meta = _question_meta(question)
            if meta:
                meta_paragraph = document.add_paragraph()
                meta_paragraph.paragraph_format.space_after = Pt(4)
                meta_run = meta_paragraph.add_run(f"　　【{meta}】")
                meta_run.font.size = Pt(9)
                meta_run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
                _set_chinese_font(meta_run)
        _add_images_docx(document, question["images"])
        _add_answer_space(document, int(options.get("answer_space", 0) or 0))
    if paper["include_answers"]:
        document.add_section(WD_SECTION.NEW_PAGE)
        heading = document.add_paragraph(style="Title")
        _style_title(heading)
        run = heading.add_run("答案与解析")
        _set_chinese_font(run)
        run.font.color.rgb = RGBColor(0, 0, 0)
        for index, question in enumerate(paper["items"], 1):
            paragraph = document.add_paragraph()
            lead = paragraph.add_run(f"{index}. ")
            lead.bold = True
            _set_chinese_font(lead)
            _add_markdown(paragraph, question["answer_markdown"] or "[暂无答案]", warnings)
            if question["analysis_markdown"]:
                analysis = document.add_paragraph()
                lead = analysis.add_run("解析：")
                lead.bold = True
                _set_chinese_font(lead)
                _add_markdown(analysis, question["analysis_markdown"], warnings)
    path = _export_path(paper["title"], "docx")
    document.save(path)
    return path, list(dict.fromkeys(warnings))


def _pdf_font() -> str:
    candidates = [
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
    ]
    for path in candidates:
        if path.is_file():
            name = "ChineseBody"
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(path)))
            return name
    return "Helvetica"


def export_paper_pdf(db: Database, paper_id: int) -> tuple[Path, list[str]]:
    paper = db.get_paper(paper_id)
    if not paper:
        raise FileNotFoundError("组卷清单不存在。")
    if not paper["items"]:
        raise ValueError("组卷清单还没有题目。")
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = _export_path(paper["title"], "pdf")
    warnings: list[str] = []
    options = _paper_options(paper)
    points_text = _question_points(options)
    font = _pdf_font()
    width, height = A4
    pdf = canvas.Canvas(str(path), pagesize=A4)
    show_page_number = bool(options.get("show_page_number", True))
    y = height - 55

    def write_footer() -> None:
        if not show_page_number:
            return
        pdf.setFont(font, 9)
        pdf.setFillColorRGB(0.45, 0.45, 0.45)
        pdf.drawCentredString(width / 2, 30, f"第 {pdf.getPageNumber()} 页")
        pdf.setFillColorRGB(0, 0, 0)

    def new_page() -> None:
        nonlocal y
        write_footer()
        pdf.showPage()
        y = height - 55

    def add_lines(value: str, size: int = 11, indent: float = 0) -> None:
        nonlocal y
        if "$" in (value or ""):
            warnings.append("PDF 已将常用 LaTeX 转为可显示符号；复杂命令会保留原文，Word 版中为可编辑数学区。")
        text = _plain_latex(value)
        for logical in text.splitlines() or [""]:
            for line in textwrap.wrap(logical, width=max(24, int(48 - indent / 8))) or [""]:
                if y < 65:
                    new_page()
                pdf.setFont(font, size)
                pdf.drawString(55 + indent, y, line)
                y -= size * 1.7

    def draw_answer_space(lines: int) -> None:
        """PDF 里用浅色横线留出答题空间。"""
        nonlocal y
        for _ in range(max(0, lines)):
            if y - 22 < 65:
                new_page()
            y -= 22
            pdf.setStrokeColorRGB(0.82, 0.82, 0.82)
            pdf.setLineWidth(0.6)
            pdf.line(55, y, width - 55, y)
            pdf.setStrokeColorRGB(0, 0, 0)
        y -= 6

    pdf.setTitle(paper["title"])
    pdf.setFont(font, 18)
    pdf.drawCentredString(width / 2, y, paper["title"])
    y -= 30
    info = "    ".join(
        part for part in (
            f"考试时间：{options['exam_time']}" if options.get("exam_time") else "",
            f"满分：{options['total_score']}" if options.get("total_score") else "",
            f"共 {len(paper['items'])} 题" if paper["items"] else "",
        ) if part
    )
    if info:
        pdf.setFont(font, 10)
        pdf.setFillColorRGB(0.4, 0.4, 0.4)
        pdf.drawCentredString(width / 2, y, info)
        pdf.setFillColorRGB(0, 0, 0)
        y -= 18
    if options.get("show_header"):
        pdf.setFont(font, 10.5)
        pdf.drawString(55, y, "学校：____________    班级：____________    姓名：____________    得分：____________")
        y -= 22
    else:
        y -= 8
    for index, question in enumerate(paper["items"], 1):
        prefix = f"{index}. "
        if points_text:
            prefix += f"（{points_text} 分）"
        add_lines(f"{prefix}{question['stem_markdown']}", 11)
        if options.get("show_meta"):
            meta = _question_meta(question)
            if meta:
                add_lines(f"　　【{meta}】", 8.5)
        for item in question["images"]:
            image_path = Path(item["stored_path"])
            if not image_path.is_file():
                continue
            try:
                with PILImage.open(image_path) as image:
                    iw, ih = image.size
                draw_w = min(width - 120, 330)
                draw_h = draw_w * ih / max(iw, 1)
                if draw_h > 260:
                    draw_h = 260
                    draw_w = draw_h * iw / max(ih, 1)
                if y - draw_h < 55:
                    new_page()
                pdf.drawImage(str(image_path), 70, y - draw_h, width=draw_w, height=draw_h, preserveAspectRatio=True, mask="auto")
                y -= draw_h + 14
            except Exception:
                add_lines(f"[图片无法加载：{image_path.name}]", 9, 15)
        draw_answer_space(int(options.get("answer_space", 0) or 0))
        y -= 6
    if paper["include_answers"]:
        new_page()
        pdf.setFont(font, 17)
        pdf.drawCentredString(width / 2, y, "答案与解析")
        y -= 35
        for index, question in enumerate(paper["items"], 1):
            add_lines(f"{index}. {question['answer_markdown'] or '[暂无答案]'}", 11)
            if question["analysis_markdown"]:
                add_lines(f"解析：{question['analysis_markdown']}", 10, 14)
            y -= 5
    write_footer()
    pdf.save()
    return path, list(dict.fromkeys(warnings))
