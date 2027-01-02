# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["reportlab==5.2.*"]
# ///
"""One project's JSON as one PDF, a business summary and a technical binder: uv run --script report.py IN.json OUT.pdf.
With `document` in the JSON it is one of the single documents in DOCUMENTS instead.

It knows nothing of CAD. Nothing is made up: what the JSON does not say prints as not recorded.
"""
import functools
import html
import io
import json
import math
import os
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import reportlab
from PIL import Image as Pillow, ImageChops
from reportlab import rl_config
from reportlab.graphics.shapes import Drawing, Line, Rect
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, Image, KeepTogether, LongTable,
                                NextPageTemplate, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import IndexingFlowable, TableOfContents

GRAPHITE = colors.HexColor("#1C2126")  # text, headlines, strong rules
PAPER = colors.HexColor("#F7F4EF")  # the ground of every page
IRIS = colors.HexColor("#6B4A94")  # the one accent: section labels, links, bars
HAIRLINE = colors.HexColor("#DCD6CA")
MOSS = colors.HexColor("#3F7355")  # met, ready
EMBER = colors.HexColor("#B8452A")  # not met, not ready
GOLD = colors.HexColor("#FFB81C")  # not known, with graphite text
STONE = colors.HexColor("#7A756C")  # rules and dashed edges, never text
MARGIN, TOP, BOTTOM = 20 * mm, 24 * mm, 20 * mm  # left and right, top, bottom
PAD = 8  # between the columns of a table
NONE = "Not recorded"
PIECE = 450  # points: the most one table cell holds; a page's frame has over 670
DOCUMENTS = {"start": "Start Here", "requirements": "Requirements", "research": "Research Overview",
             "parts": "Parts List", "record": "Time and Tokens"}
# (text, fill, edge) of a status: words, fills, and a dashed edge keep them apart when printed without color
STATUS = {"met": (MOSS, PAPER, MOSS), "not met": (PAPER, EMBER, EMBER),
          "not known": (GRAPHITE, GOLD, GOLD), "not checked": (GRAPHITE, PAPER, STONE)}
KINDS = {".pdf": "Drawings", ".csv": "Parts list", ".step": "3D model", ".stp": "3D model", ".brep": "3D model",
         ".glb": "3D model for viewing", ".stl": "Mesh for 3D printing", ".3mf": "3D print file", ".dxf": "Flat pattern",
         ".mp4": "Video of the design", ".zip": "Release package"}
# A path under a user's folder holds the person's user name: only the name of the file is printed.
FOLDER = r"""(?:[^\\/\n:"'<>|]*[^\\/\s:"'<>|](?=[\\/]))"""  # may hold spaces, as the names of people do
LAST = r"""[^\\/\s:"'<>|]"""
PERSONAL = re.compile(r"""(?:(?<![A-Za-z])[A-Za-z]:|file://(?:/[A-Za-z]:)?|(?<![\w.:/\\~-])(?:[\\/][a-z](?=[\\/]))?)"""
                      rf"""[\\/]+(?:Users|home)[\\/]+(?:{FOLDER}|{LAST}+)(?:[\\/]+(?:{FOLDER}|{LAST}*))*""")
MIXED = ("Other work ran in the same conversation, and the project's share of the tokens cannot be separated, "
         "so no token counts are shown.")
CACHE_READ = "A cache read is text that the model had already read and is given again from its cache, counted each time."

WINDOWS, MAC, LINUX = "C:/Windows/Fonts/", "/System/Library/Fonts/Supplemental/", "/usr/share/fonts/"
TEXT_FONTS = [  # regular, bold
    (WINDOWS + "segoeui.ttf", WINDOWS + "seguisb.ttf"),
    (MAC + "Arial.ttf", MAC + "Arial Bold.ttf"),
    (LINUX + "truetype/dejavu/DejaVuSans.ttf", LINUX + "truetype/dejavu/DejaVuSans-Bold.ttf"),
    (LINUX + "truetype/noto/NotoSans-Regular.ttf", LINUX + "truetype/noto/NotoSans-Bold.ttf"),
    (LINUX + "truetype/liberation/LiberationSans-Regular.ttf", LINUX + "truetype/liberation/LiberationSans-Bold.ttf"),
    tuple(str(Path(reportlab.__file__).parent / "fonts" / name) for name in ("Vera.ttf", "VeraBd.ttf")),
]
# For characters the text font lacks. Fonts with PostScript outlines (some Noto CJK, PingFang) fail to load and are skipped.
MORE_FONTS = [WINDOWS + "msyh.ttc", WINDOWS + "seguisym.ttf", WINDOWS + "malgun.ttf", "/System/Library/Fonts/PingFang.ttc",
              MAC + "Arial Unicode.ttf", LINUX + "opentype/noto/NotoSansCJK-Regular.ttc",
              LINUX + "truetype/droid/DroidSansFallbackFull.ttf", LINUX + "truetype/dejavu/DejaVuSans.ttf"]
# The brand's fonts travel with this file, so that the documents look the same on every computer. The CAD sheets
# of drawing.py keep R and B.
FONTS = Path(__file__).with_name("fonts")
HEAD_FONT, TEXT, STRONG, MONO, LABEL = "Archivo", "Inter", "InterStrong", "Mono", "MonoStrong"
BRAND = {HEAD_FONT: "Archivo-ExtraBold", TEXT: "Inter-Regular", STRONG: "Inter-SemiBold",
         MONO: "SplineSansMono-Regular", LABEL: "SplineSansMono-Medium"}


def brand_fonts():
    text_fonts()  # the fallback for what the brand's fonts lack
    for name, file in BRAND.items():
        pdfmetrics.registerFont(TTFont(name, str(FONTS / f"{file}.ttf")))
    pdfmetrics.registerFontFamily(TEXT, normal=TEXT, bold=STRONG, italic=TEXT, boldItalic=STRONG)


def load(name, path):
    try:
        pdfmetrics.registerFont(TTFont(name, path))
        return name
    except Exception:  # not there, or a kind reportlab cannot embed
        return None


def text_fonts():
    for regular, bold in TEXT_FONTS:
        if load("R", regular) and load("B", bold):
            pdfmetrics.registerFontFamily("R", normal="R", bold="B", italic="R", boldItalic="B")
            return
    raise OSError("no font could be loaded")


@functools.cache
def more_fonts():
    return [name for n, path in enumerate(MORE_FONTS) if (name := load(f"F{n}", path))]


@functools.cache
def cid(name):
    pdfmetrics.registerFont(UnicodeCIDFont(name))
    return name


@functools.cache
def font_for(char, base="R"):
    """The name of a fallback font for a character, or None when the font `base` has it."""
    code = ord(char)
    if base != "R":
        if char == "\n" or code in pdfmetrics.getFont(base).face.charToGlyph:
            return None
        return font_for(char) or ("B" if base in (HEAD_FONT, STRONG, LABEL) else "R")
    if code < 0x250 or code in pdfmetrics.getFont("R").face.charToGlyph:
        return None
    for name in more_fonts():
        if code in pdfmetrics.getFont(name).face.charToGlyph:
            return name
    if 0xAC00 <= code <= 0xD7AF:
        return cid("HYSMyeongJo-Medium")
    if 0x3040 <= code <= 0x30FF:
        return cid("HeiseiMin-W3")
    return cid("STSong-Light") if code >= 0x2E80 else None


def filename(path):
    return re.split(r"[\\/]", str(path).rstrip("\\/"))[-1]


def impersonal(found):
    rest = re.split(r"[\\/]+", re.split(r"(?:Users|home)[\\/]+", found[0], maxsplit=1)[1])[1:]
    return filename("/".join(rest)) if rest else "a local folder"


def clean(text):
    text = PERSONAL.sub(impersonal, str(text).replace("\r\n", "\n").replace("\t", "    "))
    return re.sub("[\x00-\x09\x0b-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]", "", text)


def runs(text, base):
    """The text in pieces of one font each, as [font, characters]."""
    if text.isascii() and base != "R":
        return [[base, text]]  # the brand's fonts have all of it, and most text is that
    out = []
    for char in text:
        font = font_for(char, base) or base
        if out and out[-1][0] == font:
            out[-1][1] += char
        else:
            out.append([font, char])
    return out


def wide_of(text, font, size, track=0):
    return sum(pdfmetrics.stringWidth(run, f, size) for f, run in runs(text, font)) + track * size * max(len(text) - 1, 0)


def markup(text, base=TEXT):
    """Any text as reportlab markup: escaped, its spaces kept, and in fonts that have its characters."""
    out = []
    for font, run in runs(clean(text), base):
        part = re.sub("(?<= ) ", "\xa0", html.escape(run, quote=False))
        out.append(part if font == base else f'<font name="{font}">{part}</font>')
    return "".join(out).replace("\n", "<br/>")


def linked(address, base=TEXT):
    """An address as a link when it is a web address, else as plain text."""
    text = clean(address)
    if not re.match(r"https?://[^\s]+$", text, re.I):
        return markup(text, base)
    return f'<a href="{html.escape(text)}" color="{IRIS.hexval().replace("0x", "#")}">{markup(text, base)}</a>'


def style(name, size=9.5, leading=15, **more):
    return ParagraphStyle(name, fontName=more.pop("font", TEXT), fontSize=size, leading=leading,
                          textColor=more.pop("textColor", GRAPHITE), allowWidows=0, allowOrphans=0, **more)


# Lines of running text stay near 90 characters: MEASURE keeps them off the right edge.
MEASURE = 40
BODY = style("body", spaceAfter=8, rightIndent=MEASURE)
LINE = style("line", rightIndent=MEASURE)
SMALL = style("small", 8, 12, spaceAfter=12, rightIndent=MEASURE)
UNDER = style("under", 7.5, 10)
CELL = style("cell", 8.5, 12)
CELL_R = style("cell-right", 8, 12, font=MONO, alignment=2)
CELL_M = style("cell-mono", 8, 12, font=MONO)
TH = style("th", 8.5, 12, font=STRONG)
TH_R = style("th-right", 8, 12, font=LABEL, alignment=2)
BULLET = style("bullet", leftIndent=12, bulletIndent=0, spaceAfter=4, rightIndent=MEASURE, bulletFontName=TEXT)
SUB = style("sub", 12, 16, font=STRONG, spaceBefore=20, spaceAfter=8)
# What a Tracked draws: labels in spaced capitals, and headlines set a little tight.
TAG = style("tag", 6.5, 9, font=LABEL, track=0.15, caps=True)
HEADLINE = style("headline", 20, 24, font=HEAD_FONT, track=-0.02)
TITLE = style("title", 32, 36, font=HEAD_FONT, track=-0.02)
FIGURE = style("figure", 16, 20, font=HEAD_FONT, track=-0.02)
FACTS = style("facts", 8, 12, font=MONO, track=0)


def caps(text):
    """A label in capitals; what stands in brackets is mostly a unit, and a unit keeps its case."""
    return "".join(part if part.startswith("(") else part.upper() for part in re.split(r"(\([^)]*\))", text))


BREAKS = re.compile(r" (?!\(g\))")  # a lone "(g)" on a line of a head reads as a word of its own


class Tracked(Flowable):
    """Text with its letters spaced, which a Paragraph cannot do. It wraps at words."""

    def __init__(self, text, look, color=None, align=None, most=None, **more):
        super().__init__()
        text = " ".join(clean(text).split())
        self.text, self.look, self.most = caps(text) if getattr(look, "caps", False) else text, look, most
        self.color, self.align = color or look.textColor, look.alignment if align is None else align
        self.spaceBefore, self.spaceAfter = look.spaceBefore, look.spaceAfter

    def wide(self, text):
        return wide_of(text, self.look.fontName, self.look.fontSize, self.look.track)

    def fit(self, text, width):
        """How many characters of the text fit into the width, at least one."""
        low, high = 1, min(len(text), 400)
        while low < high:
            half = (low + high + 1) // 2
            low, high = (half, high) if self.wide(text[:half]) <= width else (low, half - 1)
        return low

    def wrap(self, width, available=0):
        lines, line = [], ""
        for word in BREAKS.split(self.text):
            if self.wide(trial := f"{line} {word}" if line else word) <= width:
                line = trial
                continue
            if line:
                lines.append(line)
            while len(word) > 1 and self.wide(word) > width:
                cut = self.fit(word, width)
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
        if self.most and len(lines) > self.most:
            lines = lines[:self.most]
            lines[-1] = lines[-1][:self.fit(lines[-1] + "…", width - self.wide("…"))].rstrip() + "…"
        self.lines, self.width, self.height = lines, width, len(lines) * self.look.leading
        return width, self.height

    def draw(self):
        look, canvas = self.look, self.canv
        canvas.saveState()
        canvas.setFillColor(self.color)
        for n, line in enumerate(self.lines):
            x = (self.width - self.wide(line)) * {0: 0, 1: 0.5, 2: 1}[self.align]
            words = canvas.beginText(x, self.height - n * look.leading - look.fontSize)
            words.setCharSpace(look.track * look.fontSize)
            for font, run in runs(line, look.fontName):
                words.setFont(font, look.fontSize)
                words.textOut(run)
            canvas.drawText(words)
        canvas.restoreState()


def rule(canvas, x, y, width, thick=0.5, color=HAIRLINE):
    canvas.setStrokeColor(color)
    canvas.setLineWidth(thick)
    canvas.line(x, y, x + width, y)


class Opening(Flowable):
    """What opens a part, a section, or a document: a strong rule and a headline, with a label between them. With
    `right`, the top of a cover or a single document, the label and what stands on the right are over the rule."""

    def __init__(self, label, title, look=HEADLINE, right="", before=32):
        super().__init__()
        self.title = Tracked(title, look) if title else None
        self.label = Tracked(label, TAG, color=GRAPHITE if right else IRIS, most=2) if label else None
        self.right = Tracked(right, TAG, align=2, most=2) if right else None
        self.spaceBefore, self.spaceAfter = before, 12

    def wrap(self, width, available=0):
        self.width, self.top = width, 0
        if self.label or self.right:
            side = width * 0.34 if self.right else 0
            self.top = max([part.wrap(wide, 0)[1] for part, wide in
                            ((self.label, width - side - PAD), (self.right, side)) if part])
        head = self.title.wrap(width, 0)[1] if self.title else 0
        self.height = 8 + self.top + head + (4 if self.top and self.title else 0)
        return width, self.height

    def draw(self):
        over = self.right is not None
        line = self.height - (self.top + 4 if over else 0) - 0.75
        rule(self.canv, 0, line, self.width, 1.5, GRAPHITE)
        y = self.height if over else self.height - 8
        for part, x in ((self.label, 0), (self.right, self.width - (self.right.width if self.right else 0))):
            if part:
                part.drawOn(self.canv, x, y - part.height)
        if self.title:
            self.title.drawOn(self.canv, 0, 0)


UNSAID = style("unsaid", 9.5, 20, track=0)


class Facts(Flowable):
    """Facts between hairlines, each a label over its figure, `across` in a row."""

    def __init__(self, facts, across, before=0, after=12):
        super().__init__()
        self.facts, self.across, self.spaceBefore, self.spaceAfter = facts, across, before, after  # a last one alone is wide

    def wrap(self, width, available=0):
        self.width, self.rows = width, []
        for n in range(0, len(self.facts), self.across):
            row, group = [], self.facts[n:n + self.across]
            each = width if len(group) == 1 else width / self.across
            for label, value in group:
                look = UNSAID if value == NONE else FIGURE
                if look is FIGURE:  # smaller until it fits on two lines
                    for points in (16, 13, 11, 9.5):
                        look = style("figure", points, points + 4, font=HEAD_FONT, track=-0.02)
                        if wide_of(value, HEAD_FONT, points, -0.02) <= each - PAD:
                            break
                parts = [Tracked(label, TAG, most=2), Tracked(value, look, most=3)]
                for part in parts:
                    part.wrap(each - PAD, 0)
                row.append(parts)
            tall = [max(cell[i].height for cell in row) for i in (0, 1)]
            self.rows.append((row, tall))
        self.height = sum(8 + tall[0] + 4 + tall[1] + 8 for _, tall in self.rows)
        return width, self.height

    def draw(self):
        y = self.height
        rule(self.canv, 0, y, self.width)
        for row, (label_tall, value_tall) in self.rows:
            for n, (label, value) in enumerate(row):
                x = n * self.width / self.across
                label.drawOn(self.canv, x, y - 8 - label.height)
                value.drawOn(self.canv, x, y - 8 - label_tall - 4 - value.height)
            y -= 8 + label_tall + 4 + value_tall + 8
            rule(self.canv, 0, y, self.width)


class Quoted(Paragraph):
    """Words of the person, indented behind a rule in the accent color."""

    def draw(self):
        self.canv.saveState()
        self.canv.setFillColor(IRIS)
        self.canv.rect(0, 0, 2, self.height, stroke=0, fill=1)
        self.canv.restoreState()
        super().draw()


QUOTE = style("quote", leftIndent=12, rightIndent=MEASURE)


def quoted(lines, **more):
    """Lines as one quote: no room between them, so that the rule runs on."""
    return [Quoted(markup(line) if line.strip() else "\xa0", QUOTE if n < len(lines) - 1 or not more
                   else style("quote-end", leftIndent=12, rightIndent=MEASURE, **more)) for n, line in enumerate(lines)]


def P(text, look=BODY):
    return Paragraph(markup(text, look.fontName), look)


def said(value):
    return NONE if value is None or value == "" else str(value)


def known(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def num(value, places=None):
    """A number with its thousands marked. With no places, up to two and no trailing zeros."""
    if not known(value):
        return said(value) if isinstance(value, str) else NONE
    digits = 2 if places is None else places
    if value and not round(value, digits):
        return f"{value:.3g}"  # small, never shown as zero
    text = f"{value:,.{digits}f}"
    return text.rstrip("0").rstrip(".") if places is None and "." in text else text


def unit(value, name, places=None):
    return f"{num(value, places)} {name}" if known(value) else NONE


def mass(grams):
    if known(grams) and abs(grams) >= 1000:
        return unit(grams / 1000, "kg")
    return unit(grams, "g")


def size(values, units):
    if not values or not all(known(v) for v in values):
        return NONE
    return " × ".join(num(v) for v in values) + (" in" if units == "inch" else " mm")


def duration(seconds):
    if not known(seconds):
        return NONE
    if seconds < 59.5:
        whole = math.floor(seconds + 0.5)
        return "under 1 s" if seconds > 0 and not whole else f"{whole} s"
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:,} h {minutes} min" if hours else f"{minutes} min"


def zone(data):
    """The person's time zone when the JSON gives it, never this computer's: every computer makes the same report."""
    offset = data.get("utc_offset")
    if not known(offset) or abs(offset) >= 1440:
        return timezone.utc, "UTC"
    hours, minutes = divmod(int(abs(offset)), 60)
    name = f"UTC{'-' if offset < 0 else '+'}{hours}" + (f":{minutes:02}" if minutes else "")
    return timezone(timedelta(minutes=int(offset))), name


def when(stamp, where):
    try:
        return datetime.fromtimestamp(stamp, where).strftime("%Y-%m-%d %H:%M") if known(stamp) else NONE
    except (OverflowError, OSError, ValueError):
        return NONE


def total(values):
    """The sum, or None when any part of it is missing."""
    values = list(values)
    return sum(values) if values and all(known(v) for v in values) else None


def items(data, key):
    return [x for x in data.get(key) or [] if x is not None]


def cell_of(text, width, kind):
    """Text that fits on one line in one font stays a string: a tenth of the work of a paragraph. `kind` is the
    third of a column: True for numbers, "mono" for part numbers and dates, else False."""
    text, look = clean(text), CELL_R if kind is True else CELL_M if kind else CELL
    font = look.fontName
    if "\n" not in text and not any(font_for(c, font) for c in text) and pdfmetrics.stringWidth(text, font, look.fontSize) <= width:
        return text
    return P(text, look)


def pieces(cell, width):
    """A cell as one or more, none taller than PIECE."""
    if isinstance(cell, (str, Drawing, Status)):
        return [cell]
    out, used, queue = [[]], 0, list(cell) if isinstance(cell, list) else [cell]
    while queue:
        flowable = queue.pop(0)
        tall = flowable.wrap(width, 1e6)[1]
        if used + tall <= PIECE:
            out[-1].append(flowable)
            used += tall
            continue
        parts = flowable.split(width, PIECE - used)
        if len(parts) == 2:
            out[-1].append(parts[0])
            queue.insert(0, parts[1])
        elif out[-1]:
            queue.insert(0, flowable)
        else:
            out[-1].append(flowable)  # nothing to split it by
            continue
        out.append([])
        used = 0
    return out


def cut_rows(rows, widths):
    """Rows none of which is taller than a page. A tall row is cut here into several: reportlab's own splitting inside
    a row draws below the page with some fonts."""
    out = []
    for row in rows:
        columns = [pieces(cell, width - PAD) for cell, width in zip(row, widths)]
        out += [[column[n] if n < len(column) else "" for column in columns] for n in range(max(map(len, columns)))]
    return out


def head_width(head):
    """The least width of a column that breaks no word of its head."""
    return max((wide_of(word, LABEL, TAG.fontSize, TAG.track) for word in BREAKS.split(caps(head))), default=0) + PAD + 1


def table(width, columns, rows, over=None):
    """columns are (heading, weight, kind as in cell_of); a cell is text or a flowable. The head repeats on each page,
    and with it a line `over` all columns."""
    whole, least = sum(weight for _, weight, _ in columns), [head_width(head) for head, _, _ in columns]
    widths = [max(width * weight / whole, low) for (_, weight, _), low in zip(columns, least)]
    share = (sum(widths) - width) / (sum(widths) - sum(least) or 1)  # of their room, for the columns whose head needs more
    widths = [wide - share * (wide - low) for wide, low in zip(widths, least)]
    ends = [PAD] * (len(columns) - 1) + [0]  # the outer edges of a table are those of the text
    cells = [[Tracked(head, TAG, align=2 if kind is True else 0) if head else "" for head, _, kind in columns]]
    for row in rows:
        cells.append([cell_of(cell, widths[n] - PAD, columns[n][2]) if isinstance(cell, str) else cell
                      for n, cell in enumerate(row)])
    cells = cut_rows(cells, widths)
    # Given once, or reportlab measures every row left at every page break: minutes for 2,000 parts.
    heights = [max(CELL.leading if isinstance(cell, str) else height(cell if isinstance(cell, list) else [cell], w - PAD)
                   for cell, w in zip(row, widths)) + 10 for row in cells]
    top = 1 if over else 0
    if over:
        cells.insert(0, [P(over, TH), *[""] * (len(columns) - 1)])
        heights.insert(0, height([cells[0][0]], width) + 10)
    out = LongTable(cells, colWidths=widths, rowHeights=heights, repeatRows=1 + top, spaceAfter=12)
    body = 1 + top
    out.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("VALIGN", (0, top), (-1, top), "BOTTOM"),
        ("FONT", (0, body), (-1, -1), TEXT, CELL.fontSize, CELL.leading),
        *(("FONT", (n, body), (n, -1), MONO, CELL_M.fontSize, CELL_M.leading)
          for n, (_, _, kind) in enumerate(columns) if kind),
        ("TEXTCOLOR", (0, 0), (-1, -1), GRAPHITE), ("TOPPADDING", (0, 0), (-1, -1), 5),
        *(("TOPPADDING", (n, body), (n, -1), 5.5) for n, (_, _, kind) in enumerate(columns) if kind),  # one baseline
        *(("ALIGN", (n, body), (n, -1), "RIGHT") for n, (_, _, kind) in enumerate(columns) if kind is True),
        *([("SPAN", (0, 0), (-1, 0))] if over else []),
        *([("LINEBELOW", (0, body), (-1, -2), 0.5, HAIRLINE)] if len(cells) > body + 1 else []),
        ("LINEBELOW", (0, top), (-1, top), 1, GRAPHITE),
        *([("LINEBELOW", (0, -1), (-1, -1), 0.5, GRAPHITE)] if len(cells) > body else []),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        *(("RIGHTPADDING", (n, 0), (n, -1), end) for n, end in enumerate(ends)),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return out


def height(flowables, width):
    return sum(f.wrap(width, 1e6)[1] + f.getSpaceBefore() + f.getSpaceAfter() for f in flowables)


def block(heading, flowables, width):
    """A short block stays whole."""
    whole = [heading, *flowables]
    if len(flowables) < 12 and height(whole, width) < 230:
        return [KeepTogether(whole)]
    return whole


def start_height(flowable, width):
    """How much room a flowable needs to begin on a page."""
    if isinstance(flowable, KeepTogether):
        return height(flowable._content, width)
    if isinstance(flowable, Table):
        flowable.wrap(width, 1e6)
        tall = sum(flowable._rowHeights)
        return tall if tall < 150 else sum(flowable._rowHeights[:flowable.repeatRows + 1])  # a short table stays whole
    whole = height([flowable], width)
    return min(whole, 48) if isinstance(flowable, Paragraph) else whole


def keep_headings(story, width, tall):
    """A new page before any heading that would be left alone at the foot of one."""
    out, heads = [], []
    for flowable in story:
        if hasattr(flowable, "entry"):
            heads.append(flowable)
            continue
        if heads:
            need = height(heads, width) + start_height(flowable, width) + 8
            out += [CondPageBreak(min(need, tall - 1)), *heads]
            heads = []
        out.append(flowable)
    return out + heads


def heading(text, look, level=None, label=""):
    """A sub-head, or with another look the opening of a part or section, whose number stands in its label."""
    if look in (SUB, TH):
        out = P(text, look)
    else:
        title = re.sub(r"^(\d+|Part \w:|Appendix:) ", "", text)
        out = Opening(label, title[:1].upper() + title[1:], TITLE if label.startswith("Part") else look)
    out.entry = None if level is None else (level, text)  # every heading has one: keep_headings looks for it
    return out


def bullets(lines):
    return [Paragraph(line, BULLET, bulletText="•") for line in lines]


def picture(path, width, tall):
    """The picture fitted into a box, or None when it is missing or damaged."""
    path = str(path or "")
    if path.startswith(("\\\\", "//")) or not os.path.isfile(path):  # a share would be the network
        return None
    try:
        with Pillow.open(path, formats=["PNG", "JPEG"]) as image:
            image.load()
        flat = image.convert("RGBA")
        flat = Pillow.alpha_composite(Pillow.new("RGBA", flat.size, "white"), flat).convert("RGB")
        # what differs from the corner by more than a trace of shadow is the model
        box = ImageChops.difference(flat, Pillow.new("RGB", flat.size, flat.getpixel((0, 0))))
        box = box.convert("L").point(lambda v: 255 if v > 16 else 0).getbbox()
        w, h = flat.size
        if box:
            edge = max(w, h) // 50
            box = max(box[0] - edge, 0), max(box[1] - edge, 0), min(box[2] + edge, w), min(box[3] + edge, h)
            flat = flat.crop(box)
        ground = Pillow.new("RGB", flat.size, tuple(round(255 * v) for v in PAPER.rgb()))
        source, (w, h) = io.BytesIO(), flat.size
        ImageChops.multiply(flat, ground).save(source, "PNG")
        source.seek(0)
        scale = min(width / w, tall / h)
        return Image(source, w * scale, h * scale, hAlign="LEFT")
    except Exception:  # any damage: the report goes on without it
        return None


def missing(path):
    return f"Picture missing or damaged, left out: {Path(str(path)).name}"


def cover(data, width, tall):
    title = said(data.get("title"))
    for points in (44, 32, 20):  # the title is whole on the cover, smaller when it is long
        look = style("cover", points, round(points * 1.1), font=HEAD_FONT, track=-0.02)
        if Tracked(title, look).wrap(width, 0)[1] <= 3 * look.leading:
            break
    top = [Opening("Project report", "", right=said(data.get("number")), before=0), Spacer(0, 8),
           Tracked(title, look), Spacer(0, 12), P("Business summary and technical binder", LINE)]
    people = [f"{label} {data[key]}" for key, label in (("prepared_for", "Prepared for"), ("prepared_by", "Prepared by"))
              if data.get(key)]
    top += [P(line, LINE) for line in people]
    model, open_count = data.get("summary_of_model") or {}, len(items(data.get("summary") or {}, "open"))
    foot = [P(f"Open questions: {open_count}", style("open", font=STRONG, spaceAfter=8))] if open_count else []
    foot.append(Facts([("Date", said(data.get("date"))), ("Build", said(data.get("build"))),
                       ("Parts", num(model.get("parts"))), ("Mass", mass(model.get("mass")))], 4, after=0))
    free = tall - height(top, width) - height(foot, width) - 4
    path, middle = data.get("cover"), []
    if path and free > 104:
        image = picture(path, width, free - 64)
        middle = [image or P(missing(path), SMALL)]
        if image:
            image.hAlign = "CENTER"
    rest = max(free - height(middle, width), 0)
    return [*top, Spacer(0, rest / 2), *middle, Spacer(0, rest / 2), *foot]


def unsure(requirements):
    """(how many are neither met nor not met, what they are)."""
    left = [r.get("result") for r in requirements if r.get("result") not in ("met", "not met")]
    return len(left), "not checked or not known" if "not known" in left else "not checked"


def requirement_counts(requirements):
    met = sum(r.get("result") == "met" for r in requirements)
    failed = sum(r.get("result") == "not met" for r in requirements)
    (left, what), by_hand = unsure(requirements), sum(bool(r.get("by_hand")) for r in requirements)
    return (f"Met: {met}. Not met: {failed}. {what.capitalize()}: {left}."
            + (f" Results written by hand, not measured: {by_hand}." if by_hand else ""))


def findings(checks):
    if not checks or checks.get("error"):
        return NONE
    count = checks.get("findings")  # as the panel counts them: the rows here are grouped by name
    if count is None:
        count = len(items(checks, "overlaps")) + len(items(checks, "motion")) + len(items(checks, "loose"))
        count += sum(len(items(m, "findings")) for m in items(checks, "making"))
        count += len(items(checks.get("screws") or {}, "findings"))
        count += sum(s.get("ok") is False for s in items(checks, "strength")) + (checks.get("over") or 0) + (checks.get("broken") or 0)
    return f"{count:,}"


def token_total(data):
    keys = ("input", "output", "cache_read", "cache_write")
    return total(row.get(key) for row in items(data, "tokens") for key in keys)


def new_tokens(rows):
    """Input, output, and cache writes: what was not read before."""
    return total(row.get(key) for row in rows for key in ("input", "output", "cache_write"))


def summary_lists(data):
    """The lists of the business summary, as (heading, lines of markup, where the rest is)."""
    s = data.get("summary") or {}
    unmet = [markup(f"{said(r.get('result') or 'not checked').capitalize()}: {said(r.get('requirement'))} "
                    f"({said(r.get('measured') or r.get('value'))})")
             for r in items(data, "requirements") if r.get("result") != "met"]
    decisions = [f"{markup(said(d.get('what')))}. Why: {markup(said(d.get('why')))}".replace("..", ".")
                 for d in items(s, "decisions")]
    questions = [markup(f"Open: {x}") for x in items(s, "open")] + [markup(f"Risk: {x}") for x in items(s, "risks")]
    return [("Requirements not met or not checked", unmet, "section 2"),
            ("Decisions", decisions, "section 4"),
            ("Open questions and risks", questions, "the appendix"),
            ("Next steps", [markup(x) for x in items(s, "next")], "the appendix")]


def business(data, width, limit):
    s = data.get("summary") or {}
    requests = items(data, "requests")
    out = [heading("Purpose", SUB), P(said(s.get("purpose")))]
    if requests:
        first = str(requests[0].get("text") or "")
        cut = re.match(r"\s*(?:\S+\s+){0,59}\S+", first)
        short = (cut.group() if cut else "")[:500]
        more = "… The full request is in section 1." if len(short) < len(first.strip()) else ""
        out += [P("The first request, in the words used:", style("lead", spaceAfter=4)),
                Quoted(f"“{markup(short)}{'' if more else '”'}{markup(more)}", style("first", leftIndent=12,
                       rightIndent=MEASURE, spaceAfter=8))]
    out += [heading("Result", SUB), P(said(s.get("result")))]

    model, requirements = data.get("summary_of_model") or {}, items(data, "requirements")
    mixed = data.get("tokens_mixed") is True
    figures = [("Parts", num(model.get("parts"))), ("Mass", mass(model.get("mass"))),
               ("Size", size(model.get("size"), data.get("units"))), ("Check findings", findings(data.get("checks"))),
               ("Time worked", duration(total(t.get("seconds") for t in items(data, "time")))),
               ("New tokens", "Not separable" if mixed else num(new_tokens(items(data, "tokens")))),
               ("Cache reads", "Not separable" if mixed else num(total(m.get("cache_read") for m in items(data, "tokens"))))]
    out += [Facts(figures, 4, before=12)]
    if mixed or items(data, "tokens"):
        out.append(P(MIXED if mixed else f"New tokens are input, output, and cache writes. {CACHE_READ}", SMALL))
    if known(model.get("missing_mass")) and model["missing_mass"]:
        out.append(P(f"Parts with no mass, not in the total: {num(model['missing_mass'])}.", SMALL))

    lists = summary_lists(data)
    for number, (name, lines, place) in enumerate(lists):
        if number == 0:
            head = [heading("Requirements at a glance", SUB),
                    P(requirement_counts(requirements) if requirements else "No requirements were recorded.")]
            out += head
            if not lines:
                continue
        elif name == "Next steps" and not lines:
            continue
        shown = lines[:limit]
        if len(lines) > len(shown):
            shown.append(markup(f"{len(lines) - len(shown):,} more in {place}."))
        body = bullets(shown) or [P(NONE + ".")]
        out += body if number == 0 else [heading(name, SUB), *body]
    return out


def fitted_business(data, width, tall):
    """Two pages at most: long lists are shortened, and what they leave out is printed further on."""
    for limit in (None, 14, 9, 6, 4, 2, 1):
        out = business(data, width, limit)
        if height(out, width) < 2 * tall - 100:
            break
    return out, limit


def at(stamp, where, label):
    time = when(stamp, where)
    return "time not recorded" if time == NONE else f"{time} {label}"


def requests_section(data, width):
    where, label = zone(data)
    out = []
    for n, r in enumerate(items(data, "requests"), 1):
        lines = quoted(clean(r.get("text") or NONE).split("\n"))
        out += block(heading(f"Request {n}, {at(r.get('time'), where, label)}", SUB), lines, width)
    if not out:
        out = [P("No request was recorded.")]
    asked = items(data, "questions")
    if asked:
        out.append(heading("Questions and answers", SUB))
    for n, q in enumerate(asked, 1):
        answer = q.get("answer")
        out.append(KeepTogether([P(f"Question {n}, {at(q.get('time'), where, label)}: {said(q.get('question'))}", LINE),
                                 Spacer(0, 4),
                                 *quoted([f"Answer: {answer}" if answer is not None else "Not answered."], spaceAfter=12)]))
    return out


class Status(Flowable):
    """A result as a label: its word in capitals, in a sharp box."""

    def __init__(self, word, width):
        super().__init__()
        self.word, self.width, self.height = word, min(width, 62), 12

    def wrap(self, width, available=0):
        return self.width, self.height

    def draw(self):
        ink, fill, edge = STATUS[self.word]
        canvas = self.canv
        canvas.saveState()
        canvas.setFillColor(fill)
        canvas.setStrokeColor(edge)
        canvas.setLineWidth(0.75)
        if self.word == "not checked":
            canvas.setDash(2, 1.5)
        canvas.rect(0.4, 0.4, self.width - 0.8, self.height - 0.8, stroke=1, fill=1)
        canvas.restoreState()
        text = Tracked(self.word, TAG, color=ink, align=1)
        text.wrap(self.width, 0)
        text.drawOn(canvas, 0, 1.5)


def requirements_section(data, width):
    def checked(r):
        if r.get("measured"):  # dark, what was written by hand stays gray
            how = f"<b>{'Measured in this build' if r.get('result') in ('met', 'not met') else 'Not known'}:</b> {markup(r['measured'])}"
            return [Paragraph(markup(said(r.get("check"))), CELL), Paragraph(how, style("measured", 8, 11))]
        return stacked(markup(said(r.get("check"))), "Written by hand, not measured") if r.get("by_hand") else said(r.get("check"))

    def result(r):
        word = str(r.get("result") or "").lower()
        return Status(word, width * 28 / 170 - PAD) if word in STATUS else said(r.get("result"))

    requirements = items(data, "requirements")
    rows = [[str(n), *(said(r.get(k)) for k in ("requirement", "value", "source")), checked(r), result(r)]
            for n, r in enumerate(requirements, 1)]
    if not rows:
        return [P("No requirements were recorded.")]
    return [P(requirement_counts(requirements)),
            table(width, [("No.", 8, "mono"), ("Requirement", 32, False), ("Value", 31, False), ("Source", 27, False),
                          ("How checked", 44, False), ("Result", 28, False)], rows)]


def stacked(first, *rest):
    """A cell of two lines, the second smaller; both are markup."""
    return [Paragraph(first, CELL), *(Paragraph(x, UNDER) for x in rest if x)]


def research_section(data, width):
    where, label = zone(data)
    out = []
    rows = [[stacked(markup(said(d.get("title"))), linked(d.get("address") or "")),
             *(said(d.get(k)) for k in ("version", "place", "used_for"))] for d in items(data, "documents")]
    out += block(heading("Documents used", SUB), [
        table(width, [("Title and address", 62, False), ("Version", 20, False), ("Place", 20, False),
                      ("What was taken from it", 58, False)], rows) if rows else P("No documents were recorded.")], width)
    groups = {}  # a table for each who opened: a long name of an agent is said once, not in every row
    for o in items(data, "opened"):
        what = filename(said(o.get("what"))) if o.get("how") == "file" else said(o.get("what"))
        groups.setdefault(str(o.get("by") or ""), []).append(
            [when(o.get("time"), where), said(o.get("how")), Paragraph(linked(what), CELL)])
    tables = [table(width, [(f"Time ({label})", 31, "mono"), ("How", 14, False), ("Address, words, or name", 125, False)],
                    rows, over=f"By {by[:200]}" if by else "In the main conversation" if len(groups) > 1 else None)
              for by, rows in groups.items()]
    out += block(heading("What was opened and searched", SUB), tables or [P("Nothing opened or searched was recorded.")], width)
    return out


def picture_grid(pictures, width, tall):
    """Two pictures to a row, each with its caption close under it."""
    widths = [(width + 12) / 2, (width - 12) / 2]
    cells = []
    for p in pictures:
        image = picture(p.get("file"), widths[1], tall * 0.27)
        caption = str(p.get("caption") or "")
        if not image:
            caption = f"{caption}\n{missing(p.get('file') or 'no file named')}".strip()
        under = Paragraph(markup(caption), style("caption", 8, 11))
        cells.append([image, Spacer(0, 4), under] if image else [under])
    if len(cells) % 2:
        cells.append("")
    rows = cut_rows([cells[n:n + 2] for n in range(0, len(cells), 2)], [widths[1] + PAD] * 2)  # a caption can be long
    out = Table(rows, colWidths=widths, spaceAfter=8)
    out.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (0, -1), 12), ("RIGHTPADDING", (1, 0), (1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
    ]))
    return out


def assembly_rows(assemblies):
    """(level, name, parts, mass, limit), with the copies of an assembly (the same name but for ~2) in one row.
    One with a limit has a row of its own, as each copy has its own limit."""
    def key(a):
        level = a.get("level") if known(a.get("level")) else 0
        return level, re.sub(r"~\d+$", "", said(a.get("name")))

    copied = {key(a) for a in assemblies if key(a)[1] != said(a.get("name"))}
    groups = {}
    for n, a in enumerate(assemblies):
        groups.setdefault(key(a) if key(a) in copied and not known(a.get("max")) else n, []).append(a)
    for group in groups.values():
        level, name = key(group[0])
        if len(group) == 1:
            yield level, said(group[0].get("name")), group[0].get("parts"), group[0].get("mass"), group[0]
        else:
            yield (level, f"{name}, {len(group)} of these", total(a.get("parts") for a in group),
                   total(a.get("mass") for a in group), {})


def design_section(data, width, tall):
    rows, assemblies = [], items(data, "assemblies")
    limited = any(known(a.get("max")) for a in assemblies)
    columns = [("Assembly", 110, False), ("Parts", 25, True), ("Mass (g)", 35, True),
               *([("Limit (g)", 70, True)] if limited else [])]
    for level, name, parts, grams, limit in assembly_rows(assemblies):
        indent = style("tree", 8.5, 12, leftIndent=12 * min(max(level, 0), 8))
        rows.append([P(name, indent), num(parts), num(grams, 1)])
        if limited:
            most = limit.get("max")
            word = ", over" if limit.get("over") else ", not known if kept" if limit.get("unknown") else ""
            places = 1
            while limit.get("over") and places < 6 and num(grams, places) == num(most, places):
                places += 1  # until the two read differently
            rows[-1][2] = num(grams, places)
            rows[-1].append(num(most, places) + word if known(most) else "")
    out = block(heading("Assembly tree", SUB), [
        table(width, columns, rows)
        if rows else P("No assemblies were recorded.")], width)
    pictures = items(data, "pictures")
    out += [heading("Pictures", SUB),
            picture_grid(pictures, width, tall) if pictures else P("No pictures were recorded.")]
    return out + decisions_in_full(data, width)


def decisions_in_full(data, width):
    lines = [f"<b>{markup(said(d.get('what')))}</b><br/>Why: {markup(said(d.get('why')))}"
             for d in items(data.get("summary") or {}, "decisions")]
    return block(heading("Decisions in full", SUB), bullets(lines) or [P("No decisions were recorded.")], width)


def numbered(name):
    """A part's number and its name, when the name starts with a number such as GBX-101."""
    found = re.match(r"([A-Za-z0-9]{1,8}(?:-[A-Za-z0-9]{1,8}){0,3}-\d{2,6})\s+(.+)", name, re.S)
    return found.groups() if found else ("", name)


def shared_widths(width, columns, rows, least={}):
    """Columns are (heading, fixed width or None, kind); those with None share the rest by what they hold.
    `least` is what some of them need so that nothing in them wraps that must not."""
    def wide(text, kind):
        look = CELL_M if kind else CELL
        return wide_of(clean(text), look.fontName, look.fontSize) + PAD + 1

    floor, want = {}, {}
    for n, (head, fixed, kind) in enumerate(columns):
        if fixed is None:
            floor[n] = max(head_width(head), least.get(head, 0))
            want[n] = max([floor[n], *(min(wide(row[n], kind), 250) for row in rows)])
    columns = [(head, fixed and max([fixed, head_width(head), *(wide(word, kind) for row in rows for word in str(row[n]).split())]), kind)
               for n, (head, fixed, kind) in enumerate(columns)]
    left = width - sum(fixed or 0 for _, fixed, _ in columns)
    spare, more = left - sum(floor.values()), sum(want[n] - floor[n] for n in want)
    share = {}
    if more > spare:  # the short ones get all they want, what is left goes to the long ones
        for i, n in enumerate(sorted(want, key=lambda n: want[n] - floor[n])):
            share[n] = floor[n] + min(want[n] - floor[n], spare / (len(want) - i))
            spare -= share[n] - floor[n]
    else:
        share = {n: want[n] * left / sum(want.values()) for n in want}
    return [(head, share[n] if fixed is None else fixed, kind) for n, (head, fixed, kind) in enumerate(columns)]


def filled(columns, rows):
    """The columns and rows without those columns that hold nothing in any row."""
    keep = [n for n in range(len(columns)) if any(row[n] not in ("", "-", NONE) for row in rows)]
    return [columns[n] for n in keep], [[row[n] for n in keep] for row in rows]


def parts_table(width, columns, rows, least={}):
    """The first cell of a row is the number; a cell of two lines is "text\nsmall text". A hyphen is explained under
    the table."""
    numbers = [wide_of(clean(row[0]), MONO, CELL_M.fontSize) for row in rows]
    columns[0] = ("Number", min(max([36, *numbers]) + PAD + 1, 90), "mono")
    columns, rows = filled(columns, rows)
    firsts = [[cell.split("\n")[0] if isinstance(cell, str) else cell for cell in row] for row in rows]
    cells = [[stacked(*map(markup, cell.split("\n", 1))) if "\n" in cell else cell for cell in row] for row in rows]
    out = [table(width, shared_widths(width, columns, firsts, least), cells)]
    if any("-" in row for row in rows):
        out.append(P("A hyphen means that the model does not say.", SMALL))
    return out


def modeled(value, places=None):
    """What the model says of a part, or a hyphen."""
    if places is None:
        return "-" if value is None or value == "" else str(value)
    return num(value, places) if known(value) else "-"


def order_section(data, width):
    """What to order from each vendor. Data kept by an older version has none."""
    def money(value, currency, places=2):
        return f"{num(value, places)} {currency}" if known(value) else ""

    def each(price, currency):  # a cheap pack keeps its fractions of a cent, or the total would not add up
        return money(price, currency, 4 if known(price) and round(price, 2) != price else 2)

    out = []
    for vendor in items(data.get("order") or {}, "vendors"):
        rows = [[stacked(markup(said(x.get("part"))), linked(x.get("link") or "")), str(x.get("number") or ""),
                 num(x.get("needed")), num(x.get("pack")), num(x.get("packs")),
                 each(x.get("price"), x.get("currency")) or "No price", money(x.get("total"), x.get("currency"))]
                for x in items(vendor, "lines")]
        totals = ", ".join(money(total, currency) for currency, total in items(vendor, "totals"))
        foot = [f"Subtotal: {totals}" if totals else "", vendor.get("note")]
        columns = [("Part", 55, False), ("Number", 30, "mono"), ("Needed", 16, True), ("Pack", 18, True),
                   ("Packs", 14, True), ("Price of a pack", 25, True), ("Total", 25, True)]
        if rows:  # the first column holds paragraphs, which are never empty
            columns, rows = filled(columns, rows)
        out += [heading(said(vendor.get("vendor")), TH), table(width, columns, rows),
                P(" ".join(f"{x}." for x in foot if x), BODY)]
    return out


def parts_section(data, width):
    units, rows, needs = data.get("units"), [], 0
    for p in items(data, "make"):
        number, name = numbered(said(p.get("name")))
        each, count = p.get("mass"), p.get("quantity")
        measures = size(p.get("size"), units) if p.get("size") else ""
        needs = max(needs, wide_of(measures, TEXT, UNDER.fontSize) + PAD + 1)  # a size never wraps
        rows.append([number, f"{name}\n{measures}" if measures else name, num(count), modeled(p.get("process")),
                     modeled(p.get("material")), modeled(each, 1),
                     modeled(each * count if known(each) and known(count) else None, 1)])

    out = block(heading("To make", SUB), parts_table(
        width, [None, ("Name", None, False), ("Qty", 30, True), ("Process", None, False), ("Material", None, False),
                ("Mass each (g)", 48, True), ("Mass total (g)", 48, True)], rows, {"Name": needs})
        if rows else [P("No parts to make were recorded.")], width)
    rows = []
    for p in items(data, "buy"):
        if p.get("order"):  # it stands under its vendor
            continue
        number, name = numbered(said(p.get("name")))
        each, count = p.get("mass"), p.get("quantity")
        rows.append([number, name, num(count), modeled(p.get("material")),
                     modeled(each * count if known(each) and known(count) else None, 1)])
    buy = order_section(data, width)
    if rows:
        buy += [heading("No vendor yet", TH)] if buy else []
        buy += parts_table(width, [None, ("Name", None, False), ("Qty", 30, True), ("Material", None, False),
                                   ("Mass total (g)", 48, True)], rows)
    out += block(heading("To buy", SUB), buy or [P("No bought parts were recorded.")], width)
    rows = [[said(w.get("name")), said(w.get("gauge")), said(w.get("color")), num(w.get("length")),
             said(w.get("from")), said(w.get("to"))] for w in items(data, "wires")]
    out += block(heading("Wires", SUB), [
        table(width, *filled([("Name", 36, False), ("Gauge", 20, False), ("Color", 18, False),
                              (f"Length ({'in' if units == 'inch' else 'mm'})", 22, True), ("From", 37, False),
                              ("To", 37, False)], rows)) if rows else P("No wires were recorded.")], width)
    return out


def checks_section(data, width):
    checks = data.get("checks")
    if not checks:
        return [P("The checks were still running when this report was made." if data.get("checking") else "No checks were recorded.")]
    out = []
    build, took = checks.get("build"), checks.get("seconds")
    out.append(P(f"Checks ran on build {said(build)} and took {duration(took)}."))
    if build is not None and build != data.get("build"):
        out.append(P(f"The report is of build {said(data.get('build'))}: these results are of another build."))
    if checks.get("error"):
        out.append(P(f"The checks reported an error: {checks['error']}"))

    fit = [P(f"Fits checked: {num(checks.get('fits'))}.")]
    rows = [[said(o.get("a")), said(o.get("b")), num(o.get("count")), num(o.get("volume")), num(o.get("depth"))]
            for o in items(checks, "overlaps")]
    fit.append(table(width, [("Part", 55, False), ("Overlaps with", 55, False), ("Count", 16, True),
                             ("Volume (mm³)", 25, True), ("Depth (mm)", 19, True)], rows)
               if rows else P("No overlaps were reported."))
    if items(checks, "motion"):
        unit = lambda m: "°" if m.get("kind") == "hinge" else " mm"
        fit.append(P("These collide while a joint moves and the others stand as built:"))
        fit.append(table(width, [("Part", 50, False), ("Collides with", 50, False), ("Joint", 35, False), ("From", 17, True), ("To", 18, True)], [
            [said(m.get("a")), said(m.get("b")), said(m.get("joint")), num(m.get("from")) + unit(m), num(m.get("to")) + unit(m)]
            for m in items(checks, "motion")]))
    loose = [markup(", ".join(map(str, g)) if isinstance(g, list) else str(g)) for g in items(checks, "loose")]
    fit += [P("Loose parts:" if loose else "No loose parts were reported."), *bullets(loose)]
    if items(checks, "unclosed"):
        fit.append(P(f"Not closed solids, so overlaps with them can be missed, as built or in motion: {', '.join(map(str, items(checks, 'unclosed')))}."))
    out += block(heading("Fit", SUB), fit, width)

    screws = checks.get("screws") or {}
    if screws.get("checked") or items(screws, "skipped"):
        left = "".join(f" Not checked: {num(s.get('count'))}, {said(s.get('why'))}." for s in items(screws, "skipped"))
        rows = [[said(f.get("name")), said(f.get("in")), num(f.get("count")), said(f.get("text"))] for f in items(screws, "findings")]
        out += block(heading("Screwed joints", SUB), [
            P(f"Screws checked: {num(screws.get('checked'))}.{left}"),
            table(width, [("Screw", 40, False), ("In", 40, False), ("Count", 16, True), ("Finding", 74, False)], rows)
            if rows else P("No screwed joint findings were reported.")], width)

    if checks.get("limits"):
        out += block(heading("Mass limits", SUB), [
            P(f"Over the limit: {num(checks.get('over'))} of {num(checks['limits'])}. Not known if kept: "
              f"{num(checks.get('open'))}. The assembly tree shows each.")], width)

    rows = [[said(m.get("name")), num(m.get("quantity")), said(m.get("process")),
             "\n".join(map(str, items(m, "findings"))) or "None reported"] for m in items(checks, "making")]
    out += block(heading("Making", SUB), [
        table(width, [("Part", 45, False), ("Qty", 12, True), ("Process", 30, False), ("Findings", 83, False)], rows)
        if rows else P("No making findings were reported.")], width)

    cases = items(checks, "strength")
    rows, notes = [], []
    for s in cases:
        limit = f"\nlimit {num(s['limit'])}" if s.get("limit") is not None else ""
        result = {True: "Passes", False: "Fails"}.get(s.get("ok"), NONE)
        # no frequency: not solved, so nothing is known about buckling either
        buckling = (NONE if s.get("frequency") is None else "Does not buckle" if s.get("buckling") is None
                    else num(s["buckling"], 2))
        above = f"\nat least {num(s['above'])}" if s.get("above") is not None else ""
        rows.append([said(s.get("name")), num(s.get("stress"), 1), num(s.get("yield")), num(s.get("safety"), 2),
                     num(s.get("needs")), num(s.get("deflection")) + limit, buckling, num(s.get("frequency"), 1) + above,
                     result])
        notes += [markup(f"{said(s.get('name'))}: {note}") for note in items(s, "notes")]
    strength = [table(width, [("Part and load case", 44, False), ("Stress (MPa)", 16, True), ("Yield (MPa)", 14, True),
                              ("Safety", 16, True), ("Needed", 16, True), ("Deflection (mm)", 22, True),
                              ("Buckling (times load)", 18, True), ("Frequency (Hz)", 20, True),
                              ("Result", 15, False)], rows), *bullets(notes)] \
        if rows else [P("No strength studies were recorded.")]
    out += block(heading("Strength", SUB), strength, width)

    open_checks, what = unsure(items(data, "requirements"))
    lines = [f"Strength was studied for the cases listed above ({len(cases):,}). Nothing else was studied for strength."
             if cases else "No part was studied for strength."]
    if open_checks:
        lines.append(f"Requirements {what}: {open_checks:,} (see section 2).")
    lacking = (data.get("summary_of_model") or {}).get("missing_mass")
    if lacking:
        lines.append(f"Parts with no recorded mass: {num(lacking)}.")
    out += block(heading("What is not covered", SUB), bullets(lines), width)
    return out


def files_section(data, width):
    rows = [[said(f.get("file")), str(f.get("what") or KINDS.get(os.path.splitext(str(f.get("file")))[1].lower(), "Exported file"))]
            for f in items(data, "files")]
    if not rows:
        return [P("No exported files were recorded.")]
    return [table(width, [("File", 80, False), ("What it is", 90, False)], rows)]


def plan_share(data, width):
    plan = data.get("plan") or {}
    name, windows = plan.get("name"), items(plan, "windows")
    if not windows:
        return [P("The share of the plan was not measured.")]
    # Multiples of Pro as Anthropic published them on 2026-12-31. Ultra has no five-hour limit once verified.
    times = {"five_hour": {"pro": 1, "max": 5}, "seven_day": {"pro": 1, "max": 5, "ultra": 10}}
    label = {"five_hour": "Five-hour window", "seven_day": "Seven-day window"}
    rows = []
    for w in windows:
        kind, used = w.get("kind"), w.get("used")
        of = times.get(kind, {})
        row = [label.get(kind, said(kind)), unit(used, "point" if used == 1 else "points")]
        for other in ("pro", "max", "ultra"):
            if name == other:
                row.append(unit(used, "%"))
            elif name in of and other in of and known(used):
                row.append(unit(used * of[name] / of[other], "%"))
            elif kind == "five_hour" and other == "ultra" and name in of:
                row.append("No five-hour limit once verified")
            else:
                row.append("Not known")
        rows.append(row)
    return [*([P("Other work ran in the same conversation, and it counts in these points too.")]
              if data.get("tokens_mixed") is True else []),
            P(f"Plan: {name.capitalize() if isinstance(name, str) else NONE}. The points used are measured in the "
              "person's own window, from the first to the last turn of the project, waiting time between turns "
              "included. Other sessions of the same account count in them."),
            table(width, [("Window", 38, False), ("Measured", 30, True), ("On Pro", 32, True), ("On Max", 32, True),
                          ("On Ultra", 38, True)], rows),
            P("The other plans are figured from Anthropic's published multiples of Pro, read on 2026-12-31: Max is "
              "5 times Pro in each five-hour window and each week; Ultra is 10 times Pro each week and has no "
              "five-hour limit once verified. Anthropic publishes no number of tokens for a window.", SMALL)]


def tokens_section(data, width):
    tokens = items(data, "tokens")
    keys = ("input", "output", "cache_write", None, "cache_read")  # None: the new ones, summed

    def of(rows, key):
        return new_tokens(rows) if key is None else total(m.get(key) for m in rows)

    rows = [[said(m.get("model")), *(num(of([m], k)) for k in keys), num(total(m.get(k) for k in keys if k))] for m in tokens]
    if rows:
        rows.append([P("Total", TH), *(P(num(of(tokens, k)), TH_R) for k in keys), P(num(token_total(data)), TH_R)])
    said_of_them = []
    if tokens:
        new, read, whole = new_tokens(tokens), total(m.get("cache_read") for m in tokens), token_total(data)
        if known(new) and known(read) and whole:
            said_of_them = [P(f"New tokens (fresh input, output, cache write): {num(new)}. Cache reads: {num(read)}, "
                              f"{num(100 * read / whole, 0)}% of all. {CACHE_READ}")]
    used = [*said_of_them,
            table(width, [("Model", 40, False), ("Fresh input", 20, True), ("Output", 21, True), ("Cache write", 22, True),
                          ("New tokens", 23, True), ("Cache read", 24, True), ("Total", 25, True)], rows)
            if rows else P("No token counts were recorded.")]
    out = block(heading("Tokens by model", SUB), used, width)
    rows = [[said(t.get("category")), num(t.get("tokens"))] for t in items(data, "time") if t.get("tokens") != 0]
    return out + block(heading("Tokens by category", SUB), [
        table(width, [("Category", 120, False), ("Tokens, cache reads included", 50, True)], rows)
        if rows else P("No categories were recorded.")], width)


def record_section(data, width):
    times = items(data, "time")
    worked = total(t.get("seconds") for t in times)
    longest = max([t["seconds"] for t in times if known(t.get("seconds"))], default=0)
    rows = []
    for t in times:
        seconds = t.get("seconds")
        bar = Drawing(width * 70 / 170, 11)
        bar.add(Line(0, 5.5, bar.width, 5.5, strokeColor=HAIRLINE, strokeWidth=0.75))
        if longest and known(seconds) and seconds > 0:
            bar.add(Rect(0, 3, bar.width * seconds / longest, 5, fillColor=IRIS, strokeColor=None))
        # tokens without time are those of agents, whose time is counted as work in the background
        rows.append([said(t.get("category")), "In the background" if seconds == 0 and t.get("tokens") else duration(seconds), bar])
    if rows:
        rows.append([P("Working time", TH), P(duration(worked), TH_R), ""])
    rows.append(["Waiting for the person", duration(data.get("waiting")), ""])
    out = block(heading("Time by category", SUB), [
        table(width, [("Category", 68, False), ("Time", 32, True), ("", 70, False)], rows)], width)

    if data.get("tokens_mixed") is True:
        out += block(heading("Tokens", SUB), [P(MIXED)], width)
    else:
        out += tokens_section(data, width)
    out += block(heading("Share of the plan", SUB), plan_share(data, width), width)
    where, label = zone(data)
    rows = [[said(b.get("id")), when(b.get("time"), where), duration(b.get("seconds")), num(b.get("parts")),
             num(b.get("mass"), 1), said(b.get("change"))] for b in items(data, "builds")]
    out += block(heading("Builds", SUB), [
        table(width, [("Build", 14, True), (f"Time ({label})", 31, "mono"), ("Took", 18, True), ("Parts", 15, True),
                      ("Mass (g)", 22, True), ("What changed", 70, False)], rows)
        if rows else P("No builds were recorded.")], width)
    return out


class Total(IndexingFlowable):
    """Asks for passes until the page count that the footer prints is the real one, then for the last one."""
    pages = shown = 0
    last = False  # only this pass draws the engineering drawings, they take the most time

    def wrap(self, width, available):
        return 0, 0

    def draw(self):
        pass

    def isSatisfied(self):
        done, self.last = self.last, self.last or self.shown == self.pages
        return done and self.shown == self.pages


def drawings_section(data, doc, count):
    """The engineering drawings, each on a page of its own size. The answer is what goes into the story."""
    from drawing import check, draw_sheet  # it takes its fonts from here

    sheets = json.loads(Path(data["drawings"]).read_bytes()) if data.get("drawings") else []
    if not sheets:
        return []
    story = [heading("Engineering drawings", HEADLINE, 0),
             P(f"{len(sheets)} {'sheet follows, at its' if len(sheets) == 1 else 'sheets follow, each at its'} own paper size. "
               "Where a sheet says that something is not stated, nobody has decided it yet.")]
    if data.get("gaps"):
        story += [heading("Open on these drawings:", TH), *bullets(
            markup(f"{', '.join(one['parts'])}: {one['text']}" if one["parts"] else one["text"]) for one in data["gaps"])]
    for n, sheet in enumerate(sheets):
        check(sheet)
        size = sheet["width"] * mm, sheet["height"] * mm

        def put(canvas, doc, sheet=sheet):
            if count.last:
                draw_sheet(canvas, sheet)

        doc.addPageTemplates(PageTemplate(f"sheet {n}", [Frame(0, 0, *size, 0, 0, 0, 0)], onPage=put, pagesize=size))
        title = Spacer(1, 1)
        title.sheet = f"{sheet.get('title') or 'Drawing'}, sheet {n + 1}"
        story += [NextPageTemplate(f"sheet {n}"), PageBreak(), title]
    return story


def band(data, width, name):
    """The top of a single document: whose it is, its name, and one line of facts."""
    release = data.get("release") or {}
    facts = [*([f"Release {release['letter']}"] if release.get("letter") else []),
             f"Build {said(data.get('build'))}", said(data.get("date"))]
    title = " ".join(said(data.get("title")).split())[:90]
    return [Opening(title, name, TITLE, right=said(data.get("number"))[:40], before=0),
            Tracked(" · ".join(facts), FACTS, most=2), Spacer(0, 20)]


def start_here(data, width, tall):
    """One page: what this is, whether it can be made, what is where, and what is open."""
    release = data.get("release") or {}
    open_points, ready = items(release, "open"), release.get("ready")
    word, ink, fill = "Whether it is ready to make was not recorded", GRAPHITE, GOLD
    if ready is True and not open_points:
        word, ink, fill = "Ready to make", PAPER, MOSS
    elif ready is not None:
        count = f": {len(open_points)} open point{'' if len(open_points) == 1 else 's'}" if open_points else ""
        word, ink, fill = f"Not ready to make{count}", PAPER, EMBER
    banner = Table([[P(word, style("ready", 14, 18, font=HEAD_FONT, textColor=ink))]], colWidths=[width], spaceAfter=12)
    banner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), fill), ("LEFTPADDING", (0, 0), (-1, -1), 12),
                                ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 12)]))
    top = [*band(data, width, DOCUMENTS["start"]), banner]

    def short(value, most=160):
        text = " ".join(said(value).split())
        return text if len(text) <= most else text[:most].rstrip() + "…"

    model, requirements = data.get("summary_of_model") or {}, items(data, "requirements")
    met = f"{sum(r.get('result') == 'met' for r in requirements)} of {len(requirements)}" if requirements else NONE
    numbers = Facts([("Parts", num(model.get("parts"))), ("Mass", mass(model.get("mass"))),
                     ("Check findings", findings(data.get("checks"))), ("Requirements met", met),
                     ("Size", size(model.get("size"), data.get("units")))], 2, after=0)
    aside = width * 0.44
    facts_tall = height([numbers], aside)
    # it stays one page: fewer open points, and when that is not enough, folders cut to one line
    for most, name, what in [*((n, 45, 70) for n in (len(open_points), 14, 10, 7, 5, 3, 1, 0)), (0, 12, 28)]:
        folders = [[short(f.get("name"), name), short(f.get("what"), what)] for f in items(release, "folders")][:10]
        middle = [heading("What is in each folder", SUB),
                  table(width, [("Folder", 55, False), ("What is in it", 115, False)], folders) if folders
                  else P("No folders were recorded.")]
        rows = [[short(str(o.get("name") or "")[:1].upper() + str(o.get("name") or "")[1:], 60), short(o.get("detail"))] for o in open_points[:most]]
        if len(open_points) > len(rows):
            rows.append([f"{len(open_points) - len(rows):,} more", "All of them are in the project report."])
        rest = [*middle, heading("Open points", SUB),
                table(width, [("Open point", 55, False), ("Detail", 115, False)], rows) if rows
                else P("No open points were recorded.")]
        used = height([*top, *rest], width) + facts_tall
        if used < tall - 16:
            break
    path = data.get("cover")
    room = min(tall - used + facts_tall - 16, 220)
    left = width - aside - 20
    image = picture(path, left, room) if path and room > 72 else None
    if not image:
        image = P(missing(path) if path and room > 72 else "No picture was recorded.", SMALL)
    both = Table([[image, numbers]], colWidths=[left + 20, aside])
    both.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (0, 0), "CENTER"),
                              ("VALIGN", (0, 0), (0, 0), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return [*top, both, *rest]


def single(data, width, tall):
    """One of the single documents, without a cover or contents."""
    kind = data["document"]
    if kind == "start":
        return start_here(data, width, tall)
    sections = {"requirements": lambda: requirements_section(data, width),
                "research": lambda: research_section(data, width) + decisions_in_full(data, width),
                "parts": lambda: parts_section(data, width),
                "record": lambda: record_section(data, width)}
    return [*band(data, width, DOCUMENTS[kind]), *sections[kind]()]


class Contents(TableOfContents):
    """The contents: a number or a label, the name, and the page, between hairlines."""

    def wrap(self, width, available):
        rows, parts = [], []
        for n, (level, text, page, key) in enumerate(self._lastEntries or [(1, " ", 0, None)]):
            found = re.match(r"(\d+) (.*)|(Part \w|Appendix): (.*)", text, re.S)
            number, name = (found[1] or found[3], found[2] or found[4]) if found else ("", text)
            name = name[:1].upper() + name[1:]
            link = f'<a href="#{key}">{markup(name, STRONG)}</a>' if key else markup(name, STRONG)
            mark = (Tracked(number, TAG, color=IRIS) if level == 0 else
                    Paragraph(markup(number, LABEL), style("toc-number", 9.5, 16, font=LABEL, textColor=IRIS)))
            rows.append([mark, Paragraph(link, style("toc", 9.5, 16, font=STRONG)),
                         Paragraph(str(page), style("toc-page", 9, 16, font=MONO, alignment=2))])
            if level == 0:
                parts.append(n)
        self._table = Table(rows, colWidths=[56, width - 96, 40])
        self._table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, HAIRLINE),
            *(("TOPPADDING", (0, n), (-1, n), 20) for n in parts if n),
            *(("TOPPADDING", (0, n), (0, n), 23 if n else 11) for n in parts),
        ]))
        self.width, self.height = self._table.wrapOn(self.canv, width, available)
        return self.width, self.height


def whole(data, doc, count, width, tall):
    summary, limit = fitted_business(data, width, tall)
    story = [*cover(data, width, tall), count, NextPageTemplate("body"), PageBreak(),
             Opening("", "Contents", TITLE, before=0), Contents(), PageBreak(),
             heading("Part A: Business summary", HEADLINE, 0, "Part A"), *summary, PageBreak(),
             heading("Part B: Technical binder", HEADLINE, 0, "Part B")]
    sections = [("Request", requests_section(data, width)),
                ("Requirements", requirements_section(data, width)),
                ("Research and sources", research_section(data, width)),
                ("Design", design_section(data, width, tall)),
                ("Parts and materials", parts_section(data, width)),
                ("Checks", checks_section(data, width)),
                ("Files", files_section(data, width)),
                ("Project record", record_section(data, width))]
    for n, (name, body) in enumerate(sections, 1):
        story += [heading(f"{n} {name}", HEADLINE, 1, f"Section {n}"), *body]
    story += [heading("Appendix: how the numbers were made", HEADLINE, 0, "Appendix")]
    story += [P(x) for x in items(data, "method")] or [P("No method was recorded.")]
    for name, lines, place in summary_lists(data):
        if place == "the appendix" and limit and len(lines) > limit:
            story += block(heading(f"{name} in full", SUB), bullets(lines), width)
    return story + drawings_section(data, doc, count)


def report(data, path):
    brand_fonts()
    paper = str(data.get("paper") or ("letter" if data.get("units") == "inch" else "a4")).lower()
    page = letter if paper == "letter" else A4
    width, tall = page[0] - 2 * MARGIN, page[1] - TOP - BOTTOM
    title = said(data.get("title"))
    count = Total()

    kind = data.get("document")

    def line(canvas, text, x, y, room, look=TAG, align=0):
        text = Tracked(text, look, align=align, most=1)
        text.wrap(room, 0)
        text.drawOn(canvas, x, y - text.height + look.fontSize)

    def ground(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(PAPER)
        canvas.rect(0, 0, *page, stroke=0, fill=1)
        canvas.restoreState()

    def furniture(canvas, doc):
        ground(canvas, doc)
        if not (kind and doc.page == 1):  # the top of a single document says it already
            line(canvas, title, MARGIN, page[1] - 13 * mm, width * 0.7)
            line(canvas, said(data.get("number")), MARGIN + width * 0.72, page[1] - 13 * mm, width * 0.28, align=2)
        line(canvas, f"Build {said(data.get('build'))} · {said(data.get('date'))}", MARGIN, 11 * mm, width * 0.7)
        line(canvas, f"{doc.page} / {count.pages}", MARGIN + width * 0.72, 11 * mm, width * 0.28, FACTS, 2)

    temporary = Path(path).with_name(f".{secrets.token_hex(8)}.part")
    doc = BaseDocTemplate(str(temporary), pagesize=page, title=clean(title),
                          subject=DOCUMENTS[kind] if kind else "Business summary and technical binder",
                          author=clean(data.get("prepared_by") or ""), creator="LiveCAD", lang="en-US", invariant=1,
                          initialFontName=TEXT)
    frame = Frame(MARGIN, BOTTOM, width, tall, 0, 0, 0, 0)
    doc.addPageTemplates([*([] if kind else [PageTemplate("cover", [frame], onPage=ground)]),
                          PageTemplate("body", [frame], onPage=furniture)])

    def mark(flowable):
        if name := getattr(flowable, "sheet", None):
            key = f"sheet-{doc.page}"
            doc.canv.bookmarkPage(key)
            doc.canv.addOutlineEntry(clean(name), key, 1)
        entry = getattr(flowable, "entry", None)
        if entry:
            level, text = entry
            key = re.sub(r"\W", "-", text)
            doc.canv.bookmarkPage(key, fit="XYZ", left=0, top=doc.frame._y + flowable.height + 20)
            doc.canv.addOutlineEntry(text, key, level)
            doc.notify("TOCEntry", (level, text, doc.page, key))

    doc.afterFlowable = mark
    count.afterBuild = lambda: (setattr(count, "shown", count.pages), setattr(count, "pages", doc.page))

    story = [count, *single(data, width, tall)] if kind else whole(data, doc, count, width, tall)
    try:
        doc.multiBuild(keep_headings(story, width, tall))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return doc.page


def main(argv):
    try:
        source, target = argv
        data = json.loads(Path(source).read_text(encoding="utf-8-sig"))
        rl_config.invariant = 1
        print(json.dumps({"pages": report(data, target)}))
    except Exception as e:
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:500]}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
