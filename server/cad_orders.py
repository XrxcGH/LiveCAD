"""Where a bought part comes from, and the list to order from. See Making in docs/protocol.md."""
import json
import re
import sys
from collections import Counter

KEYS = ("vendor", "number", "price", "pack", "currency", "link")
HOW = ('Write it as part.order = {"vendor": "McMaster-Carr", "number": "91290A140", "price": 14.25, "pack": 100, '
       '"currency": "USD", "link": "https://..."}. Only vendor is needed, and price is for one pack.')


def checked(order, ref):
    """The order as it is kept, with its pack and currency filled in, or ValueError."""
    def wrong(what):
        raise ValueError(f"{ref} has an order {what}. {HOW}")

    if not isinstance(order, dict):
        wrong("that is not a dict")
    if unknown := [key for key in order if key not in KEYS]:
        wrong(f"with the unknown key {', '.join(map(repr, unknown))}")
    if "vendor" not in order:
        wrong("without a vendor")
    kept = {}
    for key in ("vendor", "number", "link"):
        if key in order:
            text = order[key].strip() if isinstance(order[key], str) else ""
            if not text or not text.isprintable():
                wrong(f"whose {key} is not text in quotes on one line, without hidden characters")
            kept[key] = text
    if "link" in kept and not kept["link"].startswith("https://"):
        wrong("whose link does not start with https://")
    if "price" in order:
        price = order["price"]
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 <= price <= sys.float_info.max:
            wrong("whose price is not a number of at least 0")
        kept["price"] = float(price)
    pack, currency = order.get("pack", 1), order.get("currency", "USD")
    if isinstance(pack, bool) or not isinstance(pack, int) or pack < 1:
        wrong("whose pack is not a whole number of at least 1")
    if not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency):
        wrong("whose currency is not three capital letters")
    return kept | {"pack": pack, "currency": currency}


def listed(parts):
    """The order list of these parts, as they stand in model.json: a section for each vendor, and the bought parts that
    have none. A unit counts once, and parts with the same vendor and number are one line, named by the first of them."""
    vendors, without, units = {}, Counter(), set()
    for part in parts:
        unit = part.get("unit")
        if unit in units or not (unit or part.get("process") == "bought"):
            continue
        if unit:
            units.add(unit)
        label = re.sub(r"~\d+$", "", unit.split("/")[-1]) if unit else part["label"]
        order = part.get("order")
        if not order:
            without[label] += 1
            continue
        number = order.get("number")
        key = number or (label, json.dumps(order, sort_keys=True))  # with no number, only all of it tells parts apart
        first = {"number": number or "", "part": label, "needed": 0}
        line = vendors.setdefault(order["vendor"], {}).setdefault(key, first)
        line["needed"] += 1
        # a later part of the line may be the first to give a price or a link
        if "price" not in line:
            line.update({name: order[name] for name in ("price", "pack", "currency") if name in order})
        if "link" in order:
            line.setdefault("link", order["link"])
    sections = []
    for vendor in sorted(vendors, key=str.casefold):
        lines, totals, unpriced = [], Counter(), 0
        for line in sorted(vendors[vendor].values(), key=lambda line: line["part"].casefold()):
            packs = -(-line["needed"] // line["pack"])
            price = line.get("price")
            total = None if price is None else round(price * packs, 4)
            if total is None:
                unpriced += 1
            else:
                totals[line["currency"]] += total
            lines.append({**{key: line[key] for key in ("part", "needed", "pack", "currency")}, "packs": packs,
                          "number": line["number"], "price": price, "total": total, "link": line.get("link", "")})
        note = f"{unpriced} line{' has' if unpriced == 1 else 's have'} no price" if unpriced else ""
        sections.append({"vendor": vendor, "lines": lines, "note": note,
                         "totals": [(currency, round(total, 4)) for currency, total in sorted(totals.items())]})
    return {"vendors": sections, "without": sorted(without.items())}
