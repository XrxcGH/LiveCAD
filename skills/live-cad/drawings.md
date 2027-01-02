# Bought parts, orders, drawings, and exports

## Bought parts

For what `bought` and `bd_warehouse` lack, take the part from McMaster-Carr unless the person names another supplier, and use its STEP file: from the part's own page, one part at a time, only those the design needs, once the person allows the download. If the page does not let you, or you have no browser, ask the person for the file. Keep these files in the project folder: they are the supplier's, so do not publish them or put them in a public repository. From other suppliers take files only where their terms allow it.

## Orders

Say where each bought part comes from: `part.order = {"vendor": "McMaster-Carr", "number": "91290A140", "price": 14.25, "pack": 100, "link": "https://..."}`, with number, price, and link read from the vendor's page, never from memory; only `vendor` is needed. `price` is for one pack, in `"currency"` (such as `"EUR"`, `USD` when not given). For a bought assembly the order goes on the assembly itself. For material cut from a length, on a made part too, give `"stock"` and `"cut"` in mm and the material's `"name"`, with the price of one length and no `"pack"`. What is not drawn, such as glue or wire, goes into `supplies.json` beside the model as `[{"name", "needed", "vendor", ...}]`. The `.csv` and the report list what to order by vendor. Take several parts from one vendor where that saves shipping.

## Drawings and exports

- `export` writes the flat patterns of sheet parts as `.dxf`, one by one or with `sheets` laid out on stock sheets, the cut list with everything to make, buy, and wire as `.csv`, and dimensioned drawings of the assembly and each part as `.pdf`.
- A drawing measures every size from the shape but the nominal diameter of a fit: in `fits`, `diameter` is the nominal size. Say what the shape cannot tell with `part.drawing = {"fits": [{"diameter": 22, "text": "H7"}], "threads": [{"diameter": 8.5, "text": "M10×1.5 - 6H", "depth": 12}], "tolerance": "±0.1 mm", "finish": "Ra 1.6", "notes": ["Break all edges 0.3"]}`, each key only when you know it.
- An export of drawings ends with what they leave open or say against the model: fix what follows from the design, and ask the person for the rest. Never make up a tolerance or material to quiet it.
- What holds for every sheet goes into `shop.json`: `{"drawing": {"paper": "inch", "projection": "third", "tolerance": "±0.1 mm", "drawn_by": "..."}}`.
