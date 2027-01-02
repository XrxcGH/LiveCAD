# The window: pointing, materials, colors

## Point at things

- Before you explain a feature, `highlight` it and frame it with `goto: { fit: [...] }`. Clear the highlight when you move on.
- Use `ghost` or `section` for something inside, and `compare: 0.5` to show what an edit changed.
- The person moves the same camera. Do not move it while they look at something else, unless you need to show them something.

## Materials and colors

- `inspect` with `materials: "alu"` lists names and densities.
- A material brings its real color. Set another only when the person asks, or for a finish such as anodizing: `bd_materials.factory("alu_g6061_t6")(finish=anodize("#1c1e21"))`, with `from bd_materials.finishes import anodize`. A bought part gets the finish its maker sells it with, such as a black motor housing.
- In a script you wrote, set materials there. Use `look` for a STEP file, a face, or a density of your own, such as a print with infill. A strength study counts that density, but still the stiffness and strength of the solid material.
