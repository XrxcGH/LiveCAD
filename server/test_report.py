"""The report: uv run --no-project --with "reportlab==5.2.*" --with "pypdf>=7.2" python server/test_report.py"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

from pypdf import PdfReader
from pypdf.generic import ContentStream

SCRIPT = Path(__file__).with_name("report.py")
MM = 72 / 25.4
MARGIN, TOP, BOTTOM = 20 * MM, 24 * MM, 20 * MM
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
        cm, stack, text, start, font, size, spacing, track = [1, 0, 0, 1, 0, 0], [], None, None, None, 0, 0, 0
        leading = 0
        for operands, operator in ContentStream(page.get_contents(), reader).operations:
            if operator == b"q":
                stack.append((cm, track))
            elif operator == b"Q":
                cm, track = stack.pop()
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
            elif operator == b"Tc":
                track = float(operands[0])
            elif operator == b"Tj":
                raw = operands[0].original_bytes if hasattr(operands[0], "original_bytes") else bytes(operands[0])
                if "/Widths" in font:
                    first = font["/FirstChar"]
                    wide = sum(font["/Widths"][b - first] for b in raw) * size / 1000 + spacing * raw.count(32) + track * (len(raw) - 1)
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

    def check_margins(self, reader, least=20):
        width, tall = (float(x) for x in reader.pages[0].mediabox[2:])
        seen = 0
        for page, x, end, y in lines(reader):
            seen += 1
            self.assertGreaterEqual(x, MARGIN - 0.5, f"page {page}")
            self.assertLessEqual(end, width - MARGIN + 0.5, f"page {page} at y {y}")
            head, foot = tall - 16 * MM < y < tall - 9 * MM, 9 * MM < y < 16 * MM
            self.assertTrue(BOTTOM <= y <= tall - TOP or head or foot, f"page {page} y {y}")
        self.assertGreater(seen, least)

    def check_contents(self, reader):
        """Every outline entry is on its page, and the contents print that page's number."""
        def walk(outline):
            for entry in outline:
                yield from walk(entry) if isinstance(entry, list) else [entry]

        entries = list(walk(reader.outline))
        self.assertEqual(len(entries), 11)
        contents = " ".join(reader.pages[1].extract_text().split())
        names = set()
        for entry in entries:
            page = reader.get_destination_page_number(entry) + 1
            name = re.sub(r"^(\d+|Part \w:|Appendix:) ", "", entry.title)
            name = name[:1].upper() + name[1:]  # the headline, whose number or part stands in its label
            names.add(name)
            self.assertIn(name, reader.pages[page - 1].extract_text())
            self.assertIn(f"{name} {page}", contents)
        headings = names | set(HEADINGS)
        for n, page in enumerate(reader.pages, 1):
            last = page.extract_text().strip().split("\n")[-1].strip()
            self.assertNotIn(last, headings, f"a heading alone at the foot of page {n}")
        for n, page in enumerate(reader.pages[1:], 2):
            self.assertIn(f"{n} / {len(reader.pages)}", page.extract_text())

    def links(self, reader):
        # one that goes over two lines has two links
        return list(dict.fromkeys(a.get_object()["/A"]["/URI"] for p in reader.pages for a in p.get("/Annots", [])
                                  if "/URI" in a.get_object().get("/A", {})))

    def test_example(self):
        data = example(self.folder)
        reader, text = self.make(data)
        flat = " ".join(text.split())
        for number in ["GBX-000", "BUILD 12", "95", "5.12 kg", "200 × 120 × 90 mm", "1 h 19 min", "1,352,460", "9.5:1",
                       "120 mm", "≤ 4.5 kg", "< 0.05 mm", "page 12", "812.5", "2,210.4", "120.4", "240.8", "8.2", "33.0",
                       "100 × 60 × 6 mm", "12 × 12 × 45 mm", "24", "420", "18 AWG", "8 s", "4.2", "0.3",
                       "2.5 mm", "2.40", "1.96", "2.5", "61.0", "141.3", "276", "0.58", "0.004", "limit 0.05", "14",
                       "149,060", "1,203,400", "4 min", "1 h 13 min", "10 min", "12,040", "45,120", "1,203,400", "88,000", "3,900", "1,348,560",
                       "81,000", "412,000", "23,000", "7.5 points", "37.5 %", "7.5 %", "1.2 points", "6 %",
                       "0.6 %", "3 s", "120.0", "5,120.2", "2026-12-31", "74.4", "56",
                       "6000 Ball Bearing, 4 of these", "TIME (UTC-8)", "2026-12-31 05:00 UTC-8", "5.2", "210.0", "at least 120",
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
        binder = next(n for n, p in enumerate(reader.pages) if "PART B" in p.extract_text() and n > 1)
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
            self.assertFalse(page.extract_text().strip().endswith("TOTAL (g)"), f"page {n}")
        binder = next(n for n, p in enumerate(reader.pages) if "PART B" in p.extract_text() and n > 1)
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
        for said in ("LIMIT (g)", "8,600.0, over", "8,600.0, not known if kept", "Lift~2", "12.34 12.30, over",
                     "Over the limit: 2 of 3. Not known if kept: 1."):
            self.assertIn(said, flat)
        self.assertIn("CHECK FINDINGS 3 ", flat)  # one of fit, and two over

    def test_the_count_of_findings_is_the_one_handed_over(self):
        _, text = self.make({"checks": {"findings": 2, "over": 0, "loose": [["A"], ["B"], ["C"]]}})
        self.assertIn("CHECK FINDINGS 2 ", " ".join(text.split()))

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
                     "None in requirements.md", "Written by hand, not measured", "Requirements not checked or not known: 1"):
            self.assertIn(said, flat)
        self.assertNotIn("Measured in this build: X", flat)
        self.assertIn("CHECK FINDINGS 1 ", flat)

    def test_what_the_drawings_leave_open(self):
        gaps = [{"rule": "depth", "text": "The depth is not said.", "parts": ["GBX-102 Front Plate"]}]
        sheets = self.folder / "sheets.json"
        sheets.write_text('[{"width": 420, "height": 297, "title": "Front Plate", "items": [], "dims": []}]', "utf-8")
        source, target = self.folder / "open.json", self.folder / "open.pdf"
        source.write_text(json.dumps({**example(self.folder), "drawings": str(sheets), "gaps": gaps}), "utf-8")
        subprocess.run([sys.executable, str(SCRIPT), str(source), str(target)], check=True, capture_output=True)
        text = "\n".join(page.extract_text() for page in PdfReader(target).pages)
        self.assertIn("Open on these drawings", text)
        self.assertIn("GBX-102 Front Plate: The depth is not said.", " ".join(text.split()))

    def test_time_of_agents_is_not_shown_as_none(self):
        data = {"time": [{"category": "Checks", "seconds": 0, "tokens": 500}, {"category": "Idle", "seconds": 0, "tokens": 0}]}
        text = " ".join(self.make(data)[1].split())
        self.assertRegex(text, r"Checks\s+In the background")
        self.assertRegex(text, r"Idle\s+0 s")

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

        def table(width, columns, rows, over=None, real=report.table):
            made = real(width, columns, rows, over)
            self.assertAlmostEqual(sum(made._colWidths), width)
            for (head, *_), cell in zip(columns, made._cellvalues[made.repeatRows - 1]):
                if head:
                    label = cell[0] if isinstance(cell, list) else cell
                    heads.setdefault(head, []).append(" ".join(label.lines).split())
            return made

        with mock.patch.object(report, "table", table):
            self.assertEqual(report.main([str(source), str(self.folder / "heads.pdf")]), 0)
        self.assertTrue({"Number", "Frequency (Hz)", "Needed", "Joint", "Cache read"} <= heads.keys())
        self.assertEqual({head: found for head, found in heads.items()
                          if any(words != report.caps(head).split() for words in found)}, {})

    def flat(self, data, name="out"):
        return " ".join(self.make(data, name)[1].split())

    def test_a_size_never_wraps_and_empty_columns_are_left_out(self):
        part = {"name": "GBX-203 Stage 2 Pinion 20T", "quantity": 1, "process": "Cut gear",
                "material": "Alloy Steel 4140, Quenched and Tempered", "size": [27.5, 27.5, 12], "mass": 33.9}
        _, text = self.make({"make": [part], "buy": [{"name": "Dowel Pin", "quantity": 2, "mass": 1.0}]})
        drawn = []  # each piece of text as it stands on one line
        reader = PdfReader(self.folder / "out.pdf")
        for page in reader.pages:
            page.extract_text(visitor_text=lambda text, *_: drawn.append(text.strip()))
        self.assertIn("27.5 × 27.5 × 12 mm", drawn)
        self.assertIn("Stage 2 Pinion 20T", drawn)
        flat = " ".join(text.split())
        self.assertEqual(flat.count("NUMBER NAME"), 1)  # no bought part has one, so that table has no such column
        self.assertRegex(flat, r"To buy NAME QTY MASS TOTAL \(g\)")  # nor does any say its material
        self.assertNotIn("A hyphen means", flat)

    def test_what_was_opened_says_once_who_and_no_path(self):
        agent = "Design the gearbox live in the window"
        opened = [{"how": "search", "what": "NEMA 23", "by": agent}, {"how": "page", "what": "https://example.com/home/a", "by": agent},
                  {"how": "file", "what": "C:/Users/someone/.claude/tool-results/sheet.pdf", "by": agent},
                  {"how": "file", "what": "notes.md", "by": ""}]
        flat = self.flat({"opened": opened, "requests": [{"text": r"Use C:\Users\Some One\My Files\motor.step and /home/someone/x/a.csv, or C:\Users\someone"}]})
        self.assertEqual(flat.count(agent), 1)
        for said in ("sheet.pdf", "notes.md", "motor.step", "a.csv", "a local folder", "https://example.com/home/a",
                     "In the main conversation"):
            self.assertIn(said, flat)
        for private in ("someone", "Some One", "tool-results", "Users"):
            self.assertNotIn(private, flat)

    def test_files_and_buckling_say_what_they_are(self):
        case = {"name": "Shaft", "ok": True, "frequency": 900.0, "buckling": None}
        flat = self.flat({"files": [{"file": "a.pdf", "what": ""}, {"file": "a.csv"}, {"file": "a.STEP"}, {"file": "a.xyz"}],
                          "checks": {"strength": [case]}})
        for said in ("a.pdf Drawings", "a.csv Parts list", "a.STEP 3D model", "a.xyz Exported file", "Does not buckle"):
            self.assertIn(said, flat)

    def test_numbers(self):
        import report
        self.assertEqual([report.duration(x) for x in (0, 0.2, 0.78, 17.07, 59.7, 800)],
                         ["0 s", "under 1 s", "1 s", "17 s", "1 min", "13 min"])
        self.assertIn("1 point ", self.flat({"plan": {"windows": [{"kind": "seven_day", "used": 1}]}}))

    def test_status_labels_read_in_color_and_in_gray(self):
        import report

        def light(color):
            return sum(w * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
                       for w, c in zip((0.2126, 0.7152, 0.0722), color.rgb()))

        def contrast(a, b):
            low, high = sorted((light(a), light(b)))
            return (high + 0.05) / (low + 0.05)

        for ink, fill, _ in report.STATUS.values():
            self.assertGreaterEqual(contrast(ink, fill), 4.5)
        for ink in (report.GRAPHITE, report.IRIS, report.MOSS):
            self.assertGreaterEqual(contrast(ink, report.PAPER), 4.5)
        self.assertGreaterEqual(contrast(report.PAPER, report.EMBER), 4.5)
        # without color: met and not checked share a ground, and differ in word and edge; the other two in their ground
        grounds = sorted(light(report.STATUS[word][1]) for word in ("met", "not met", "not known"))
        self.assertGreater(min(b - a for a, b in zip(grounds, grounds[1:])), 0.1)
        flat = self.flat({"requirements": [{"requirement": r, "result": r} for r in (*report.STATUS, "partly")]})
        self.assertIn("Met: 1. Not met: 1.", flat)
        for word in ("MET", "NOT MET", "NOT KNOWN", "NOT CHECKED", "partly"):
            self.assertIn(word, flat)

    def test_the_brand_fonts_are_embedded_and_found_from_any_folder(self):
        source, target = self.folder / "a.json", self.folder / "a.pdf"
        source.write_text(json.dumps(example(self.folder)), "utf-8")
        subprocess.run([sys.executable, str(SCRIPT), str(source), str(target)], check=True, capture_output=True, cwd=self.folder)
        used = {}
        for page in PdfReader(target).pages:
            for font in page["/Resources"]["/Font"].values():
                font = font.get_object()
                if "/FontDescriptor" in font:
                    used[font["/BaseFont"].split("+")[-1]] = "/FontFile2" in font["/FontDescriptor"]
        for name in ("Archivo-ExtraBold", "Inter-Regular", "Inter-SemiBold", "SplineSansMono-Regular", "SplineSansMono-Medium"):
            self.assertTrue(used.get(name), (name, used))

    def test_latin_text_needs_no_font_of_the_computer(self):
        import report
        report.brand_fonts()
        latin = [chr(n) for n in (*range(32, 127), *range(161, 173), *range(174, 256))] + list("łŁőŐűŰșȘțȚčČšŠžŽęĘąĄćĆńŃśŚźŹżŻřŘůŮěĚğĞışŞ" +"\u2013\u2018\u2019\u201c\u201d\u2026\u2212\u2022")
        for font in report.BRAND:
            self.assertEqual([c for c in latin if report.font_for(c, font)], [], font)

    def test_every_document_page_lies_on_paper_and_so_do_the_pictures(self):
        import report
        reader, _ = self.make(example(self.folder))
        width, tall = (float(x) for x in reader.pages[0].mediabox[2:])
        for n, page in enumerate(reader.pages, 1):
            fill, first = None, None
            for operands, operator in ContentStream(page.get_contents(), reader).operations:
                if operator == b"rg":
                    fill = [float(x) for x in operands]
                elif operator == b"re" and first is None:
                    first = (fill, float(operands[2]), float(operands[3]))
            color, w, h = first
            for got, wanted in zip(color, report.PAPER.rgb()):
                self.assertAlmostEqual(got, wanted, 5, f"page {n}")
            self.assertAlmostEqual(w, width, 3)
            self.assertAlmostEqual(h, tall, 3)
        from PIL import Image as Pillow
        Pillow.new("RGB", (40, 30), "white").save(self.folder / "blank.png")
        image = report.picture(self.folder / "blank.png", 40, 30)
        self.assertEqual(image._img.getRGBData()[:3], bytes.fromhex("F7F4EF"))

    def test_labels_are_text_to_search_and_copy(self):
        self.make({"make": [{"name": "Plate", "quantity": 1, "material": "Steel"}]})
        words = " ".join(p.extract_text() for p in PdfReader(self.folder / "out.pdf").pages).split()
        for word in ("MATERIAL", "DATE", "PARTS", "PART"):
            self.assertIn(word, words)

    def test_tokens_that_are_new_stand_apart_from_cache_reads(self):
        data = {"tokens": [{"model": "m", "input": 138, "output": 57881, "cache_write": 337493, "cache_read": 13356943}],
                "time": [{"category": "Design", "seconds": 60, "tokens": 13752455}]}
        flat = self.flat(data)
        for said in ("NEW TOKENS 395,512 CACHE READS 13,356,943", "13,752,455", "97% of all", "A cache read is text",
                     "FRESH INPUT"):
            self.assertIn(said, flat)
        self.assertNotIn("cost", flat.lower())

    def test_tokens_of_a_mixed_conversation_are_not_shown(self):
        data = {"tokens_mixed": True, "tokens": [{"model": "claude-x", "input": 138, "output": 57881, "cache_write": 337493,
                                                  "cache_read": 13356943}],
                "time": [{"category": "Design", "seconds": 60, "tokens": 13752455}],
                "plan": {"windows": [{"kind": "seven_day", "used": 2}]}}
        for name, document in (("all", {}), ("record", {"document": "record"})):
            flat = self.flat({**data, **document}, name) if not document else self.paper({**data, **document}, name)[1]
            self.assertIn("the project's share of the tokens cannot be separated", flat)
            self.assertIn("counts in these points too", flat)
            for number in ("57,881", "337,493", "13,356,943", "13,752,455", "395,512", "claude-x"):
                self.assertNotIn(number, flat)

    def test_pictures_are_cropped(self):
        import report
        image = report.picture(png(self.folder / "a.png", 800, 600), 400, 400)
        self.assertAlmostEqual(image.drawWidth / image.drawHeight, (400 + 32) / (300 + 32), 2)

    def test_drawings_follow_the_appendix_on_its_page(self):
        sheets = self.folder / "sheets.json"
        sheets.write_text('[{"width": 420, "height": 297, "title": "Front Plate", "items": [], "dims": []}]', "utf-8")
        source, target = self.folder / "follow.json", self.folder / "follow.pdf"
        source.write_text(json.dumps({"drawings": str(sheets), "method": ["How."]}), "utf-8")
        subprocess.run([sys.executable, str(SCRIPT), str(source), str(target)], check=True, capture_output=True)
        pages = [page.extract_text() for page in PdfReader(target).pages]
        self.assertTrue(any("How the numbers were made" in p and "Engineering drawings" in p and "1 sheet follows" in p
                            and "BUILD" in p for p in pages[2:]))

    def paper(self, data, name):
        source, target = self.folder / f"{name}.json", self.folder / f"{name}.pdf"
        source.write_text(json.dumps(data), encoding="utf-8")
        done = subprocess.run([sys.executable, str(SCRIPT), str(source), str(target)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)
        reader = PdfReader(target)
        self.check_margins(reader, 4)
        for n, page in enumerate(reader.pages, 1):
            self.assertIn(f"{n} / {len(reader.pages)}", page.extract_text())
            self.assertNotIn("Contents", page.extract_text())
        return reader, " ".join(" ".join(p.extract_text() for p in reader.pages).split())

    def test_single_documents(self):
        from report import DOCUMENTS
        data = {**example(self.folder), "release": {"letter": "A", "ready": True, "open": [],
                                                   "folders": [{"name": "5 CAD", "what": "The STEP files"}]}}
        for kind, name in DOCUMENTS.items():
            for what, given in (("full", data), ("empty", {})):
                reader, flat = self.paper({**given, "document": kind}, f"{what}-{kind}")
                self.assertTrue(flat.count(name), kind)
                if what == "full":
                    self.assertIn("GEARBOX GBX-000", flat)
                    self.assertIn("Build 12 · 2026-12-31", flat)
        flat = self.paper({**data, "document": "start"}, "start")[1]
        for said in ("Release A", "Ready to make", "What is in each folder", "5 CAD", "No open points were recorded."):
            self.assertIn(said, flat)

    def test_start_here_stays_one_page(self):
        release = {"letter": "B", "ready": False, "folders": [{"name": "w " * 300, "what": "W" * 900}] * 30,
                   "open": [{"name": f"Open point {n}", "detail": "long words " * 100} for n in range(200)]}
        reader, flat = self.paper({**example(self.folder), "document": "start", "release": release,
                                   "title": "W" * 900}, "many")
        self.assertEqual(len(reader.pages), 1)
        self.assertIn("Not ready to make: 200 open points", flat)
        self.assertRegex(flat, r"\d+ more All of them are in the project report")
        names = "Drawings: GBX-102 Back Plate, GBX-302 Stage 1 Pinion 18T, GBX-502 Output Rear Spacer, and 10 more"
        flat = self.paper({**example(self.folder), "document": "start", "release": {"letter": "B", "ready": False,
                           "folders": [], "open": [{"name": names, "detail": "No tolerance."}]}}, "names")[1]
        self.assertIn(names, flat)  # a part's name is not cut

    def test_one_document_is_written_from_the_report_data(self):
        from binder import Binder, saved
        from checks import Bad
        folder = self.folder

        class App(Binder):
            data, cond, build = folder, threading.Condition(), {"status": "ok"}
            gathered = lambda self, body: {"build": 1, "title": "Winch", "number": "W-1"}
            current_build = lambda self, number: True

            def picture(self, *a):
                raise Bad("no page")

            def printed(self, script, source, path):
                done = subprocess.run([sys.executable, str(SCRIPT), str(source), str(path)], capture_output=True, text=True)
                return json.loads(done.stdout)

        target = folder / "start.pdf"
        more = {"release": {"letter": "C", "ready": True}}
        self.assertEqual(App().paper("start", target, {}, more), {"pages": 1})
        self.assertIn("Release C", PdfReader(target).pages[0].extract_text())
        activity = [{"kind": "export", "ok": True, "text": text, "detail": detail} for text, detail in
                    (("Saved out.pdf", "/a/out.pdf"), ("Exported d.pdf", ""))]
        self.assertEqual(saved(activity), [{"file": "out.pdf", "what": "Project report"}, {"file": "d.pdf", "what": ""}])

    def test_the_record_passes_on_that_tokens_are_mixed(self):
        from binder import Binder
        app = Binder()
        app.data = self.folder
        self.assertIs(app.recorded()["tokens_mixed"], False)
        app.record([{"kind": "mixed", "t": 1, "why": "start"}])
        self.assertIs(app.recorded()["tokens_mixed"], True)

    def test_bad_input(self):
        source = self.folder / "bad.json"
        source.write_text("{", encoding="utf-8")
        done = subprocess.run([sys.executable, str(SCRIPT), str(source), str(self.folder / "no.pdf")],
                              capture_output=True, text=True)
        self.assertIn("error", json.loads(done.stdout))
        self.assertEqual([p.name for p in self.folder.iterdir()], ["bad.json"])


if __name__ == "__main__":
    unittest.main()
