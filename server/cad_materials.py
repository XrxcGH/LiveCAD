"""The materials of bd_materials, with a title a person knows and the color each has in real life."""
import re

import bd_materials

from cad_mesh import hex_color

# Part of a catalog name -> color, the first match wins. The catalog's own colors are stand-ins:
# white for every plastic, and one gray for every steel.
COLORS = (
    # woods
    ("oak", "#b8925f"), ("beech", "#c79e73"), ("mdf", "#b29370"),
    # metals
    ("52100", "#d8dade"), ("alsi10mg", "#b1b3b5"), ("alu_", "#a9aeb5"), ("brass", "#c9a45c"), ("bronze", "#b0814c"),
    ("copper", "#c87f5a"), ("gold", "#f2cc6c"), ("magnesium", "#a8a7a2"), ("silver", "#eeeeec"),
    ("titanium_tc4_as_built", "#8d8a84"), ("titanium", "#9d988f"), ("316l_as_built", "#a9abad"),
    ("stainless", "#c6c8cb"), ("hot_rolled", "#70757c"), ("toolsteel_generic_as_built", "#82868c"),
    ("springsteel", "#7f858e"), ("steel", "#a3a6ab"),
    # filled plastics before plain ones
    ("cfrp", "#2a2b2e"), ("carbon", "#333539"), ("petg_cf", "#33353a"), ("pps_cf", "#2c2d30"), ("gf35", "#cfccc2"),
    ("abs_", "#e6e0ce"), ("asa_", "#e2ddcd"), ("fr4", "#b9c08a"), ("nylon_pa12", "#e9e6dc"), ("nylon", "#e6e1d0"),
    ("pc_", "#cfe0ea"), ("hdpe", "#eceee9"), ("peek", "#b59a72"), ("petg", "#cfd9dc"), ("bakelite", "#4a2a1c"),
    ("pla_", "#ece7d8"), ("pmma", "#dcebf0"), ("pom_", "#f0efea"), ("pp_", "#e4e7e6"), ("ptfe", "#f6f6f3"),
    ("rubber", "#2b2c2e"), ("tpu", "#d9dad4"),
    # glass and printing resins
    ("borosilicate", "#dceaf0"), ("sodalime", "#d3e6e0"), ("castable", "#4f7fa8"), ("ceramic_", "#f1efe9"),
    ("esd_", "#2e2f32"), ("flexible_", "#3a3b3d"), ("hightemp_", "#d9c79a"), ("standard_", "#9ea1a4"),
    ("tough_", "#7d8589"), ("transparent_", "#dfe9ea"),
)


def color_of(name):
    """The color of a catalog material, or None where the catalog's own is right (paper, textile, and most wood)."""
    return next((color for part, color in COLORS if part in name.lower()), None)


TITLES = {  # where the rules of title() are not enough
    "pc_generic": "Polycarbonate (PC)", "pmma_generic": "Acrylic (PMMA)", "pom_generic": "Acetal (POM)",
    "pp_generic": "Polypropylene (PP)", "pe_hdpe": "Polyethylene (HDPE)", "ptfe_generic": "PTFE",
    "phenolic_bakelite": "Phenolic (Bakelite)", "cfrp_plate": "Carbon Fiber Plate", "fr4_generic": "Fiberglass (FR4)",
    "tpu_shore_95a": "TPU, Shore 95A", "petg_cf": "PETG, Carbon Filled", "pps_cf": "PPS, Carbon Filled",
    "nylon_pa12_gf35": "Nylon PA12, 35% Glass", "alu_g2024_aerospace": "Aluminum 2024", "alu_alsi10mg_as_built": "Aluminum AlSi10Mg, As Built",
    "alloysteel.g52100_hardened_low_tempered": "Bearing Steel 52100, Hardened",
    "mildsteel_plain_carbon_generic": "Mild Steel", "springsteel_generic_quenched_tempered": "Spring Steel",
    "magnesium_generic_structural": "Magnesium", "borosilicate_generic": "Borosilicate Glass",
    "sodalime_generic": "Soda-Lime Glass", "titanium_gr5_annealed": "Titanium Grade 5, Annealed",
    "titanium_tc4_as_built": "Titanium TC4, As Built", "woven_generic": "Woven Fabric", "engineeredwood_mdf": "MDF",
    "engineeredwood_osb": "OSB", "hardwood_generic": "Hardwood", "softwood_generic": "Softwood",
    "gold_pure": "Gold", "silver_pure": "Silver", "paper_office": "Office Paper",
}


def title(name, group):
    """AlloySteel_G4140_QUENCHED_TEMPERED -> Alloy Steel 4140, Quenched and Tempered."""
    if name.lower() in TITLES:
        return TITLES[name.lower()]
    base, *rest = re.split(r"[_.]", name)
    base = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).replace("Alu", "Aluminum")
    if group == "wood":
        return " ".join(w.capitalize() for w in rest)
    grade = re.sub(r"^G(?=A?\d)", "", rest.pop(0)) if rest and re.search(r"\d", rest[0]) else ""
    if rest and re.fullmatch(r"[TH]\d+", rest[0]):
        grade += "-" + rest.pop(0)
    state = " ".join(w.capitalize() for w in rest if w != "GENERIC").replace("Quenched Tempered", "Quenched and Tempered")
    base = {"Asa": "ASA", "Peek": "PEEK", "Esd": "ESD", "High Temp": "High-Temperature"}.get(base, base)
    if group == "resins":
        base += " Resin"
    return f"{base} {grade}".strip() + (f", {state}" if state else "")


def catalog():
    """The materials by listed name, plus every alias that leads to one."""
    listed, aliases = {}, {}
    for alias in bd_materials.material_names():
        finished = bd_materials.resolve(alias)
        canonical = bd_materials.canonical_name(finished)
        name = canonical.lower()
        aliases[alias.lower()] = aliases[name] = name
        group = type(finished.material).__module__.rsplit(".", 1)[-1]
        color = finished.pbr.interpolate_color() if finished.pbr else None
        listed[name] = {"name": name, "title": title(canonical, group), "group": group,
                        "density": finished.material.density / 1000,
                        "color": color_of(name) or (hex_color(color) if color else None)}
    return {"list": sorted(listed.values(), key=lambda m: (m["group"], m["title"])), "aliases": aliases,
            "density": {name: m["density"] for name, m in listed.items()},
            "color": {name: m["color"] for name, m in listed.items()}}


def helped(text):
    """An error text, and for a material by a wrong name the names that have those words in them."""
    asked = re.search(r"unknown material '([^']+)' \(.*\)", text)
    words = re.findall(r"[a-z]+|\d+", asked[1].lower()) if asked else ()
    names = [n for n in bd_materials.material_names() if all(w in n.lower() for w in words)] if words else ()
    return text.replace(asked[0], f"unknown material '{asked[1]}', did you mean {', '.join(names[:8])}?") if names else text
