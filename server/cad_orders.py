"""Where a bought part or the material of a made one comes from, and the list to order from. See Making in
docs/protocol.md."""
import json
import math
import re
from collections import Counter

KEYS = ("vendor", "number", "price", "pack", "currency", "link", "name", "stock", "cut")
KERF = 3  # mm that each saw cut takes from a length of stock
MOST = 10**9  # of anything, so that every total is a number
HOW = ('Write it as part.order = {"vendor": "McMaster-Carr", "number": "91290A140", "price": 14.25, "pack": 100, '
       '"currency": "USD", "link": "https://..."}. Only vendor is needed, and price is for one pack. For material cut '
       'from a length, add "stock" (the length sold, mm) and "cut" (the length this part takes, mm), without "pack": '
       'price is then for one length. "name" says what the line is called.')
SUPPLIES = ('Write supplies.json as [{"name": "Glue", "needed": 2, "vendor": "Acme", "number": "G1", "price": 4.5, '
            '"pack": 1, "currency": "USD", "link": "https://..."}]. Only name, needed, and vendor are needed.')


def above(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and 0 < value <= MOST


def checked(order, ref, how=HOW):
    """The order as it is kept, with its currency filled in, or ValueError."""
    def wrong(what):
        raise ValueError(f"{ref} has an order {what}. {how}")

    if not isinstance(order, dict):
        wrong("that is not a dict")
    if unknown := [key for key in order if key not in KEYS]:
        wrong(f"with the unknown key {', '.join(map(repr, unknown))}")
    if "vendor" not in order:
        wrong("without a vendor")
    kept = {}
    for key in ("vendor", "number", "link", "name"):
        if key in order:
            text = order[key].strip() if isinstance(order[key], str) else ""
            if not text or not text.isprintable():
                wrong(f"whose {key} is not text in quotes on one line, without hidden characters")
            kept[key] = text
    if "link" in kept and not kept["link"].startswith("https://"):
        wrong("whose link does not start with https://")
    if "price" in order:
        price = order["price"]
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 <= price <= MOST:
            wrong("whose price is not a number from 0 to a billion")
        kept["price"] = float(price)
    if ("stock" in order) != ("cut" in order):
        wrong("with only one of stock and cut")
    if "stock" in order:
        for key in ("stock", "cut"):
            if not above(order[key]):
                wrong(f"whose {key} is not a number above 0 and up to a billion")
            # a calculated length differs in its last digits
            kept[key] = round(float(order[key]), 6)
        if kept["cut"] > kept["stock"]:
            wrong("whose cut is longer than its stock")
        if "pack" in order:
            wrong("with a pack beside its stock, whose price is for one length")
    if "pack" in order:
        pack = kept["pack"] = order["pack"]
        if isinstance(pack, bool) or not isinstance(pack, int) or not 1 <= pack <= MOST:
            wrong("whose pack is not a whole number from 1 to a billion")
    currency = order.get("currency", "USD")
    if not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency):
        wrong("whose currency is not three capital letters")
    return kept | {"currency": currency}


def supplied(entries):
    """What is ordered and not drawn, as supplies.json says it: (order, needed) pairs, or ValueError."""
    if not isinstance(entries, list):
        raise ValueError(f"supplies.json is not a list. {SUPPLIES}")
    kept = []
    for n, entry in enumerate(entries, 1):
        ref = f"Entry {n} of supplies.json"

        def wrong(what):
            raise ValueError(f"{ref} {what}. {SUPPLIES}")

        if not isinstance(entry, dict):
            wrong("is not a dict")
        if "stock" in entry or "cut" in entry:
            wrong("has a stock or cut, which only a part has")
        if "name" not in entry:
            wrong("has no name")
        needed = entry.get("needed")
        if not above(needed):
            wrong("has a needed that is not a number above 0 and up to a billion")
        if needed % 1 and "pack" not in entry:
            wrong("has a needed that is a fraction but no pack")
        order = checked({key: value for key, value in entry.items() if key != "needed"}, ref, SUPPLIES)
        kept.append((order, needed))
    return kept


def bars(cuts, stock):
    """How many lengths of stock give all these pieces: each, the longest first, goes into the first length that still
    has room for it and a saw cut."""
    used = []
    for cut in sorted(cuts, reverse=True):
        for n, length in enumerate(used):
            if length + KERF + cut <= stock + 1e-6:
                used[n] += KERF + cut
                break
        else:
            used.append(cut)
    return len(used)


def given(orders, *keys):
    """The first of these orders that says all of this."""
    return next((order for order in orders if all(key in order for key in keys)), {})


def listed(parts, supplies=()):
    """The order list of these parts, as they stand in model.json, and of `supplies`: a section for each vendor, and the
    bought parts that have none. A unit counts once, and parts with the same vendor and number are one line, named by the
    first name given, else by the first of them. A price goes with the pack it was given for. Lengths of stock that
    differ are lines of their own."""
    vendors, without, units = {}, Counter(), set()

    def add(order, label, needed):
        number, stock = order.get("number"), order.get("stock")
        if number:
            key = number, stock
        else:  # with no number, only all of it but the cut tells parts apart
            alike = {name: value for name, value in {"pack": 1, **order}.items() if name not in ("cut", "name")}
            key = order.get("name", label), json.dumps(alike, sort_keys=True)
        first = {"number": number or "", "part": label, "needed": 0, "stock": stock, "orders": []}
        line = vendors.setdefault(order["vendor"], {}).setdefault(key, first)
        line["needed"] += needed
        line["orders"].append(order)

    for part in parts:
        unit, order = part.get("unit"), part.get("order")
        # a made part counts when its order is for the length it is cut from
        if unit in units or not (unit or part.get("process") == "bought" or "stock" in (order or {})):
            continue
        if unit:
            units.add(unit)
        label = re.sub(r"~\d+$", "", unit.split("/")[-1]) if unit else part["label"]
        if order:
            add(order, label, 1)
        else:
            without[label] += 1
    for order, needed in supplies:  # its name does not rename the line of a part with the same number
        add({key: value for key, value in order.items() if key != "name"}, order["name"], needed)
    sections = []
    for vendor in sorted(vendors, key=str.casefold):
        lines, totals, unpriced = [], Counter(), 0
        for line in vendors[vendor].values():
            needed, stock, orders = round(line["needed"], 6), line["stock"], line["orders"]
            both = given(orders, "price", "pack")
            priced, size = both or given(orders, "price"), (both or given(orders, "pack")).get("pack", 1)
            needed = int(needed) if needed == int(needed) else needed
            packs = bars([order["cut"] for order in orders], stock) if stock else max(1, math.ceil(round(needed / size, 9)))
            price = priced.get("price")
            total = None if price is None else round(price * packs, 4)
            if total is None:
                unpriced += 1
            else:
                totals[priced["currency"]] += total
            # what is sold by length shows that length as its pack
            pack = f"{round(stock, 3):.15g} mm" if stock else size
            lines.append({"part": given(orders, "name").get("name", line["part"]), "needed": needed, "pack": pack,
                          "currency": priced.get("currency", "USD"), "packs": packs, "number": line["number"],
                          "price": price, "total": total, "link": given(orders, "link").get("link", "")})
        lines.sort(key=lambda line: line["part"].casefold())
        note = f"{unpriced} line{' has' if unpriced == 1 else 's have'} no price" if unpriced else ""
        sections.append({"vendor": vendor, "lines": lines, "note": note,
                         "totals": [(currency, round(total, 4)) for currency, total in sorted(totals.items())]})
    return {"vendors": sections, "without": sorted(without.items())}
