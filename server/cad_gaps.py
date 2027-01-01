"""What the sheets of a drawing leave open, or say against the model. It reads what cad_drawing noted while it drew:
each diameter that met the entries of the designer. See Drawings in docs/protocol.md."""
import re
from fractions import Fraction

from cad_bolts import rule

ISO = re.compile(r"[A-Za-z]{1,2}\d{1,2}(?![\w.])")
FITS = {"P7": "press", "H7": "slide", "F8": "loose"}  # h7 is a shaft: the case counts
ROUND = 0.0015  # mm
CALLOUT = re.compile(r"(?:\d+\s*[x×]\s+)?(M\d+(?:\.\d+)?|#\d+|\d+/\d+|\d+(?=-))"
                     r"(?:\s*[x×-]\s*(\d+(?:\.\d+)?)(?![\d.hg]))?(?!\w)", re.I)
NOT_A_TAP = re.compile(r"(?i)\b(insert|heli|coil|STI|heat|press|nut|clear|free|close|screw|bolt|rivet)")
LENGTH = r"(\d+[ -]\d+/\d+|\d+/\d+|\d*\.?\d+)\s*(mm|inch(?:es)?\b|in\b\.?|\")?"
# what stands between a thread and its depth: UNC-2B, - 6H, LH
CLASS = re.compile(r"(?:\s*-?\s*(?:UNEF|UNC|UNF|UNS|UN)\b)?(?:\s*-?\s*(?:(?:\d[gh]){1,2}|\d[ab])(?![a-z]))?(?:\s*-?\s*LH\b)?", re.I)
# The forms that are certain: "x 12", "12 deep", "depth 12", right behind the class, with nothing after but "deep",
# "min", or a comma. Any other number may be a drill, a chamfer, or a count: it is not read, and that is told.
MIN = r"(?:min(?:imum|\.)?(?![a-z])\s*)?"
CERTAIN = re.compile(rf"[\s,;]*(?:[x×]\s*{LENGTH}|{LENGTH}\s*{MIN}(?:deep|dp)(?![a-z])|(?:depth|↧)\s*[:=]?\s*{MIN}{LENGTH})"
                     rf"\s*{MIN}(?:(?:deep|dp|full(?:\s+thread)?)(?![a-z])\s*)?{MIN}\.?\s*(?=$|[,;])", re.I)
ABOUT_DEPTH = re.compile(r"(?i)deep|depth|↧|\bdp\b|thru|through|full")
HINT = "If other holes of this size are deeper, leave the depth out and give each one in a note."
ORDER = ("thread", "fit", "number", "depth", "tolerance", "material", "sizes", "unread")


def limits(text, nominal):
    """(smallest, largest) of the class that a text starts with, on this diameter, or None when they are not known."""
    found = ISO.match(str(text))
    if not found or found[0] not in FITS or not 3 <= nominal <= 120:
        return None
    return rule().fit_size(nominal, FITS[found[0]])


def holds(band, d):
    return bool(band) and band[0] - ROUND <= d <= band[1] + ROUND


def seated(fits, diameters):
    """The fit entries, each one that a hole is modeled for held to it: bore() of library/machining.py cuts at the middle of
    the tolerance, and then a plain hole of the nominal diameter is another one."""
    out = []
    for entry in fits:
        try:
            band = limits(entry["text"], float(entry["diameter"]))
        except (KeyError, TypeError, ValueError):
            band = None
        middle = band and sum(band) / 2
        # a class that has the nominal size in the middle says nothing about which hole is meant
        if middle and abs(middle - float(entry["diameter"])) > 0.003 and any(abs(d - middle) < 0.002 for d in diameters):
            entry = {**entry, "only": middle}
        out.append(entry)
    return out


def entry_for(entries, d, shaft=None):
    """The number of the designer's entry that stands on a diameter, or None: one whose limits hold it, then the nearest.
    With `shaft` True or False, a class of the other one does not stand there: h7 is for a shaft, H7 for a hole."""
    best = None
    for i, entry in enumerate(entries):
        try:
            given = float(entry["diameter"])
        except (KeyError, TypeError, ValueError):  # the script can write anything there
            continue
        if isinstance(entry.get("only"), float) and abs(d - entry["only"]) >= 0.002:
            continue
        case = ISO.match(str(entry.get("text")))
        if shaft is not None and case and case[0][0].islower() != shaft:
            continue
        text = str(entry.get("text"))
        inside = holds(limits(text, given), d) or holds(deviations(given, text), d)
        if inside or abs(given - d) < 0.05:
            unknown = case and limits(text, given) is None  # h7: not told apart from one that holds
            rank = not (inside or unknown), shaft is not None and not case, abs(given - d)
            if best is None or rank < best[0]:
                best = rank, i
    return best and best[1]


def number(entry, d):
    """What a sheet prints for the measured `d` under a class: the designer's diameter, as a class counts from it.
    None when the measured size is to be printed."""
    given, text = float(entry["diameter"]), str(entry.get("text"))
    if not ISO.match(text):
        return f"{given:g}" if text.startswith(("+", "-", "±", "\u2212")) else None
    band = limits(text, given)
    return f"{given:g}" if band is None or abs(given - d) <= ROUND or holds(band, d) else None


def deviations(given, text):
    """(smallest, largest) of "±0.05" or "+0.021/0" on this diameter, or None."""
    if re.search(r'(?i)\d\s*(?:in\b|inch|")', text):  # a sheet in millimeters does not convert them
        return None
    text = re.sub(r"(?<=\d),(?=\d)", ".", text.replace("\u2212", "-"))
    if both := re.match(r"±\s*(\d*\.?\d+)", text):
        return given - float(both[1]), given + float(both[1])
    pair = re.match(r"([+-]\s*\d*\.?\d+)\s*[/ ]\s*([+-]?\s*\d*\.?\d+)", text)
    if pair:
        low, high = sorted(float(one.replace(" ", "")) for one in pair.groups())
        return given + low, given + high
    return None


def thread_text(entry):
    """The text of a thread entry, with its `depth` key when the text gives none."""
    text, depth = str(entry.get("text")), entry.get("depth")
    found = CALLOUT.match(text)
    if type(depth) not in (int, float) or not depth > 0 or not found:
        return text
    end = CLASS.match(text, found.end()).end()
    if ABOUT_DEPTH.search(text[end:]) or CERTAIN.match(text[end:]):
        return text
    rest = text[end:].strip(" ,;")
    return f"{text[:end]}, {depth:g} deep" + (f", {rest}" if rest else "")


def read(text):
    """(size, diameter, pitch, depth or None, says through, says something of the depth, names a depth that is not read)
    of a thread callout, or None."""
    found = CALLOUT.match(text)
    if not found or NOT_A_TAP.search(text):
        return None
    size = found[1][0].upper() + found[1][1:]
    try:
        _, diameter, pitch = rule().thread_size(f"{size}-{found[2]}" if found[2] else size)
    except ValueError:
        return None
    if pitch > 0.3 * diameter:  # "M4 x 10" is a screw
        return None
    rest = text[CLASS.match(text, found.end()).end():]
    thru = bool(re.search(r"(?i)thru|through", rest))
    match = CERTAIN.match(rest)
    value = None
    if match:
        value, unit = next((match[i], match[i + 1]) for i in (1, 3, 5) if match[i])
        inch = unit and unit.lower() != "mm" or not unit and "/" in value
        # a bare small number beside an inch thread can be either: it is not guessed
        if not inch and not unit and not size.startswith("M") and float(value) < 3:
            value = None
        else:
            try:
                value = sum(float(Fraction(part)) for part in re.split(r"[ -]", value)) * (25.4 if inch else 1)
            except ZeroDivisionError:
                value = None
    words, full = re.search(r"(?i)deep|depth|↧|\bdp\b", rest), re.search(r"(?i)full", rest)
    number = re.search(r"\d", rest)
    unread = value is None and bool(match or re.search(r"(?i)[x×]\s*\.?\d", rest) or (words and (number or not (full or thru)))
                                    or (full and number))
    return size, diameter, pitch, value, thru, bool(match or unread or ABOUT_DEPTH.search(rest)), unread


def said(notes, *words, also=None):
    """Does a note of the person hold one of these words, and `also` in the same note?"""
    found = re.compile(rf"(?<!\w)({'|'.join(map(re.escape, words))})(?!\w)", re.I)
    return any(found.search(note) and (not also or also.search(note)) for note in notes)


def about_threads(size):
    return size, "thread", "threads", "threaded", "tap", "taps", "tapped"


def short(value):
    return f"{round(value, 2):g}"


def nominal(given, text):
    """The nominal size that a diameter was meant as, when it is not one itself, else None."""
    half = round(given * 2) / 2
    inch = round(given / 0.79375) * 0.79375  # 1/32 in
    if abs(given - half) <= 0.0005 or abs(given - inch) <= 0.0051:
        return None
    band = limits(text, half)
    return half if abs(given - half) <= 0.0301 or band and band[0] - 0.005 <= given <= band[1] + 0.005 else None


def thread_gaps(kind, d, long, text, notes):
    """(rule, text) of one bore or shaft under a thread callout."""
    known = read(text)
    if known is None:
        yield "unread", f'"{text}" was not compared with its hole.'
        return
    size, diameter, pitch, depth, thru, says, unread = known
    what = "shaft" if kind == "shaft" else "hole"
    if unread:
        yield "unread", f'The depth in "{text}" was not read, so it was not compared with its hole.'
    low, high = (diameter - 0.7 * pitch, diameter + 0.05) if kind == "shaft" else (diameter - 1.0825 * pitch, diameter - 0.35 * pitch)
    if not low - 0.05 <= d <= high:
        yield "thread", f'"{text}" does not fit its {short(d)} mm {what}. That thread needs {low:.2f} to {high:.2f} mm.'
        return
    if long is None or kind == "shaft":
        return
    if kind == "blind":
        if depth and depth + 1.5 * pitch > long + 0.01:
            yield "thread", (f'"{text}" stands on a hole {short(long)} mm deep. A tap needs about {short(depth + 1.5 * pitch)} mm '
                             f"there. {HINT}")
        elif thru and not depth:
            yield "thread", f'"{text}" stands on a hole that ends {short(long)} mm deep. {HINT}'
        elif not says and not said(notes, *about_threads(size), also=ABOUT_DEPTH):
            yield "depth", (f'"{text}" does not say how deep the thread goes. Its hole is {short(long)} mm deep. Add the depth, '
                            "or give it in a note.")
    elif depth and depth > long + pitch / 2:
        yield "thread", f'"{text}" stands on a hole that goes through {short(long)} mm. {HINT}'
    # the lead of a tap and the drill point take that much anyway
    elif depth and pitch / 2 < long - depth < rule().TAP_LEAD * pitch + 0.3 * d + 0.01 and not said(notes, *about_threads(size)):
        yield "depth", (f'"{text}" stands on a hole that goes through {short(long)} mm, so the last {short(long - depth)} mm stay '
                        "plain. Thread it through or end the hole inside, or say in a note that it is meant.")


def fit_gaps(d, entry):
    """(rule, text) of one diameter under a class of the designer."""
    given, text = float(entry["diameter"]), str(entry.get("text"))
    if not ISO.match(text):
        band = deviations(given, text)
        if abs(given - d) <= ROUND or holds(band, d):
            return
        if band:
            yield "fit", (f'"{given:g} {text}" means {round(band[0], 3):g} to {round(band[1], 3):g} mm, but the model has '
                          f"{round(d, 3):g} mm there.")
        else:
            yield "unread", f'"{given:g} {text}" was not compared with the {round(d, 3):g} mm of the model.'
        return
    written, meant = f"{given:g} {text}", nominal(given, text)
    if meant is not None:
        yield "fit", (f'"{written}": a class counts from the nominal size, so this is not {meant:g} {text}. Give the diameter '
                      f"as {meant:g} if that is meant.")
        return
    band = limits(text, given)
    if abs(given - d) <= ROUND or holds(band, d):
        return
    if band:
        yield "fit", (f'"{written}" means {round(band[0], 3):g} to {round(band[1], 3):g} mm, but the model has '
                      f"{round(d, 3):g} mm there.")
    else:
        yield "unread", f'"{written}" was not compared with the {round(d, 3):g} mm of the model.'


def unnamed_fit(d, notes):
    """(rule, text) of a bore that has the size of a fit that no entry names."""
    for size in (round(d * 2) / 2, round(d / 1.5875) * 1.5875):
        for name, fit in FITS.items():
            if 3 <= size <= 120 and abs(sum(rule().fit_size(size, fit)) / 2 - d) <= 0.0002 and not said(notes, name):
                yield "fit", (f"The {d:.2f} mm bore has the size of {name} on {size:g} mm, but the drawing names no fit. "
                              "Name it if it is one.")
                return


def part_gaps(item, sheets, tapped):
    """(rule, text) of one made part. `tapped` holds (ref, hole, diameter, pitch) of the screws that hold in a hole."""
    drawing, printed = item["drawing"], item.get("process") == "print"
    notes = [str(n) for n in drawing.get("notes") or []]
    first = sheets[0] if sheets else {}
    refs = {ref for group in item.get("refs") or [] for ref in group}
    mine = sorted({(hole, d, pitch) for ref, hole, d, pitch in tapped if ref in refs})
    for kind, d, long, thread, fit in first.get("met") or []:
        if thread is not None:
            yield from thread_gaps(kind, d, long, thread_text(drawing["threads"][thread]), notes)
        if fit is not None:
            yield from fit_gaps(d, drawing["fits"][fit])
        if printed or kind == "shaft" or thread is not None:
            continue
        for hole, screw, pitch in mine:
            name = f"M{short(screw)}" if (2 * screw).is_integer() else f"{screw:.2f} mm"
            if (abs(hole - d) < 0.05 and screw - 1.0825 * pitch - 0.05 <= d <= screw - 0.35 * pitch
                    and not said(notes, *about_threads(name))):
                yield "thread", (f"{name} screws hold in the {short(d)} mm holes, but the drawing names no thread there. "
                                 "A shop would leave them plain.")
        if fit is None:
            yield from unnamed_fit(d, notes)
    if not drawing.get("tolerance") and not said(notes, "tolerance", "2768"):
        yield "tolerance", "The title block states no general tolerance, so each shop takes its own."
    if not item.get("material") and not said(notes, "material"):
        yield "material", "The title block states no material."
    if not printed and first.get("open") == "sizes":
        yield "sizes", "Some sizes are left to the CAD model. Send the CAD file with the drawing."
    if not printed and first.get("open") == "overall":
        yield "sizes", "Only the overall sizes could be drawn. Send the CAD file with the drawing."


def gaps(pages, tapped=(), unseen=False):
    """[{"rule", "text", "parts"}] of [(item, sheets)] of all made parts of an export, the worst first. `unseen`: the
    screws were not looked at."""
    found, numbers = {}, {}
    for item, sheets in pages:
        if item.get("number"):
            numbers.setdefault(item["number"], []).append(item["label"])
        for one in part_gaps(item, sheets, tapped):
            found.setdefault(one, {})[item["label"]] = None
    for value, parts in numbers.items():
        if len(parts) > 1:
            text = (f"The number {value} is on {len(parts)} different parts. Give each its own, or place copies if they are "
                    "meant to be equal.")
            found["number", text] = dict.fromkeys(parts)
    if unseen:
        found["unread", "The screws were not looked at, so threads that the drawings do not name are not known."] = {}
    return [{"rule": name, "text": text, "parts": list(parts)}
            for (name, text), parts in sorted(found.items(), key=lambda one: ORDER.index(one[0][0]))]
