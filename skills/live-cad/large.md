# Assemblies and large models

## Assemblies

1. **Lay it out first**, if it has sub-assemblies: each a block of the right size and place, named like it (`PMP-100 Frame`), and check reach, clearance, and mass while change is cheap. Give each its share of the allowed total, less 10 percent reserve, as `assembly.max_mass` in kg, set last, as a cut drops it: every build then says which is over. Weigh the fasteners too.
2. **Write the interfaces** in one module, `layout.py`, before you draw a part: where two sub-assemblies, or parts of different files, meet: plane, origin, bolt pattern, bore, and gap, each a named constant or `Plane`. Both sides import it.
3. **Build one sub-assembly at a time**, each in its own file that the main script imports, part by part.

## Large models

- Give every part its own function or file, so that one can change alone.
- Place copies with `part.moved(Location(...))`. It keeps the part's own place, which some bought parts have, such as bearings. Copies share one mesh, so hundreds of screws cost as much as one.
- Put `@kept` (`from keep import kept`) before each function that makes a shape, and set labels, materials, and studies on what it returns: only changed shapes build.
- Work on a part in its own file, then open the assembly.
- With the interfaces fixed in `layout.py`, agents can build large sub-assemblies side by side, one file each: give each its rows of `layout.py` and `requirements.md`.
