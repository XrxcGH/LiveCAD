"""The report: uv run --no-project --with "reportlab==5.2.*" --with "pypdf>=7.2" python server/test_report.py"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

from pypdf import PdfReader
from pypdf.generic import ContentStream

SCRIPT = Path(__file__).with_name("report.py")
MARGIN = 20 / 25.4 * 72
HOSTILE = ["<b>bold</b> & <i>", '<a href="javascript:alert(1)">x</a>', "nul\x00byte\x01", "W" * 900,
           "C:/" + "very_long_folder_name/" * 20, "</para><img src='c:/x.png'/>", "&amp; &nbsp; <br/>"]


HEADINGS = ["Purpose", "Result", "Requirements at a glance", "Decisions", "Open questions and risks", "Next steps",
            "Questions and answers", "Documents used", "What was opened and searched", "Assembly tree", "Pictures",
            "Decisions in full", "To make", "To buy", "Wires", "Fit", "Screwed joints", "Making", "Strength", "What is not covered",
            "Time by category", "Tokens by model", "Tokens by category", "Share of the plan", "Builds"]


def png(path, w=640, h=420):
    """A gray box with a blue one inside."""
    def chunk(kind, body):
        return len(body).to_bytes(4) + kind + body + zlib.crc32(kind + body).to_bytes(4)

    rows = b""
    for y in range(h):
        inner = h // 4 < y < 3 * h // 4
        rows += b"\0" + b"".join(b"\x1f\x4e\x79" if inner and w // 4 < x < 3 * w // 4 else b"\xdd\xe1\xe6"
                                 for x in range(w))
    head = w.to_bytes(4) + h.to_bytes(4) + bytes([8, 2, 0, 0, 0])
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows))
                     + chunk(b"IEND", b""))
    return str(path)


def example(folder):
    picture = png(folder / "iso.png")
    broken = folder / "broken.png"
    broken.write_bytes(Path(picture).read_bytes()[:100])
    return {
        "title": "Gearbox", "number": "GBX-000", "file": "gearbox.py", "date": "2026-12-31", "build": 12,
        "units": "mm", "paper": "a4", "utc_offset": -480, "prepared_for": "Drive team", "prepared_by": "LiveCAD", "cover": picture,
        "summary": {"purpose": "A two stage reduction for a drivetrain motor.",
                    "result": "A 9.5:1 gearbox of two stages in two plates. All fits pass; one deflection limit is not checked.",
                    "decisions": [{"what": "6061-T6 plates, 6 mm", "why": "Stiff enough at a low mass, and the shop can cut it"},
                                  {"what": "Two stages", "why": "One stage would need a 190 mm gear"}],
                    "open": ["Which side does the motor mount on?"], "risks": ["The first pinion has few teeth."],
                    "next": ["Cut the plates.", "Order the bearings."]},
        "requests": [{"time": 1798722000.0, "text": "Design me a gearbox for our drivetrain.\nAbout 9.5:1, one motor, "
                      "and it has to fit between two 2x1 tubes that are 120 mm apart. " * 3}],
        "questions": [{"time": 1798722060.0, "question": "Which motor?", "answer": "BL57-40"},
                      {"time": 1798722090.0, "question": "Which side does the motor mount on?", "answer": None}],
        "requirements": [
            {"requirement": "Reduction", "value": "9.5:1", "source": "Request 1", "check": "Tooth counts", "result": "met"},
            {"requirement": "Width", "value": "at most 120 mm", "source": "Request 1", "check": "Bounding box", "result": "met"},
            {"requirement": "Mass", "value": "≤ 4.5 kg", "source": "Answer 1", "check": "Model mass", "result": "not met"},
            {"requirement": "Center deflection", "value": "< 0.05 mm", "source": "Design rule", "check": "None yet",
             "result": "not checked"}],
        "documents": [{"title": "Motor drawing", "version": "rev B", "place": "page 12",
                       "address": "https://docs.example.com/motors/bl57-40?a=1&b=2", "used_for": "Bolt circle and shaft"},
                      {"title": "Shop notes", "version": None, "place": "section 3",
                       "address": "javascript:alert(1)", "used_for": "Smallest inside corner radius"}],
        "opened": [{"time": 1798722100.0, "how": "search", "what": "bl57-40 bolt circle", "by": "main"},
                   {"time": 1798722130.0, "how": "page", "what": "https://docs.example.com/motors/bl57-40", "by": "research task"}],
        "pictures": [{"file": picture, "caption": "Isometric view"}, {"file": str(broken), "caption": "Section view"},
                     {"file": str(folder / "none.png"), "caption": "Front view"}],
        "assemblies": [{"name": "GBX-000 Gearbox", "level": 0, "parts": 95, "mass": 5120.2},
                       {"name": "GBX-100 Frame", "level": 1, "parts": 12, "mass": 812.5},
                       {"name": "GBX-200 Geartrain", "level": 1, "parts": 37, "mass": 2210.4},
                       *({"name": "6000 Ball Bearing" + end, "level": 2, "parts": 14, "mass": 20.1}
                         for end in ("", "~2", "~3", "~4"))],
        "make": [{"name": "GBX-101 Front Plate", "quantity": 2, "process": "Laser cut", "material": "6061-T6",
                  "mass": 120.4, "size": [100, 60, 6]},
                 {"name": "GBX-102 Spacer", "quantity": 4, "process": "Lathe", "material": "6061-T6", "mass": 8.25,
                  "size": [12, 12, 45]}],
        "buy": [{"name": "Bearing 6902 2RS", "quantity": 8, "mass": None},
                {"name": "WCP-0783 Socket head screw 10-32 x 0.5", "quantity": 24, "mass": 3.1}],
        "wires": [{"name": "Motor power", "gauge": "18 AWG", "color": "red", "length": 420, "from": "PDH 4", "to": "Motor +"}],
        "summary_of_model": {"parts": 95, "different": 31, "mass": 5120.2, "size": [200, 120, 90], "missing_mass": 1},
        "checks": {"build": 12, "seconds": 8.1, "error": None,
                   "overlaps": [{"a": "GBX-101", "b": "GBX-102", "count": 1, "volume": 4.2, "depth": 0.3}],
                   "loose": [["GBX-103 Washer"]], "unclosed": ["GBX-104 Skin"],
                   "screws": {"checked": 4, "skipped": [{"why": "a shoulder screw", "count": 1}],
                              "findings": [{"name": "GBX-301 Screw", "in": "GBX-101", "count": 4,
                                            "text": "Too little thread."}]},
                   "making": [{"name": "GBX-101 Front Plate", "quantity": 2, "process": "Laser cut",
                               "findings": ["A hole is 2.5 mm from the edge."]}], "fits": 14,
                   "strength": [{"name": "GBX-101, motor torque", "ok": True, "safety": 2.4, "needs": 2, "stress": 61.0,
                                 "yield": 276, "deflection": 0.58, "limit": None, "buckling": 5.2, "frequency": 210.0, "above": 120,
                                 "notes": ["Fixed at the four corner holes."]},
                                {"name": "GBX-210 Shaft, stall", "ok": False, "safety": 1.96, "needs": 2.5, "stress": 141.3,
                                 "yield": 276, "deflection": 0.004, "limit": 0.05, "notes": []}]},
        "files": [{"file": "gearbox.step", "what": "Whole model"}, {"file": "drawings/GBX-101.pdf", "what": "Drawing"}],
        "time": [{"category": "Research", "seconds": 240, "tokens": 81000}, {"category": "Design", "seconds": 4380, "tokens": 412000},
                 {"category": "Checks", "seconds": 95, "tokens": 23000}], "waiting": 600,
        "tokens": [{"model": "claude-opus-5", "input": 12040, "output": 45120, "cache_read": 1203400, "cache_write": 88000},
                   {"model": "claude-haiku-5", "input": 3000, "output": 900, "cache_read": 0, "cache_write": 0}],
        "plan": {"name": "max", "windows": [{"kind": "five_hour", "used": 7.5}, {"kind": "seven_day", "used": 1.2}]},
        "builds": [{"id": 1, "time": 1798722200.0, "seconds": 3.2, "parts": 1, "mass": 120.0, "change": "Added GBX-101"},
                   {"id": 12, "time": 1798726000.0, "seconds": 8.4, "parts": 95, "mass": 5120.2, "change": "Moved the idler"}],
        "method": ["Masses are volume times the material's density.", "Tokens are read from the session's own records."],
    }


def large():
    name = ("GBX-%04d A part with a very long name " + "and more words " * 20)[:300]
    many = range(2000)
    return {"title": "Large " * 60, "number": "BIG-000", "build": 3,
            "make": [{"name": name % n, "quantity": 1, "process": "Mill", "material": "6061-T6", "mass": 1.5} for n in many],
            "documents": [{"title": "Sheet %d" % n, "address": "https://example.com/" + "p" * 200} for n in range(200)],
            "requirements": [{"requirement": "Requirement %d " % n * 4, "result": "not met"} for n in range(80)],
            "summary": {"decisions": [{"what": "Decision %d" % n, "why": "because " * 20} for n in range(60)],
                        "open": ["Open item %d" % n for n in range(90)], "next": ["Step %d" % n for n in range(90)]}}


def hostile():
    every = lambda *keys: [{k: h for k in keys} for h in HOSTILE]
    huge = "word " * 3000  # one cell taller than a page
    return {"title": HOSTILE[0], "number": HOSTILE[3], "build": HOSTILE[1], "prepared_by": HOSTILE[2], "cover": 7,
            "summary": {"purpose": HOSTILE[1], "open": HOSTILE, "decisions": every("what", "why")},
            "requests": every("text"), "questions": every("question", "answer"),
            "requirements": every("requirement", "value", "result") + [{"requirement": huge}],
            "documents": every("title", "address", "used_for"), "opened": every("how", "what"),
            "assemblies": every("name", "parts", "level"), "make": every("name", "process", "mass"),
            "wires": every("name", "from", "length"), "checks": {"error": HOSTILE[0], "loose": [HOSTILE]},
            "files": every("file"), "plan": {"name": HOSTILE[0], "windows": [{"kind": HOSTILE[0]}, None]},
            "tokens": [None, {}], "method": HOSTILE}


def lines(reader):
    """(page, x, end x, y) of every piece of text drawn, from the fonts' own widths."""
    def times(m, n):
        return [m[0] * n[0] + m[1] * n[2], m[0] * n[1] + m[1] * n[3], m[2] * n[0] + m[3] * n[2],
                m[2] * n[1] + m[3] * n[3], m[4] * n[0] + m[5] * n[2] + n[4], m[4] * n[1] + m[5] * n[3] + n[5]]

    for number, page in enumerate(reader.pages, 1):
        fonts = page["/Resources"]["/Font"]
        cm, stack, text, start, font, size, spacing = [1, 0, 0, 1, 0, 0], [], None, None, None, 0, 0
        leading = 0
        for operands, operator in ContentStream(page.get_contents(), reader).operations:
            if operator == b"q":
                stack.append(cm)
            elif operator == b"Q":
                cm = stack.pop()
            elif operator == b"cm":
                cm = times([float(x) for x in operands], cm)
            elif operator == b"BT":
                text = start = [1, 0, 0, 1, 0, 0]
            elif operator == b"Tm":
                text = start = [float(x) for x in operands]
            elif operator == b"Td":
                start = text = times([1, 0, 0, 1, float(operands[0]), float(operands[1])], start)
            elif operator == b"TL":
                leading = float(operands[0])
            elif operator == b"T*":
                start = text = times([1, 0, 0, 1, 0, -leading], start)
            elif operator == b"Tf":
                font, size = fonts[operands[0]].get_object(), float(operands[1])
            elif operator == b"Tw":
                spacing = float(operands[0])
            elif operator == b"Tj":
                raw = operands[0].original_bytes if hasattr(operands[0], "original_bytes") else bytes(operands[0])
                if "/Widths" in font:
                    first = font["/FirstChar"]
                    wide = sum(font["/Widths"][b - first] for b in raw) * size / 1000 + spacing * raw.count(32)
                else:
                    wide = len(raw) / 2 * size
                at = times(text, cm)
                if raw.strip():
                    yield number, at[4], at[4] + wide, at[5]
                text = times([1, 0, 0, 1, wide, 0], text)


class Report(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def make(self, data, name="out"):
        source, target = self.folder / f"{name}.json", self.folder / f"{name}.pdf"
        source.write_text(json.dumps(data), encoding="utf-8")
        done = subprocess.run([sys.executable, str(SCRIPT), str(source), str(target)], capture_output=True, text=True)
        answer = json.loads(done.stdout)
        self.assertEqual(done.returncode, 0, answer)
        reader = PdfReader(target)
        self.assertEqual(answer, {"pages": len(reader.pages)})
        self.check_margins(reader)
        self.check_contents(reader)
        return reader, "\n".join(p.extract_text() for p in reader.pages)

    def check_margins(self, reader):
        width, tall = (float(x) for x in reader.pages[0].mediabox[2:])
        seen = 0
        for page, x, end, y in lines(reader):
            seen += 1
            self.assertGreaterEqual(x, MARGIN - 0.5, f"page {page}")
            self.assertLessEqual(end, width - MARGIN + 0.5, f"page {page} at y {y}")
            head = tall - 16 * 72 / 25.4 < y < tall - 9 * 72 / 25.4
            foot = 9 * 72 / 25.4 < y < 16 * 72 / 25.4
            self.assertTrue(MARGIN <= y <= tall - MARGIN or head or foot, f"page {page} y {y}")
        self.assertGreater(seen, 20)

    def check_contents(self, reader):
        """Every outline entry is on its page, and the contents print that page's number."""
        def walk(outline):
            for entry in outline:
                yield from walk(entry) if isinstance(entry, list) else [entry]

        entries = list(walk(reader.outline))
        self.assertEqual(len(entries), 11)
        contents = " ".join(reader.pages[1].extract_text().split())
        for entry in entries:
            page = reader.get_destination_page_number(entry) + 1
            self.assertIn(entry.title, reader.pages[page - 1].extract_text())
            # a leader's dots and its page number are drawn, and so extracted, before the title
            self.assertRegex(contents, rf"\. {page}{re.escape(entry.title)}")
        headings = {e.title for e in entries} | set(HEADINGS)
        for n, page in enumerate(reader.pages, 1):
            last = page.extract_text().strip().split("\n")[-1].strip()
            self.assertNotIn(last, headings, f"a heading alone at the foot of page {n}")
        for n, page in enumerate(reader.pages[1:], 2):
            self.assertIn(f"Page {n} of {len(reader.pages)}", page.extract_text())

    def links(self, reader):
        # one that goes over two lines has two links
        return list(dict.fromkeys(a.get_object()["/A"]["/URI"] for p in reader.pages for a in p.get("/Annots", [])
                                  if "/URI" in a.get_object().get("/A", {})))

    def test_example(self):
        data = example(self.folder)
        reader, text = self.make(data)
        flat = " ".join(text.split())
        for number in ["GBX-000", "Build 12", "95", "5.12 kg", "200 × 120 × 90 mm", "1 h 19 min", "1,352,460", "9.5:1",
                       "120 mm", "≤ 4.5 kg", "< 0.05 mm", "page 12", "812.5", "2,210.4", "120.4", "240.8", "8.2", "33.0",
                       "100 × 60 × 6 mm", "12 × 12 × 45 mm", "24", "420", "18 AWG", "8.1 s", "4.2", "0.3",
                       "2.5 mm", "2.40", "1.96", "2.5", "61.0", "141.3", "276", "0.58", "0.004", "limit 0.05", "14",
                       "4 min", "1 h 13 min", "10 min", "12,040", "45,120", "1,203,400", "88,000", "3,900", "1,348,560",
                       "81,000", "412,000", "23,000", "7.5 points", "37.5 %", "7.5 %", "1.2 points", "6 %",
                       "0.6 %", "3.2", "120.0", "5,120.2", "8.4", "2026-12-31", "74.4", "56",
                       "6000 Ball Bearing, 4 of these", "Time (UTC-8)", "2026-12-31 05:00 UTC-8", "5.2", "210.0", "at least 120",
                       "Not closed solids, so overlaps with them can be missed, as built or in motion: GBX-104 Skin."]:
            self.assertIn(number, flat)
        self.assertEqual(flat.count("Picture missing or damaged"), 2)
        for said in ("Screwed joints", "Screws checked: 4. Not checked: 1, a shoulder screw.", "Too little thread."):
            self.assertIn(said, flat)
        for absent in ["~2", "cost", "Cost", "Requirements not checked: 0"]:
            self.assertNotIn(absent, flat)
        self.assertIn("A hyphen means that the model does not say.", flat)
        self.assertEqual(self.links(reader), ["https://docs.example.com/motors/bl57-40?a=1&b=2",
                                              "https://docs.example.com/motors/bl57-40"])
        self.assertEqual(reader.metadata.title, "Gearbox")
        self.assertEqual(reader.metadata.author, "LiveCAD")
        for dash in "–—!":
            self.assertNotIn(dash, text)
        start = next(n for n, p in enumerate(reader.pages) if "Purpose" in p.extract_text())
        binder = next(n for n, p in enumerate(reader.pages) if "Part B: Technical binder\n" in p.extract_text() and n > 1)
        self.assertLessEqual(binder - start, 2)
        if where := os.environ.get("LIVECAD_KEEP"):  # to look at the example
            (Path(where) / "example.pdf").write_bytes((self.folder / "out.pdf").read_bytes())

    def test_empty(self):
        reader, text = self.make({})
        self.assertIn("Not recorded", text)
        self.assertIn("No checks were recorded.", text)
        _, text = self.make({"checking": True}, "checking")
        self.assertIn("The checks were still running when this report was made.", text)
        _, text = self.make({"checks": {"fits": 0}}, "none")
        self.assertIn("No part was studied for strength.", text)

    def test_large(self):
        start = time.perf_counter()
        reader, text = self.make(large())
        took = time.perf_counter() - start
        print(f"\nlarge: {len(reader.pages)} pages in {took:.1f} s with its checks")
        self.assertIn("GBX-1999", text)
        self.assertIn("Open item 89", text)
        self.assertIn("Step 89", text)
        for n, page in enumerate(reader.pages, 1):  # no table head with nothing under it
            self.assertFalse(page.extract_text().strip().endswith("total (g)"), f"page {n}")
        binder = next(n for n, p in enumerate(reader.pages) if "Part B: Technical binder\n" in p.extract_text() and n > 1)
        self.assertLessEqual(binder, 4)  # cover, contents, two pages of summary

    def test_hostile(self):
        reader, text = self.make(hostile())
        for literal in ["<b>bold</b> & <i>", "javascript:alert(1)", "&amp; &nbsp; <br/>", "nulbyte"]:
            self.assertIn(literal, text)
        self.assertEqual(self.links(reader), [])
        self.assertGreaterEqual(text.count("W"), 900)

    def test_languages(self):
        words = "齿轮箱设计 Ελληνικά γρανάζι Ø ± ° × ² ³ µ ≤ ≥ … 0123456789"
        reader, text = self.make({"title": words, "requests": [{"text": words + "\n" + "齿轮" * 200}],
                                  "make": [{"name": words, "material": "齿轮" * 40}]})
        flat = "".join(text.split())
        for word in words.split():
            self.assertIn(word, flat)

    def test_same_bytes(self):
        data = example(self.folder)
        self.make(data, "a")
        time.sleep(1.1)
        self.make(data, "b")
        self.assertEqual((self.folder / "a.pdf").read_bytes(), (self.folder / "b.pdf").read_bytes())

    def test_mass_limits_of_assemblies(self):
        source, target = self.folder / "limits.json", self.folder / "limits.pdf"
        row = {"level": 1, "parts": 2, "mass": 8900.0, "max": 8600.0, "over": True, "unknown": 0}
        source.write_text(json.dumps({"assemblies": [{**row, "name": "Lift"}, {**row, "name": "Lift~2", "over": False, "unknown": 1},
                                                     {**row, "name": "Clip", "mass": 12.34, "max": 12.3}],
                                      "checks": {"build": 1, "seconds": 2, "limits": 3, "over": 2, "open": 1, "loose": [["Pin"]]}}), "utf-8")
        subprocess.run([sys.executable, str(SCRIPT), str(source), str(target)], capture_output=True, check=True)
        flat = " ".join("\n".join(p.extract_text() for p in PdfReader(target).pages).split())
        for said in ("Limit (g)", "8,600.0, over", "8,600.0, not known if kept", "Lift~2", "12.34 12.30, over",
                     "Over the limit: 2 of 3. Not known if kept: 1."):
            self.assertIn(said, flat)
        self.assertRegex(flat, "Check findings Time worked Tokens( Not recorded){3} 3 ")  # one of fit, and two over

    def test_the_count_of_findings_is_the_one_handed_over(self):
        _, text = self.make({"checks": {"findings": 2, "over": 0, "loose": [["A"], ["B"], ["C"]]}})
        self.assertRegex(" ".join(text.split()), "Check findings Time worked Tokens( Not recorded){3} 2 ")

    def test_what_was_measured_and_what_was_written_by_hand(self):
        row = {"value": "5 mm", "source": "Page 4", "check": "Gap"}
        _, text = self.make({"checks": {"fits": 0, "broken": 1}, "requirements": [
            {**row, "requirement": "Clear", "result": "not met", "measured": "4.99 mm between A and B, at least 5"},
            {"requirement": "Width", "result": "not known", "measured": "X 9.9 ± 0.2 mm, at most 10", "source": "None in requirements.md"},
            {**row, "requirement": "Finish", "result": "met", "by_hand": True}]})
        flat = " ".join(text.split())
        for said in ("Met: 1. Not met: 1. Not checked or not known: 1. Results written by hand, not measured: 1.",
                     "Not met: Clear (4.99 mm between A and B, at least 5)", "Measured in this build: 4.99 mm between A and B",
                     "Not known: X 9.9 ± 0.2 mm, at most 10",
                     "None in requirements.md", "Result written by hand, not measured", "Requirements not checked or not known: 1"):
            self.assertIn(said, flat)
        self.assertNotIn("Measured in this build: X", flat)
        self.assertRegex(flat, "Check findings Time worked Tokens( Not recorded){3} 1 ")

    def test_what_the_drawings_leave_open(self):
        gaps = [{"rule": "depth", "text": "The depth is not said.", "parts": ["GBX-102 Front Plate"]}]
        sheets = self.folder / "sheets.json"
        sheets.write_text('[{"width": 420, "height": 297, "title": "Front Plate", "items": [], "dims": []}]', "utf-8")
        source, target = self.folder / "open.json", self.folder / "open.pdf"
        source.write_text(json.dumps({**example(self.folder), "drawings": str(sheets), "gaps": gaps}), "utf-8")
        subprocess.run([sys.executable, str(SCRIPT), str(source), str(target)], check=True, capture_output=True)
        text = "\n".join(page.extract_text() for page in PdfReader(target).pages)
        self.assertIn("Open on these drawings:", text)
        self.assertIn("GBX-102 Front Plate: The depth is not said.", " ".join(text.split()))

    def test_what_to_order(self):
        link = "https://example.com/91290A140"
        line = {"part": "Socket screw", "number": "91290A140", "needed": 120, "pack": 100, "packs": 2, "price": 14.25,
                "total": 28.5, "currency": "USD", "link": link}
        reader, text = self.make({
            "buy": [{"name": "Socket screw", "quantity": 120, "order": {"vendor": "Acme"}}, {"name": "Loose clip", "quantity": 3}],
            "order": {"vendors": [{"vendor": "Acme", "lines": [line, {**line, "part": "=Pin", "price": None, "total": None},
                                                             {**line, "part": "Washer", "price": 0.0825}],
                                   "totals": [["USD", 28.5]], "note": "1 line has no price"}]}})
        flat = " ".join(text.split())
        for said in ("Acme", "91290A140", "14.25 USD", "0.0825 USD", "No price", "Subtotal: 28.50 USD. 1 line has no price.",
                     "No vendor yet", "Loose clip", "=Pin"):
            self.assertIn(said, flat)
        self.assertEqual(flat.count("Socket screw"), 1)  # not again among those with no vendor
        self.assertIn(link, self.links(reader))

    def test_lengths_and_supplies_to_order(self):
        from cad_orders import listed, supplied
        order = {"vendor": "Acme", "name": "Square tube", "stock": 2438.4, "cut": 200.0, "pack": 1, "currency": "USD"}
        _, text = self.make({"order": listed([{"label": "Post", "process": "tube", "order": order}] * 8, supplied(
            [{"name": "Tape roll", "needed": 12.5, "vendor": "Acme", "pack": 100}]))})
        flat = " ".join(text.split())
        for said in ("Square tube", "2438.4", "Tape roll", "12.5"):
            self.assertIn(said, flat)

    def test_no_word_of_a_head_is_broken(self):
        import report
        data, heads = example(self.folder), {}
        data["make"] = [{"name": "A-10 Plate", "quantity": 1}]
        data["buy"].append({"name": "Screw", "quantity": 1, "order": {"vendor": "Acme"}})
        data["order"] = {"vendors": [{"vendor": "Acme", "lines": [{"part": "Screw", "number": "1", "needed": 1}]}]}
        data["checks"]["motion"] = [{"a": "A", "b": "B", "joint": "J", "from": 1, "to": 2}]
        source = self.folder / "heads.json"
        source.write_text(json.dumps(data), "utf-8")

        def table(width, columns, rows, real=report.table):
            made = real(width, columns, rows)
            self.assertAlmostEqual(sum(made._colWidths), width)
            for (head, *_), [cell] in zip(columns, made._cellvalues[0]):
                heads.setdefault(head, []).append([word for _, words in cell.blPara.lines for word in words])
            return made

        # the widest font, which is there on every computer
        with mock.patch.object(report, "TEXT_FONTS", report.TEXT_FONTS[-1:]), mock.patch.object(report, "table", table):
            self.assertEqual(report.main([str(source), str(self.folder / "heads.pdf")]), 0)
        self.assertTrue({"Number", "Frequency (Hz)", "Needed", "Joint", "Cache read"} <= heads.keys())
        self.assertEqual({head: found for head, found in heads.items() if any(words != head.split() for words in found)}, {})

    def test_bad_input(self):
        source = self.folder / "bad.json"
        source.write_text("{", encoding="utf-8")
        done = subprocess.run([sys.executable, str(SCRIPT), str(source), str(self.folder / "no.pdf")],
                              capture_output=True, text=True)
        self.assertIn("error", json.loads(done.stdout))
        self.assertEqual([p.name for p in self.folder.iterdir()], ["bad.json"])


if __name__ == "__main__":
    unittest.main()
