"""What the sheets of a drawing leave open, or say against the model. It reads what cad_drawing noted while it drew:
each diameter that met the entries of the designer. See Drawings in docs/protocol.md."""
import re

from cad_bolts import rule

ISO = re.compile(r"[A-Za-z]{1,2}\d{1,2}(?![\w.])")
FITS = {"P7": "press", "H7": "slide", "F8": "loose"}  # h7 is a shaft: the case counts
ROUND = 0.0015  # mm


def limits(text, nominal):
    """(smallest, largest) of the class that a text starts with, on this diameter, or None when they are not known."""
    found = ISO.match(str(text))
    if not found or found[0] not in FITS or not 3 <= nominal <= 120:
        return None
    return rule().fit_size(nominal, FITS[found[0]])


def holds(band, d):
    return bool(band) and band[0] - ROUND <= d <= band[1] + ROUND


def entry_for(entries, d):
    """The number of the designer's entry that stands on a diameter, or None: one whose limits hold it, then the nearest."""
    best = None
    for i, entry in enumerate(entries):
        try:
            given = float(entry["diameter"])
        except (KeyError, TypeError, ValueError):  # the script can write anything there
            continue
        inside = holds(limits(entry.get("text"), given), d)
        if inside or abs(given - d) < 0.05:
            rank = not inside, abs(given - d)
            if best is None or rank < best[0]:
                best = rank, i
    return best and best[1]


def number(entry, d):
    """What a sheet prints for the measured `d` under a class: the designer's diameter, as a class counts from it.
    None when the measured size is to be printed."""
    given, text = float(entry["diameter"]), str(entry.get("text"))
    if not ISO.match(text):
        return None
    band = limits(text, given)
    return f"{given:g}" if band is None or abs(given - d) <= ROUND or holds(band, d) else None
