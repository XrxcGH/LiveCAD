"""What the sheets of a drawing leave open or say against the model. Run: python server/test_gaps.py"""
import unittest
from unittest import mock

import build123d as b

import cad_drawing
from cad_bolts import rule
from cad_gaps import entry_for
from test_bolts import rod

TOLERANCE = "±0.1 mm"


def item(drawing=None, label="A", number="", material="6061-T6", process=None, refs=(("M/a",),)):
    return {"label": label, "name": label, "number": number, "material": material, "process": process, "made": True,
            "quantity": 1, "mass": 1.0, "refs": [list(group) for group in refs],
            "drawing": {"tolerance": TOLERANCE, **(drawing or {})}}


def met(kind, d, long=None, thread=None, fit=None):
    return [kind, d, long, thread, fit]


def found(part, *met_, open_=None):
    return [(one["rule"], one["text"]) for one in gaps([(part, [{"met": list(met_), "open": open_}])])]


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
    return sheets, []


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


if __name__ == "__main__":
    unittest.main()
