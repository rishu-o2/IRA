"""IRA makes files: a presentation, a Word document or a PDF, with the Word and PowerPoint on this laptop.

The brain writes the text in a small markdown (``#`` title, ``##`` heading or slide, ``###`` smaller heading,
``-`` bullets, ``1.`` numbered points, ``| tables |``, ``Notes:`` for what to say on a slide); this turns it into a
file in Documents\\IRA. An existing file is never replaced, nothing is opened or sent, and the owner's own open
documents are left alone.
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .actions import ActionError

KINDS = {"presentation": ".pptx", "word": ".docx", "pdf": ".pdf"}
MAX_SLIDES, MAX_BULLETS = 40, 8
NAVY, TEAL, GREY, WHITE = 0x4A2A12, 0x9A8A14, 0x404040, 0xFFFFFF      # Office wants blue-green-red


@dataclass
class Block:
    kind: str                 # heading, small, text, bullet, number, table
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class Slide:
    title: str
    lines: list[str] = field(default_factory=list)
    notes: str = ""
    rows: list[list[str]] = field(default_factory=list)


def plain(text: str) -> str:
    """Without markdown's marks: "**CPU** `scheduling`" -> "CPU scheduling"."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return re.sub(r"\*\*|__|`|(?<!\w)\*(?=\S)|(?<=\S)\*(?!\w)", "", text).strip()


def blocks(content: str) -> list[Block]:
    out: list[Block] = []
    for raw in content.replace("\r", "").split("\n"):
        line = raw.strip()
        if not line or re.fullmatch(r"[-*_]{3,}|```\w*", line):
            continue
        if line.startswith("|"):
            cells = [plain(c) for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c.strip()) for c in line.strip("|").split("|")):
                continue
            if out and out[-1].kind == "table":
                out[-1].rows.append(cells)
            else:
                out.append(Block("table", rows=[cells]))
        elif m := re.match(r"(#{1,6})\s+(.+)", line):
            out.append(Block({1: "title", 2: "heading"}.get(len(m.group(1)), "small"), plain(m.group(2))))
        elif m := re.match(r"[-*•]\s+(.+)", line):
            out.append(Block("bullet", plain(m.group(1))))
        elif m := re.match(r"\d{1,2}[.)]\s+(.+)", line):
            out.append(Block("number", plain(m.group(1))))
        else:
            out.append(Block("text", plain(line)))
    return out


def slides(content: str) -> list[Slide]:
    out: list[Slide] = []
    for b in blocks(content):
        if b.kind == "title":
            continue
        if b.kind == "heading" or not out:
            out.append(Slide(b.text if b.kind == "heading" else ""))
            if b.kind == "heading":
                continue
        here = out[-1]
        if b.kind == "text" and re.match(r"(?:speaker )?notes?\s*:", b.text, re.I):
            here.notes = f"{here.notes} {b.text.split(':', 1)[1].strip()}".strip()
        elif b.kind == "table":
            here.rows = [*here.rows, *b.rows]
        elif len(here.lines) >= MAX_BULLETS:      # too full to read: go on with another slide
            out.append(Slide(f"{here.title} (continued)" if not here.title.endswith("(continued)") else here.title, [b.text]))
        else:
            here.lines.append(b.text)
    return [s for s in out if s.title or s.lines or s.rows][:MAX_SLIDES]


def target(title: str, kind: str, folder: Path | None = None) -> Path:
    """A new file name in Documents\\IRA; "(2)" is added rather than replacing a file."""
    if folder is None:
        from .desk import roots
        folder = next((r for r in roots() if r.name == "Documents"), Path.home() / "Documents") / "IRA"
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title)
    name = " ".join(name.split()).strip(". ")[:80] or "IRA document"
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", name):
        name += " document"
    path, n = folder / f"{name}{KINDS[kind]}", 2
    while path.exists():
        path, n = folder / f"{name} ({n}){KINDS[kind]}", n + 1
    return path


def make_document(kind: str, title: str, content: str, folder: Path | None = None) -> str:
    kind = {"ppt": "presentation", "pptx": "presentation", "powerpoint": "presentation", "slides": "presentation",
            "docx": "word", "document": "word", "report": "word"}.get(kind.strip().lower(), kind.strip().lower())
    if kind not in KINDS:
        raise ActionError("I can make a presentation, a Word document or a PDF.")
    path = target(title, kind, folder)
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise ActionError("I need Word and PowerPoint on this laptop to make files.") from exc
    pythoncom.CoInitialize()
    try:
        if kind == "presentation":
            size = _presentation(win32com.client, path, plain(title), slides(content))
        else:
            size = _document(win32com.client, path, plain(title), blocks(content), pdf=kind == "pdf")
    except ActionError:
        raise
    except Exception as exc:
        raise ActionError(f"{'PowerPoint' if kind == 'presentation' else 'Word'} couldn't make the file ({type(exc).__name__}).") from exc
    finally:
        pythoncom.CoUninitialize()
    return f"I made {path.name}, {size}. It's in Documents, in the IRA folder. Check the facts before you use it."


def _presentation(client: Any, path: Path, title: str, pages: list[Slide]) -> str:
    if not pages:
        raise ActionError("There was nothing to put on the slides.")
    # PowerPoint runs only once: this joins the owner's if it is open, and then it must stay open.
    app = client.Dispatch("PowerPoint.Application")
    mine = app.Presentations.Count == 0 and not app.Visible
    deck = app.Presentations.Add(WithWindow=False)
    try:
        deck.PageSetup.SlideWidth, deck.PageSetup.SlideHeight = 960, 540
        master = deck.SlideMaster
        bar = master.Shapes.AddShape(1, 0, 0, 14, 540)
        bar.Fill.ForeColor.RGB, bar.Line.Visible = TEAL, False
        first = deck.Slides.Add(1, 1)
        first.FollowMasterBackground = False
        first.Background.Fill.ForeColor.RGB = NAVY
        first.Shapes(1).TextFrame.TextRange.Text = title
        _look(first.Shapes(1), 44, WHITE, True, (70, 170, 820, 130))
        first.Shapes(2).TextFrame.TextRange.Text = f"{datetime.date.today():%d %B %Y}".lstrip("0")
        _look(first.Shapes(2), 20, WHITE, False, (70, 310, 820, 50))
        for i, page in enumerate(pages, start=2):
            slide = deck.Slides.Add(i, 11 if page.rows else 2)
            slide.Shapes(1).TextFrame.TextRange.Text = page.title or title
            _look(slide.Shapes(1), 32, NAVY, True, (50, 28, 860, 70))
            if page.rows:
                width = max(len(r) for r in page.rows)
                rows = [(r + [""] * width)[:width] for r in page.rows][:10]
                table = slide.Shapes.AddTable(len(rows), width, 50, 125, 860, 34 * len(rows)).Table
                for y, row in enumerate(rows, 1):
                    for x, cell in enumerate(row, 1):
                        text = table.Cell(y, x).Shape.TextFrame.TextRange
                        text.Text, text.Font.Size = cell, 16
                if page.lines:
                    box = slide.Shapes.AddTextbox(1, 50, 140 + 34 * len(rows), 860, 60)
                    box.TextFrame.TextRange.Text = "\r".join(page.lines)
                    box.TextFrame.TextRange.Font.Size, box.TextFrame.TextRange.Font.Color.RGB = 18, GREY
            else:
                body = slide.Shapes(2)
                body.TextFrame.TextRange.Text = "\r".join(page.lines)
                long = sum(len(line) for line in page.lines)
                _look(body, 28 if long < 260 else 24 if long < 380 else 20 if long < 560 else 17, GREY, False, (50, 115, 860, 390))
                body.TextFrame.TextRange.ParagraphFormat.SpaceAfter = 8
            if page.notes:
                slide.NotesPage.Shapes.Placeholders(2).TextFrame.TextRange.Text = page.notes
        deck.SaveAs(str(path), 24)
        return f"a presentation with {deck.Slides.Count} slides"
    finally:
        deck.Saved = True
        deck.Close()
        if mine and app.Presentations.Count == 0:
            app.Quit()


def _look(shape: Any, size: int, colour: int, bold: bool, box: tuple[int, int, int, int]) -> None:
    shape.Left, shape.Top, shape.Width, shape.Height = box
    text = shape.TextFrame.TextRange
    text.Font.Size, text.Font.Color.RGB, text.Font.Bold = size, colour, -1 if bold else 0      # Office's own True
    text.ParagraphFormat.Alignment = 1
    shape.TextFrame.VerticalAnchor = 3 if bold else 1


def _document(client: Any, path: Path, title: str, parts: list[Block], pdf: bool) -> str:
    parts = [p for i, p in enumerate(parts) if not (p.kind == "title" and i == 0)]
    if not parts:
        raise ActionError("There was nothing to put in the document.")
    app = client.DispatchEx("Word.Application")       # a Word of its own, apart from the owner's
    app.Visible, app.DisplayAlerts = False, 0
    try:
        doc = app.Documents.Add()
        style = {"title": -2, "heading": -2, "small": -3, "text": -1, "bullet": -49, "number": -50}
        doc.Content.Text = title
        doc.Paragraphs(1).Style = -63
        fresh = True          # a new numbered list starts at 1
        for part in parts:
            doc.Content.InsertParagraphAfter()
            end = doc.Paragraphs(doc.Paragraphs.Count).Range
            if part.kind == "table":
                end.Style = -1
                width = max(len(r) for r in part.rows)
                table = doc.Tables.Add(end, len(part.rows), width)
                table.Borders.Enable = True
                for y, row in enumerate(part.rows, 1):
                    for x, cell in enumerate((row + [""] * width)[:width], 1):
                        table.Cell(y, x).Range.Text = cell
                table.Rows(1).Range.Font.Bold = True
                fresh = True
                continue
            end.Text = part.text
            last = doc.Paragraphs(doc.Paragraphs.Count).Range
            last.Style = style[part.kind]
            if part.kind == "number":
                if fresh:
                    last.ListFormat.ApplyListTemplate(last.ListFormat.ListTemplate, False, 1, 2)   # from here on, from 1
                fresh = False
            else:
                fresh = True
        doc.Sections(1).Footers(1).PageNumbers.Add(1)
        pages = doc.ComputeStatistics(2)
        if pdf:
            doc.ExportAsFixedFormat(str(path), 17)
        else:
            doc.SaveAs2(str(path), 16)
        doc.Close(0)
        return f"{pages} page{'' if pages == 1 else 's'} long"
    finally:
        app.Quit(0)
