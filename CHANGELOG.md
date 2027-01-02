# Changelog

What changed for you in each version.

## 0.9.0

### New

- **An agent of its own builds a new assembly.** After Claude has asked you, `live-cad:designer` does the work, and starts without your other tools and skills. The guides are read one topic at a time, several parts are saved in one step, and the tools answer in fewer words. This is meant to use fewer tokens. How many it saves has not been measured.
- **The whole project as one .zip.** A start page, the report, requirements, research, drawings with revisions, STEP, flat patterns, print files, parts and order lists, time and tokens, and a manifest with checksums and what changed since the last release. What is not right is listed in it as an open point.

### Better

- **A new look for the documents.** The report and the single documents are set on a warm paper color with heavy headlines, small spaced labels, thin rules, and one accent color, in fonts that come with the plugin, so they look the same on every computer.
- **Report.** Sizes and names in the parts tables no longer wrap where there is room, empty columns are left out, and requirements show their result as a label that also reads in gray print. New tokens and cache reads stand apart. Pictures are cropped to the model, their captions are centered, and local files are shown by name only.
- **Parts list as CSV.** One head row for each table and no empty cell, with the part number, make or buy, and mass. Sizes are exact: a part that is not a sheet or a tube was given up to some tenths of a mm too large. What is made comes before what is bought. The column `Make`, the quantity, is now `Quantity`, and the subtotals are gone.
- **requirements.md.** Claude writes it with a title, headings, and units such as `N·m`.

### Fixed

- **A project's tokens are its own.** Other work of the same conversation, and of one that waits while an agent builds, is no longer counted. What a long conversation held before the project is kept apart, and where the share cannot be told, the record says so.
- A lid no longer comes before the posts that it lies on, nor a shaft before the plate that it stands in.
- While saves keep coming, a copy of a part that is being made goes in on its own way, and no longer just appears at its place.
- A part no longer begins before the order of assembly is found because others are still being made. It had no way in then, and only faded in at its place.
- While parts are made, the view is framed once for the parts that come together, and no longer goes in and out between them.
- With "Studio" on, the floor in the window moves softly when parts arrive, and no longer jumps.
- The window keeps the drawing programs of highlights and see-through parts, so it no longer builds them again and again. For the example gearbox it built 7 instead of 25, and none the second time, on one test computer without a graphics card. The window stood still there as long as before, and a computer with a graphics card has not been measured.
- **Drawing sheets that are easier to read.** Every sheet of a set has one template, on A3 or ANSI B: the same frame, a column at the right for the isometric view, the table, the notes, and the title block, and the views on fixed points left of it. A long table goes on to a further sheet. The assembly's balloons stand close to their parts and point at a face that shows, and the parts list breaks a long material onto a second line and no longer cuts it.
- **Callouts.** A thread as deep as its through hole reads `THRU`. The same blind hole from both ends is said once. Keyways that are turned about their shaft get width, length, depth, and angle, and every other keyway of a shaft says its depth. A gear hub as large as the root or the tips is called a hub, and the gear says the width of its teeth without the hub. A `THRU` keyway of a bore stays on one line, and the gap before a depth symbol is gone.
- **Title block.** Values are set in one size, no cell stays empty, and a part with a revision shows it.

## 0.8.0

### New

- **Watch parts being made.** After each build, every new or changed part is made in front of you: the outline of its sketch, the blank it grows to, and then its features, one part after another. It is a playback of the operations that ran, a few seconds later: usually within about 10 seconds of the build. While saves keep coming, a part can be made up to about 30 seconds later, and a new one stands there as a faint see-through shape until then. A click or Escape shows everything at once, and "Show parts being made" in the menu turns it off. Right-click a part and choose "Show how it was made" to see it again, or end a video with it; for that the script runs once more. A part of a `@kept` function shows how it was made also in the builds that did not make it again. For a plate drawn as a sketch, the order is worked out from its shape and is not the script's.
- **Parts go in the way they are put together.** Screws go in tip first, and parts go onto a shaft from its free end, and nothing passes through what is already there. A part with no free way fades in at its place.
- **Parts that look like what they are.** Aluminum, steel, stainless, and black parts are told apart at a glance, metal catches the light, corners have a fine light edge, and black parts still read as round. "Colors" in the menu, the film dialog, and the film tool switches between the colors of the materials and one color for each sub-assembly.
- **Black socket head and set screws.** The library's socket head cap screws and set screws are black oxide, as they are sold, unless the script gives them a material or color.

## 0.7.0

### New

- **Says when a newer version is out.** The CAD panel has one line for it, with a button or the commands to update. It asks GitHub at most once a day, and an option turns it off.
- **Screwed joints.** The checks now look at every screw of `bd_warehouse`: whether it passes its holes, whether a tapped hole, a nut, or a heat-set insert holds it, and whether enough thread holds for the material. Screws in slots, modeled threads, and screws from STEP files, known by their names, are counted as not checked. A hole that gives under half a thread holds nothing. A tapped hole counts over its whole length, unless the model says how deep its thread is.
- **Open points of drawings.** An export of drawings and a report say what the sheets leave open or say against the model. Examples are a thread or a fit that does not match its hole, one number on two parts, or a thread without a depth. A missing general tolerance or material is named too, and what was not compared. A screw that holds in a hole whose thread is not named is among them. A fit such as `H7` is now printed on the designer's diameter.
- **Screw lengths and inch threads.** `screw_length` of `machining` gives the shortest standard length that holds, and `tapped` and `engagement` take inch sizes such as `#10-32` and `1/4-20`.
- **Gears and motor mounts.** A gear drawing states the pressure angle, the profile shift, and the tooth form of a gear of `gears`, and `bought` gives the sizes that a NEMA 17, 23, or 34 motor is mounted by.
- **Requirements that every build checks.** Claude can write a requirement into the model: a size, a gap to another part, a mass, or a number such as a gear ratio, also with the joints in a position that you name. Every build then says whether it is kept, broken, or not known. The Checks panel lists them first and shows the two parts and the position, and the report says which results were measured and which were written by hand.

### Motion

- `motor()` takes `limit=`, the largest torque where the current is limited, so the speed under load stays right.

### Fixed

- The edge lines no longer look stronger while the model moves than when it rests.
- In a video, the floor and its shadow move softly when a part comes under the model or goes, and no longer jump. A part that only got another place in the tree stays where it is instead of leaving and coming again.
- The shading where parts meet no longer goes off and on in a rhythm while Claude works. A moving picture has it too, and a message that changes nothing in the picture no longer draws it again.
- A flat plate with a bore that steps down more than once now gives a DXF.
- The `seconds` of a film are its whole length, with the motion at its end.
- A fit stays off a plain hole of the same size where `bore()` cut the seat.
- A flat export that a chamfer stops names the face, and measuring between toothed parts takes about half the time.
- A finding that is lit no longer puts its old view over a reset by Claude or over another window.
- Escape after a build no longer brings back a face or a joint position that the new build does not have.
- Show all removes colors that stayed after the window was loaded again.
- Live, after a look at an older build, no longer hides parts that nobody hid.
- A finding under In motion shows its worst position also while a simulation is on screen.
- Escape on a dialog no longer puts the section of one model on the next one.
- A joint played while a finding is lit keeps its position in a narrow window.
- A file that Claude wrote no longer shows as what the next build was for, nor as a caption in a film.
- A report made while the checks still run says so, and one during which a save failed is not written as if all were well.
- Access keys with a number in their name, and passwords with a suffix, no longer reach the model script.
- A tab picked while an older build is on screen no longer hides every part when you go back to Live.
- A nut on a rod thicker than its thread is an overlap.
- The shaft of a stepper motor on a joint of its own no longer overlaps the motor's body.
- A film whose encoder fails gives its reason also while a build loads, and one whose encoder stalls can be canceled, also at its last step.
- A finding that goes out when the checks end no longer flies the camera back after someone moved it.

## 0.6.0

### New

- **Drag a part that moves.** A part on a hinge or a slide follows the mouse in the view, stops at its limits, and takes along what hangs on it. Escape puts it back. A hinge without limits turns as far as you like. The right-click menu has "Turn or slide…" for the same by slider and number.
- **Cut where you point.** The section goes through the face, edge, or part that is selected, and through the center of a hole. While the Section dialog is open, an arrow in the view pulls the cut.
- **Loads from a simulation.** Claude can give a simulation a name, such as "Lift", and the strength study of a part then takes its loads from that run. They are the forces and moments in the joints of the part, and its own weight and acceleration, at the moment when they are largest. The Checks panel says when the run is out of date, such as after a part got heavier or a joint moved. The loads are in `NAME.loads.json` beside the model.
- **The model opened last.** When you come back to a conversation, the CAD panel offers the model that was opened last. Nothing runs until you click it.
- **An add-on for student competition robots.** [live-cad-robotics](https://github.com/XrxcGH/LiveCAD-Robotics) has motors, drive math, and season checks. It is a plugin of its own in the same marketplace, so Live CAD does not grow or slow down if you leave it out.

### Changed

- Claude saves after each part that it makes, and a complex part feature by feature, so that you can watch. When several made parts arrive at once, Live CAD tells Claude.
- The README says how to turn on automatic updates, and how to update by hand.
- Claude opens a new design without waiting for the first build, and reads only the pages it needs of a long PDF.
- `film` answers after a few seconds while the film goes on in the window.
- `report` waits for a film that is still being made, and says when it failed or is not done.
- A shell command that names a watched file and saves it answers with the build, as an edit does.
- A PDF export lists the titles of its sheets.
- A model script no longer sees environment variables of your session that are named like keys, tokens, or passwords, except those of `uv`.
- Claude knows how to estimate how warm a part gets, and what to ask of a part that is shaken.
- Claude keeps labels, materials, and studies outside `@kept` functions, so that changing one builds no shape again.

### Fixed

- The activity list says that Claude made a file or a film when Claude did. Before, it named you.
- A film no longer stops with "the page made no progress for 60 s" when the graphics chip is busy.
- A film whose video encoder fails says why. Before, it said after a minute that the page made no progress.
- Claude was told to use the forces in a joint for the parts on both sides of it. They are right for the part that the joint moves. The part that holds the joint gets the opposite, turned with the joint. When a strength study in your model has loads that were copied from a simulation, ask Claude to take them from a run with a name instead.
- An open surface, such as a face without a thickness, or a part that is no closed solid, stopped all checks when it touched another part. Now the checks go on, and the Checks panel, Claude, and the report name each part whose overlaps can be missed because of this.
- When a simulation cannot run because the surface of a part has a gap, the message names that part.
- Playing back earlier builds while a finding of the checks is lit no longer leaves its colors on the model.
- A model that imports from folders inside folders builds as fast as others. Before, the process that builds it ended after every build, and the next one could wait for a new process to start.
- Escape right after a click on a finding always puts the view back, also when a build takes out a part at that moment.
- In a narrow window, a finding that is lit gets its new color when its mass limit is kept or broken, also while the Checks panel is closed.
- A finding that is lit stays lit while a new build is checked, and goes out only when it is gone.
- A material that you set in the window is checked also when you open another model right after it.
- Checks start again when the process that they wait for has stopped, such as for want of memory. If it cannot start, they say why.
- When a mass limit is not known to be kept because of an open surface, the report counts that surface among the parts without a mass.
- Claude reads a mass limit in kg with three decimals, such as 12.345, and still sees the numbers when the name of the part is very long.
- A model that rests while you work on another one is still checked when its build used a lot of memory or left something running, and no longer holds on to memory after a failed build or when its window loads again, except where it has to measure what is selected.
- While an earlier build plays back, the part list no longer shows parts that the build took out.
- Bushings, keys, retaining rings, sprockets, O-rings, pipe flanges, and the rails and motors of `bd_warehouse` count as bought without a word in the script. Before, the cut list and the report had them as parts to make, and each got a drawing.
- A pin, a bushing, or another part without a thread that is too large for its hole, by more than a press fit, is now an overlap. Before, it passed as a screw in its thread when one of the two parts was bought or had a thread somewhere else. A bought screw from a file that is drawn without its thread is then an overlap too, until Claude names the thread on the drawing of the part with the hole. The finding says how.
- A retaining ring of `bd_warehouse` in the groove of its standard is no longer an overlap.
- An assembly that is there more than once has the same number, such as "Lift <1>", in the mass limits as in the tree.
- The report lists an assembly with a mass limit once, also when it is nested very deep.
- Long material names, such as "Alloy Steel 4140, Quenched and Tempered", are no longer cut in the title block of a drawing.
- The parts list of an assembly drawing no longer cuts its heading NAME to "N…" when the names are short and a material is long.
- A density or an infill that you set in the window now counts in the strength study too, at once, and the result says so. Before, the study kept the density of the script without a word, so a part under its own weight could pass that should have failed. For an infill, stiffness and strength are still those of the solid material, and the result says that as well.
- One file for each part no longer puts parts of the same shape with another number, material, or mass into one file. Before, two such parts gave one drawing with a wrong mass. The Export window gives parts with another number or material a DXF file of their own too.
- A label, material, mass limit, or anything else that a script sets on a builder, such as `p.label` after `with BuildPart() as p:`, is no longer lost.
- Words in the heads of the report's tables, such as "Number", no longer break in two.
- The Checks panel shows the numbers of parts that have the same name and are not copies, such as "TST-101 Bracket" and "TST-102 Bracket". Before, it counted them as "Bracket × 2". An overlap between several pairs now names its parts, up to 50 pairs, in the report too.
- The window is easier to read and to use with a screen reader: more contrast for the letters of the view cube and the axes, a name for the tabs, and "Collapse" on a row of the tree that is open.

## 0.5.0

### New

- **Mass limits.** A part or an assembly can have a mass limit in kg, such as `elevator.max_mass = 8.6`, and every build says at once whether it is kept. Claude and the Checks panel name each one that is over and by how much, and say when parts without a mass leave it open: the checks then read "Passed, 1 limit not checked", not "All checks passed". A material set in the window counts at once, and the assembly tree of the project report shows the limits.

### Changed

- A few part sheets come out at a smaller scale or on the next larger paper, because the title block is taller.

### Fixed

- After you set another material in the window, an old strength result no longer stands as passed, also when you worked on another model in between. The check says which material it was solved for and asks you to set the new one in the script.
- The title block of a drawing has taller rows. Before, letters such as g and y touched the line under them.
- The parts list of an assembly drawing writes out a long material when the names leave room for it.

### Known problem

- Since 0.2.0, the force and the moment that a simulation gives for a joint act on the part that the joint moves. A strength study of the part that holds the joint can have its load in the wrong direction. Claude's instructions now say so and how to turn the load, but nothing checks it. Check those studies by hand.

## 0.4.0

### New

- **Loads and masses that stand away from the part.** In a strength study, `force(faces, vector, at=)` takes the point where the force acts, such as the end of a bracket that is not modeled, and `carried(faces, kg, at=)` the center of the mass, such as a motor in front of its mounting face. Stress, bending, buckling, and the natural frequency then count that distance.

### Changed

- **Shorter answers.** The list of parts names each assembly once, and a build error shows its message once, so Claude reads less.
- **Thicker wood on a router.** A routed part of wood may be up to 1 in thick. The limit for metal plate stays 1/2 in, and `shop.json` still wins over both.

### Fixed

- Changing the view with a setting that does not exist now says so. Before, the answer was that the view had changed.

## 0.3.0

### New

- **Buckling in every strength study.** The factor by which the loads would have to grow until the part buckles. A study fails when it is under the safety factor, so a part that passed before can fail now.
- **Lowest natural frequency.** Of the part as it is held, with what it carries, such as a motor, given as `carried(faces, kg)`. `above=` makes the study fail when it is lower.
- **An order list.** A bought part can say its vendor, part number, price of a pack, and link. The cut list (`.csv`) and the project report list what to order by vendor, with the packs you need and a subtotal, and name the bought parts that have no vendor yet. Material cut from a length is counted as the lengths to buy, for a made part too, and `supplies.json` beside the model adds what is not drawn, such as glue or wire.

### Better

- The assembly drawing says how many wires it leaves out, and that they are in the cut list.
- **Research for large designs.** Claude sends as many researchers as the design needs, each with its own topic, and has the numbers that a whole machine rests on read a second time before it builds on them.

## 0.2.0

This version takes Live CAD from a window that shows a model to one that also checks it, moves it, and hands it over.

### New

- **Checks after every build.** The Checks panel lists parts that cut into each other or touch nothing, what a shop could not make, what collides when a joint moves, and the stress in parts with a strength study. Select a finding to see its faces.
- **Parts that can be made.** Modules for bent sheet metal, plates, tubes, gears, milled, turned, and printed parts, joints, wiring, strength, and lightening. A part says how it is made, also when it is turned and then milled.
- **Gears that can be cut.** Spur, helical, ring, and rack, with the tooth form a hob leaves, the center distance of a pair, and its contact ratio. The checks look for undercut teeth and for room where the cutter runs out.
- **Standard bearings and rings.** Ball bearings up to a 50 mm bore, retaining rings with their grooves, and dowel pins, in sizes checked against makers' tables.
- **Bought parts from McMaster-Carr by default.** Claude takes hardware and stock from there unless you name another supplier, and puts the catalog number in the part's name. It asks before it downloads a CAD file.
- **Joints.** Hinges, slides, and gears or belts that follow them, each with a slider in the Motion panel.
- **Simulation by real physics.** Motors from their data sheets, gears, friction, loads, contact, and your own control code. A run plays in the window and can end a video.
- **Engineering drawings as PDF.** The assembly with balloons and a parts list, and a dimensioned sheet for each part that is made. A gear's sheet states its teeth, module, and helix.
- **Sheet layouts.** All flat parts laid out on stock sheets, as one DXF for each sheet.
- **A project report as PDF.** A business summary and a technical binder: the request, each requirement and its source, the parts, the checks, the drawings, the time, and the tokens.
- **Questions first.** Claude asks everything that decides the design at the start, and looks up the rest in official sources.
- **Video cameras.** Turn around the model, follow the parts being added, zoom out as it grows, stand still, or turn as the window did.

### Better

- Each model has its own window and its own history.
- A part keeps its shape until its own source changes, so edits of a large model are faster.
- With one file for each part, printed parts are exported as STL and 3MF with their best side up, on the bed.
- The overlap and motion checks take less time on large machines and on gears.
- A wrong material name is answered with the names that fit.
- A long name in the parts list no longer hides how many there are.
- **Clear history** also deletes the shapes, drawings, and results that were kept for speed.
- A job that needs too much memory stops and says so.

### Not tested

- The drawings, flat patterns, and sheet layouts have not been used in a real shop or a CAM program. Check them before you cut.
- The limits for cutting gears, such as the size of the hob, are usual values and not those of your shop. Set yours in `shop.json`.
- The strength results are compared with formulas, not with parts that were loaded until they failed.
- The simulation does not run on Macs with an Intel processor, and strength studies do not run on Linux with an ARM processor.

## 0.1.0

The first version: the live window, materials and colors, exact measuring, notes, playback, video, and export.
