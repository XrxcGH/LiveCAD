# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["reportlab==5.2.*"]
# ///
"""Drawing sheets as one vector PDF, a page each: uv run --frozen --script drawing.py IN.json OUT.pdf.

IN.json is a list of sheets from cad_drawing.py, or {"title": ..., "sheets": [...]}. It knows nothing of CAD.
"""
import json
import math
import os
import secrets
import sys
from pathlib import Path

from reportlab import rl_config
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from report import clean, font_for, text_fonts

WIDTHS = {"visible": 0.5, "frame": 0.5}  # ISO 128: thick 0.5, every other line thin
DASHES = {"hidden": (3, 1.5), "center": (8, 1.5, 1, 1.5)}


def draw_text(pdf, item):
    """Text of a cap height, squeezed when the font would set it wider than the room it was given."""
    text = clean(item["text"]).replace("\n", " ")
    cap = getattr(pdfmetrics.getFont("R").face, "capHeight", 0) or 718
    size = item["height"] * mm * 1000 / cap
    runs = []  # (font, characters)
    for char in text:
        font = font_for(char) or "R"
        if runs and runs[-1][0] == font:
            runs[-1][1] += char
        else:
            runs.append([font, char])
    wide = sum(pdfmetrics.stringWidth(run, font, size) for font, run in runs)
    room = item.get("width_mm", 0) * mm
    squeeze = min(1.0, room / wide) if room and wide else 1.0
    # before a drawn symbol the text fills its room, or the font's shortfall would stand there as a gap
    spare = max(0.0, room - wide) / len(text) if item.get("fill") and text else 0.0
    pdf.saveState()
    pdf.translate(item["at"][0] * mm, item["at"][1] * mm)
    pdf.rotate(item.get("angle", 0))
    x = -(wide * squeeze + spare * len(text)) * {"left": 0, "center": 0.5, "right": 1}[item["align"]]
    for font, run in runs:
        words = pdf.beginText(x, 0)
        words.setFont(font, size)
        words.setHorizScale(100 * squeeze)
        words.setCharSpace(spare)
        words.textOut(run)
        pdf.drawText(words)
        x += pdfmetrics.stringWidth(run, font, size) * squeeze + spare * len(run)
    pdf.restoreState()


def draw(pdf, item):
    kind, layer = item["type"], item["layer"]
    if kind == "text":
        draw_text(pdf, item)
        return
    pdf.setLineWidth(item.get("width", WIDTHS.get(layer, 0.25)) * mm)
    pdf.setDash([v * mm for v in DASHES.get(layer, ())])
    if kind == "line":
        pdf.line(*(v * mm for v in (*item["a"], *item["b"])))
    elif kind == "circle":
        pdf.circle(item["center"][0] * mm, item["center"][1] * mm, item["radius"] * mm)
    elif kind == "arc":
        (x, y), r = item["center"], item["radius"]
        sweep = (item["end"] - item["start"]) % 360 or 360
        path = pdf.beginPath()
        path.arc((x - r) * mm, (y - r) * mm, (x + r) * mm, (y + r) * mm, item["start"], sweep)
        pdf.drawPath(path)
    else:
        path = pdf.beginPath()
        points = [(x * mm, y * mm) for x, y in item["points"]]
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if kind == "polygon" or item.get("closed"):
            path.close()
        pdf.drawPath(path, stroke=int(kind != "polygon"), fill=int(kind == "polygon"))


def check(sheet):
    """A number that is not one would be written into the PDF and break it."""
    values = [sheet["width"], sheet["height"]]
    for item in sheet["items"]:
        values += [v for key in ("a", "b", "at", "center") for v in item.get(key, ())]
        values += [v for point in item.get("points", ()) for v in point]
        values += [item[key] for key in ("radius", "height", "width", "start", "end", "angle") if key in item]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError("a sheet holds something that is not a number")


def draw_sheet(pdf, sheet):
    pdf.setStrokeGray(0)
    pdf.setFillGray(0)
    pdf.setLineCap(0)
    pdf.setLineJoin(1)
    for item in sheet["items"]:
        draw(pdf, item)


def write(data, path):
    sheets, title = (data, "") if isinstance(data, list) else (data["sheets"], data.get("title") or "")
    if not sheets:
        raise ValueError("there is no sheet to print")
    text_fonts()
    temporary = Path(path).with_name(f".{secrets.token_hex(8)}.part")
    pdf = Canvas(str(temporary), invariant=1, pageCompression=1)
    pdf.setTitle(clean(title or sheets[0].get("title") or "Drawing").replace("\n", " ")[:200])
    for empty in (pdf.setAuthor, pdf.setSubject, pdf.setCreator, pdf.setKeywords, pdf.setProducer):
        empty("")
    try:
        for sheet in sheets:
            check(sheet)
            pdf.setPageSize((sheet["width"] * mm, sheet["height"] * mm))
            draw_sheet(pdf, sheet)
            pdf.showPage()
        pdf.save()
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return len(sheets)


def main(argv):
    try:
        source, target = argv
        rl_config.invariant = 1
        print(json.dumps({"pages": write(json.loads(Path(source).read_text(encoding="utf-8-sig")), target)}))
    except Exception as e:
        print(json.dumps({"error": f"{type(e).__name__}: {e}"[:500]}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
