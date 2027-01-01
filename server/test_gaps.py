"""What the sheets of a drawing leave open or say against the model. Run: python server/test_gaps.py"""
import unittest
from unittest import mock

import build123d as b
from bd_warehouse.fastener import SocketHeadCapScrew

import cad_drawing
from cad_bolts import bolts, rule
import cad_gaps
from cad_gaps import entry_for, gaps
from test_bolts import Case, cap, plate, rod

TOLERANCE = "±0.1 mm"


def item(drawing=None, label="A", number="", material="6061-T6", process=None, refs=(("M/a",),)):
    return {"label": label, "name": label, "number": number, "material": material, "process": process, "made": True,
            "quantity": 1, "mass": 1.0, "refs": [list(group) for group in refs],
            "drawing": {"tolerance": TOLERANCE, **(drawing or {})}}


def met(kind, d, long=None, thread=None, fit=None):
    return [kind, d, long, thread, fit]


def found(part, *met_, open_=None, tapped=()):
    return [(one["rule"], one["text"]) for one in gaps([(part, [{"met": list(met_), "open": open_}])], tapped)]


def rules(*args, **kwargs):
    return [name for name, _ in found(*args, **kwargs)]


def thread(text, d, long=None, kind="blind", notes=()):
    return found(item({"threads": [{"diameter": d, "text": text}], "notes": list(notes)}), met(kind, d, long, thread=0))


def fit(given, text, d, notes=()):
    return found(item({"fits": [{"diameter": given, "text": text}], "notes": list(notes)}), met("blind", d, 10, fit=0))


def drawn(shape, drawing=None, **more):
    """The sheets of one part, and its gaps."""
    part = item(drawing, **more)
    sheets = cad_drawing.sheets([{**part, "shape": shape}], {"date": "2027-01-01"})
    return sheets, [(one["rule"], one["text"]) for one in gaps([(part, sheets)])]


def texts(sheets):
    return str([sheet["items"] for sheet in sheets])


def block(*cuts, z=20):
    shape = b.Box(60, 60, z, align=(b.Align.CENTER, b.Align.CENTER, b.Align.MAX))
    for cut in cuts:
        shape -= cut
    return shape


class Print(unittest.TestCase):
    """A class counts from the designer's diameter, not from the measured one."""

    def bore(self, given, kind, entry):
        from machining import bore

        return drawn(block(bore(given, 7, kind)), {"fits": [{"diameter": given, "text": entry}]})

    def test_the_sheet_prints_the_nominal_size(self):
        sheets, said = self.bore(22, "slide", "H7")
        self.assertIn("22 H7", texts(sheets))
        self.assertNotIn("22.01 H7", texts(sheets))
        values = [dim["value"] for sheet in sheets for dim in sheet["dims"] if dim["kind"] == "hole"]
        self.assertAlmostEqual(values[0], 22.0105, 3)
        self.assertNotIn("fit", [name for name, _ in said])

    def test_the_entry_whose_limits_hold_it_wins(self):
        entries = [{"diameter": 22, "text": "P7"}, {"diameter": 22, "text": "H7"}]
        self.assertEqual((entry_for(entries, 22.0105), entry_for(entries, 21.9755)), (1, 0))
        self.assertEqual(entry_for([{"diameter": 120, "text": "F8"}], 120.063), 0)
        self.assertIsNone(entry_for(entries, 22.2))

    def test_two_seats_and_a_wide_loose_one(self):
        from machining import bore

        both = [{"diameter": 22, "text": "P7"}, {"diameter": 22, "text": "H7"}]
        sheets, _ = drawn(block(b.Pos(-15, 0, 0) * bore(22, 7, "press"), b.Pos(15, 0, 0) * bore(22, 7, "slide")), {"fits": both})
        self.assertEqual((texts(sheets).count("22 P7"), texts(sheets).count("22 H7"), sheets[0]["left"]), (1, 1, []))
        wide = b.Box(160, 160, 20, align=(b.Align.CENTER, b.Align.CENTER, b.Align.MAX)) - bore(120, 10, "loose")
        sheets, _ = drawn(wide, {"fits": [{"diameter": 120, "text": "F8"}]})
        self.assertEqual(("120 F8" in texts(sheets), sheets[0]["left"]), (True, []))


    def test_a_plain_hole_of_the_same_size_is_not_the_seat(self):
        from machining import bore

        cuts = b.Pos(-15, 0, 0) * bore(22, 7, "slide"), b.Pos(15, 0, 0) * b.Cylinder(11, 60)
        sheets, said = drawn(block(*cuts), {"fits": [{"diameter": 22, "text": "H7"}]})
        self.assertEqual(texts(sheets).count("22 H7"), 1)
        self.assertEqual([name for name, _ in said if name == "fit"], [])


class Thread(unittest.TestCase):
    def test_the_size(self):
        [(name, text)] = thread("M6 - 6H", 4.2)
        self.assertEqual(name, "thread")
        self.assertIn("4.92 to 5.65", text)
        self.assertEqual(thread("M5 - 6H", 4.2), [])
        for callout, d in (("M10×1.5 - 6H", 8.5), ("M10-6H", 8.5), ("M10x1-6H", 9), ("1/4-20 UNC-2B", 5.105), ("M3 - 6H, radial", 2.5)):
            self.assertEqual(thread(callout, d), [], callout)

    def test_the_tap_drills_of_bd_warehouse(self):
        from bd_warehouse.fastener import Screw

        outside = []
        for size, table in Screw.tap_hole_data.items():
            try:
                _, diameter, pitch = rule().thread_size(size)
            except ValueError:
                continue
            outside += [size for d in table.values() if not diameter - 1.0825 * pitch - 0.05 <= d <= diameter - 0.35 * pitch]
        self.assertEqual(sorted(outside), ["M21-2", "M21-2", "M22-2.5", "M22-2.5"])
        for callout, d in (("M3", 2.8), ("M5", 4.65), ("M8", 7.4)):
            self.assertEqual(thread(callout, d), [], callout)

    def test_a_depth_that_the_hole_cannot_hold(self):
        for long, want in ((10, ["thread"]), (11.1, ["thread"]), (11.2, [])):
            self.assertEqual([n for n, _ in thread("M5, 10 deep", 4.2, long)], want, long)
        self.assertEqual([n for n, _ in thread("M5 THRU", 4.2, 9)], ["thread"])
        self.assertEqual([n for n, _ in thread("M5 - 6H, 8 deep", 4.2, 6, "through")], ["thread"])


class Written(unittest.TestCase):
    """Other ways to write a fit or a depth, and which part a class is for."""

    def test_a_tolerance_in_numbers(self):
        from machining import bore

        sheets, said = drawn(block(bore(22, 7, "slide")), {"fits": [{"diameter": 22, "text": "+0.021/0"}]})
        self.assertIn("22 +0.021/0", texts(sheets))
        self.assertEqual([name for name, _ in said], [])
        self.assertEqual([n for n, _ in fit(22, "+0.005/0", 22.0105)], ["fit"])

    def test_inches_and_short_forms_of_a_depth(self):
        for callout, d, long in (("1/4-20 UNC-2B, 0.75 in deep", 5.105, 12.7), ("1/4-20 UNC-2B x 3/4 deep", 5.105, 12.7),
                                 ("M5x0.8 x 12", 4.2, 9), ("M5 - 6H, 12 min deep", 4.2, 9)):
            self.assertEqual([n for n, _ in thread(callout, d, long)], ["thread"], callout)
        self.assertEqual(thread("1/4-20 UNC-2B x 3/8 deep", 5.105, 12.7), [])
        self.assertEqual([n for n, _ in thread("M5, deep enough", 4.2, 9)], ["unread"])

    def test_usual_callouts(self):
        """The depth in mm that each gives: None for none, "unread" for one that is named and not compared."""
        inch = 25.4
        table = {
            "M5 - 6H x 12": 12, "M5x0.8-6H x 12": 12, "M5x0.8 - 6H x 12 DEEP": 12, "M5 x 0.8 x 12": 12,
            "M5 - 6H x 12 mm": 12, "M5 - 6H, 12 DP": 12, "M5 - 6H ↧ 12": 12, "M5 - 6H DEPTH: 12": 12,
            "M5 - 6H x 12 MIN FULL THREAD": 12, "4x M5 - 6H x 12, 4 PLACES": 12, "M5 - 6H, 12 min deep": 12,
            '1/4-20 UNC-2B x 0.75"': 0.75 * inch, "1/4-20 x 3/4": 0.75 * inch, "1/4-20 UNC-2B, 0.75 in. deep": 0.75 * inch,
            "#10-32 UNF-2B x 0.5 inch": 0.5 * inch,
            "M5 - 6H": None, "M5 - 6H THRU": None, "M5 - 6H FULL THREAD": None, "M3 - 6H, radial": None,
            **dict.fromkeys([
                "M5-6H, 4.2 drill x 16", "M5-6H, 1 x 45 chamfer", "M5-6H x 20 pitch", "M5-6H x 4 EQ SP",
                "M5x0.8 x 12 THRU", "M5 - 6H, 12 MIN FULL THREAD", "1/4-20 UNC-2B x .75 DP", "1/4-20 UNC-2B x 2",
                "1/4-20 UNC-2B, 3/0 deep", "M6 - 6H, C'BORE 11 x 6 DEEP", "M6 THRU, C'BORE 11 x 6 DEEP",
                "M6x1 x 90° CSK", "M6x1 - 6H x 90 deg CSK", "M5x0.8 x 12 PLACES", "M5 - 6H x 4 HOLES", "M5 - 6H (x 4)",
                "M5 - 6H THRU x 4",
                "M5-6H, 4.2 drill 16 deep", "M5-6H x 12 max", "M5-6H x 12°", "M5-6H, 12 deep drill", "M5-6H x 12 LG",
                "M5-6H x 12 deep x 45°", "M5-6H x 12-14 deep", "M5-6H x 12 / 15 deep", "M5-6H x 12 + 3",
                "M5-6H, depth 12 tap drill", "M5-6H csk 10 x 90", "M5-6H 2 PL x 12", "M5-6H x 12 mm dia"], "unread"),
        }
        got = {}
        for callout in table:
            known = cad_gaps.read(callout)
            got[callout] = "unread" if known[6] else known[3] and round(known[3], 4)
        self.assertEqual(got, {callout: round(d, 4) if isinstance(d, (int, float)) else d for callout, d in table.items()})
        self.assertEqual([n for n, _ in thread("M5x0.8 x 12 THRU", 4.2, 9, "through")], ["unread"])
        drawing = {"threads": [{"diameter": 4.2, "text": "M5 - 6H, 2 PLACES", "depth": 10}]}
        self.assertEqual(cad_drawing._extra(drawing, 4.2, "blind")[1], ["M5 - 6H, 10 deep, 2 PLACES"])

    def test_the_class_of_the_shaft_wins_over_numbers(self):
        entries = [{"diameter": 20, "text": "+0.021/0"}, {"diameter": 20, "text": "h7"}]
        self.assertEqual(entry_for(entries, 20, True), 1)

    def test_commas_and_inches_in_a_tolerance(self):
        self.assertEqual(fit(20, "±0,01", 20.01), [])
        self.assertEqual([n for n, _ in fit(22, "+.0008/-.0000 in", 22.0105)], ["unread"])

    def test_numbers_that_hold_win_over_a_class_that_does_not(self):
        entries = [{"diameter": 20, "text": "H7"}, {"diameter": 20, "text": "+0.04/+0.02"}]
        self.assertEqual(entry_for(entries, 20.03, False), 1)

    def test_a_class_of_a_hole_is_not_for_a_shaft(self):
        drawing = {"fits": [{"diameter": 20, "text": "H7"}]}
        self.assertEqual(cad_drawing._extra(drawing, 20, "shaft")[0], "20")
        self.assertEqual(cad_drawing._extra(drawing, 20, "through")[0], "20 H7")

    def test_the_depth_key_is_printed_and_compared(self):
        drawing = {"threads": [{"diameter": 4.2, "text": "M5", "depth": 10}]}
        self.assertEqual(cad_drawing._extra(drawing, 4.2, "blind")[1], ["M5, 10 deep"])
        self.assertEqual(rules(item(drawing), met("blind", 4.2, 10, thread=0)), ["thread"])

    def test_counterbores_count_from_the_face(self):
        def cut(d, deep):
            return b.Cylinder(d / 2, deep, align=(b.Align.CENTER, b.Align.CENTER, b.Align.MAX))

        _, said = drawn(block(cut(10, 4), cut(7, 8), cut(4.2, 40)), {"threads": [{"diameter": 4.2, "text": "M5 - 6H, 10 deep"}]})
        self.assertIn("goes through 12 mm", str(said))


class Fit(unittest.TestCase):
    def test_a_bore_with_the_size_of_a_fit_that_nobody_named(self):
        for d, name in ((22.0105, "H7"), (21.9755, "P7"), (120.063, "F8"), (12.0295, "F8")):
            [(rule_, text)] = found(item(), met("blind", d, 10))
            self.assertEqual(rule_, "fit")
            self.assertIn(f"size of {name} on", text)
        for d in (22, 22.05, 12.03):
            self.assertEqual(found(item(), met("blind", d, 10)), [], d)
        self.assertEqual(found(item({"notes": ["Bearing bore 22 H7"]}), met("blind", 22.0105, 10)), [])

    def test_a_class_counts_from_the_nominal_size(self):
        for given, name in ((4.99, "P7"), (5.01, "H7"), (22.04, "F8")):
            self.assertEqual([n for n, _ in fit(given, name, given)], ["fit"], given)
        for given in (6.35, 8.75, 9.525, 26.9875, 22):
            self.assertEqual(fit(given, "H7", given), [], given)
        self.assertEqual(fit(4.99, "±0.005", 4.99), [])

    def test_the_model_against_the_limits(self):
        [(name, text)] = fit(22, "H7", 22.0365)
        self.assertEqual(name, "fit")
        self.assertIn("means 22 to 22.021 mm, but the model has", text)

    def test_a_loose_bore(self):
        from machining import bore

        sheets, said = drawn(block(bore(22, 7, "loose")), {"fits": [{"diameter": 22.04, "text": "H7"}]})
        self.assertIn("22.04 H7", texts(sheets))
        self.assertIn("fit", [name for name, _ in said])


class Number(unittest.TestCase):
    def test_one_number_on_two_parts(self):
        pages = [(item(label=f"GBX-101 {n}", number="GBX-101"), [{}]) for n in ("A", "B")]
        [one] = gaps(pages)
        self.assertEqual((one["rule"], one["parts"]), ("number", ["GBX-101 A", "GBX-101 B"]))
        self.assertIn("on 2 different parts", one["text"])


class Depth(unittest.TestCase):
    def test_through_holes(self):
        for long, want in ((10, ["depth"]), (12, ["depth"]), (12.5, []), (40, [])):
            self.assertEqual([n for n, _ in thread("M5 - 6H, 8 deep", 4.2, long, "through")], want, long)

    def test_a_blind_hole_that_says_nothing(self):
        for notes, want in (((), ["depth"]), (("All threads 8 deep",), []), (("Deburr all threads",), ["depth"]),
                            (("Cover with tape",), ["depth"])):
            self.assertEqual([n for n, _ in thread("M5 - 6H", 4.2, 11.2, notes=notes)], want, notes)

    def test_tapped_through_plates(self):
        from machining import tapped

        for z, want in ((12, ["depth"]), (10, ["depth"]), (15, [])):
            _, said = drawn(block(tapped("M5", 8), z=z), {"threads": [{"diameter": 4.2, "text": "M5 - 6H, 8 deep"}]})
            self.assertEqual([name for name, _ in said], want, z)

    def test_a_counterbore_and_a_cross_hole(self):
        from machining import tapped

        entry = {"threads": [{"diameter": 4.2, "text": "M5 - 6H, 10 deep"}]}
        _, said = drawn(block(rod(4.2, -20, 0), rod(8, -12, 0)), entry)
        self.assertEqual([name for name, _ in said], ["thread"], said)
        cross = b.Pos(0, 0, -15) * b.Rot(0, 90, 0) * b.Cylinder(4, 70)
        _, said = drawn(block(rod(4.2, -15, 0), cross), {"threads": [{"diameter": 4.2, "text": "M5 - 6H"}]})
        self.assertEqual(said, [])


class TitleBlock(unittest.TestCase):
    def test_tolerance_and_material(self):
        for notes, want in (((), ["tolerance"]), (("ISO 2768-mK",), []), (("Keep centers 36 ±0.02",), ["tolerance"])):
            self.assertEqual(rules(item({"tolerance": "", "notes": list(notes)})), want, notes)
        self.assertEqual(rules(item(material=None)), ["material"])
        self.assertEqual(rules(item({"notes": ["Material: any aluminum"]}, material=None)), [])

    def test_one_gap_names_all_its_parts(self):
        parts = [(item({"tolerance": "", "notes": ["ISO 2768-mK"] if n == 3 else []}, label=f"P{n}"), [{}]) for n in range(7)]
        [one] = gaps(parts)
        self.assertEqual((one["rule"], len(one["parts"])), ("tolerance", 6))


class Sizes(unittest.TestCase):
    def test_a_drawing_that_failed(self):
        with mock.patch.object(cad_drawing, "_one", side_effect=RuntimeError("no")):
            _, said = drawn(block())
        self.assertIn("Only the overall sizes", str(said))

    def test_a_cone_on_a_milled_part(self):
        shape = block() + b.Cone(10, 4, 12, align=(b.Align.CENTER, b.Align.CENTER, b.Align.MIN))
        _, said = drawn(shape, process="mill")
        self.assertEqual([name for name, _ in said], ["sizes"], said)
        self.assertEqual(drawn(shape, process="print")[1], [])


class Unread(unittest.TestCase):
    def test_what_is_not_compared_is_said(self):
        for callout in ("M5 HELICOIL", "M4 x 10", "M18 - 6H"):
            self.assertEqual([n for n, _ in thread(callout, 4.2)], ["unread"], callout)
        self.assertEqual([n for n, _ in fit(10, "k6", 10.006)], ["unread"])
        self.assertEqual(gaps([], unseen=True)[0]["rule"], "unread")


class Screws(Case):
    def said(self, hole, drawing=None, **more):
        base = plate(-12, 0, [(hole, 0, 0)])
        build = self.make({"top": plate(0, 30, [(5.5, 0, 0)]), "base": base, "screw": cap(30, 40)})
        screwed = bolts(build, {}, 60)
        ref = next(ref for ref in build.parts if ref.endswith("base"))
        part = item(drawing, refs=((ref,),), **more)
        sheets = cad_drawing.sheets([{**part, "shape": base}], {"date": "2027-01-01"})
        return [one["rule"] for one in gaps([(part, sheets)], screwed["tapped"])]

    def test_screws_in_holes_without_a_named_thread(self):
        self.assertEqual(self.said(4.2), ["thread"])
        self.assertEqual(self.said(4.2, {"threads": [{"diameter": 4.2, "text": "M5"}]}), [])
        self.assertEqual(self.said(4.2, process="print"), [])
        self.assertEqual(self.said(4.2, {"notes": ["4x M5 - 6H THRU"]}), [])
        self.assertEqual(self.said(4.9), [])


if __name__ == "__main__":
    unittest.main()
