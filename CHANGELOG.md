# Changelog

What changed for you in each version.

## 0.2.0

This version takes Live CAD from a window that shows a model to one that also checks it, moves it, and hands it over.

### New

- **Checks after every build.** The Checks panel lists parts that cut into each other or touch nothing, what a shop could not make, what collides when a joint moves, and the stress in parts with a strength study. Select a finding to see its faces.
- **Parts that can be made.** Modules for bent sheet metal, plates, tubes, milled, turned, and printed parts, joints, wiring, strength, and lightening. A part says how it is made, also when it is turned and then milled.
- **Joints.** Hinges, slides, and gears or belts that follow them, each with a slider in the Motion panel.
- **Simulation by real physics.** Motors from their data sheets, gears, friction, loads, contact, and your own control code. A run plays in the window and can end a video.
- **Engineering drawings as PDF.** The assembly with balloons and a parts list, and a dimensioned sheet for each part that is made.
- **Sheet layouts.** All flat parts laid out on stock sheets, as one DXF for each sheet.
- **A project report as PDF.** A business summary and a technical binder: the request, each requirement and its source, the parts, the checks, the drawings, the time, and the tokens.
- **Questions first.** Claude asks everything that decides the design at the start, and looks up the rest in official sources.
- **Video cameras.** Turn around the model, follow the parts being added, zoom out as it grows, stand still, or turn as the window did.

### Better

- Each model has its own window and its own history.
- A part keeps its shape until its own source changes, so edits of a large model are faster.
- Printed parts are exported with their best side up, on the bed.
- A job that needs too much memory stops and says so.

### Not tested

- The drawings, flat patterns, and sheet layouts have not been used in a real shop or a CAM program. Check them before you cut.
- The strength results are compared with formulas, not with parts that were loaded until they failed.
- The simulation does not run on Macs with an Intel processor.

## 0.1.0

The first version: the live window, materials and colors, exact measuring, notes, playback, video, and export.
