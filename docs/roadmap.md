# Roadmap

The goal: you watch Claude design a whole machine from nothing, such as a gearbox, a production fixture, or an aircraft bracket. You see each part being made, each test being run, and each part getting better, and you can step in at any point.

It is a general CAD tool. It knows geometry, materials, standard hardware, and how things are made. The rules of one field, client, or competition are not built in: they come from you, in the chat or in a document you give it (stage 3).

Each stage works by itself. Stage 1 is built, and most of the others.

## 1. Live view

The shared 3D window, with failed builds shown in place, compare, exact measuring, materials and colors, notes, preview moves, activity, playback of every build as a video, and export to STEP, STL, 3MF, and GLB. Claude works on the exact shapes by code.

## 2. Whole machines

- A project of many files. Each part is kept until its own source changes, so editing one plate does not rebuild the machine.
- Joints with limits, gears, racks, belts, and screws, which you can move with a slider or by dragging a part (built).
- Standard screws, nuts, washers, bearings, and inserts by size, with matching holes.
- Belts and chains that exist: whole teeth, the right distance between the shafts, and pulleys in one plane.
- Bought parts with the mass the maker gives.
- The steps inside a part, so you can watch a plate go from sketch to finished part.
- Sliders for the named sizes of a script, and saved sets of values, each with its own files. One question to Claude compares many values.
- Several concepts of a design side by side, before the details.
- The reason for each part, shown on the part.

## 3. Checks

- Strength: static stress and deflection, shown as colors on the model, with linear buckling and the lowest natural frequency (built).
- Fit: parts that overlap or are too close, and tolerance stacks.
- Screwed joints: holes that miss each other, screws that reach no thread or hold too little of it, and the next standard length that fits (built for `bd_warehouse` screws and round holes).
- Motion of several joints at once, and space that has to stay free.
- Fits from your own machine: print or cut one test piece, measure it, and every fit uses what you measured.
- Making it: rules for 3D printing, machining, laser cutting, and bending. Selecting a finding lights up its faces and says how to fix it. These run on your computer.
- Hardware: tap drill and thread engagement, clearance and counterbore sizes, heat-set and pressed-in inserts, with sizes from [bd_warehouse](https://github.com/gumyr/bd_warehouse).
- Your shop's own limits, such as its tools, sheet sizes, and minimum flanges.
- An outside service only when you name one, such as the [Fabworks MCP server](https://www.fabworks.com/resources/developers/mcp) with your own account. Claude asks before each upload, and never orders or pays.
- Your requirements, typed in the chat or read from a document, such as a specification, a standard, or a rule book. Claude lists each with its source and page, and you confirm the list. Those that can be measured are checked after every build: a size, a clearance, a mass, and a number that the script computes are there, an allowed material is still to come. The rest stay on the list for you to judge.
- Color maps of wall thickness, overhang, and draft.

## 4. Lightening

Takes material away where the stress study shows it does little, and puts it where it is needed. It starts from a passing strength study (stage 3).

You give the loads, the faces to leave alone, how the part is made, the safety factor, and how far it may bend. Then each round:

1. Solves the stress study and finds which material carries the load.
2. Cuts features that suit the process:
   - **Plates**: triangular or isogrid pockets, or load-following trusses, with ribs sized by the stress and solid pads around holes.
   - **Tubes**: truss cutouts on each wall, clear of joints and bolts.
   - **Machined parts**: pockets and thinner walls that the chosen 3, 4, or 5 axes and tools can reach, with corner radii the tool can cut.
   - **Printed parts**: hollows, ribs, and gussets that print without support inside, or denser infill only where the load runs.
3. Solves again, and keeps the change only if the part still passes. Thin ribs are checked for buckling too.

The cuts are ordinary features in the script, with named sizes, so you can edit them or take them out. The window shows each round beside the last, with the mass saved and the lowest safety factor.

It covers only the loads you give it. Fatigue, impact, and vibration need a margin or a test.

## 5. Drawings and pictures

- Dimensioned drawings made from the model, with views, sections, hole callouts, tolerances, balloons, a parts list, and a title block, as PDF (built).
- Rendered pictures with real materials and light, and the same look for films.
- Nothing missing and nothing that disagrees: a list for each part of what its drawing does not say, and of callouts that do not match the hole (built for threads, fits, part numbers, general tolerance, and material).
- One release: a folder with every file of the same revision, and a list of the parts that changed since the last one.
- Assembly in steps, each with a picture and its parts.
- An order list that leaves out what you already have.

## 6. Simulation

- Physics with MuJoCo: motors with their real torque and speed, gears, friction, loads, gravity, contact, and loose parts. Each run plays in the window and can end a film (built).
- Your own control code driving the motors in the simulation (built).
- Vibration and heat. The strength study already gives the lowest natural frequency, not the response to shaking.
- Loads from a simulation in a stress study, taken by the name of the run (built). For lightening, Claude still copies them by hand.
