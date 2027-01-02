# Live CAD for Claude Code

Watch Claude design a part or a whole machine, live, in a 3D window beside the chat. You see each part being made and what changed. You can turn it, measure it, and point at what is wrong.

![The live window with the example gearbox: its parts on the left, the 3D view in the middle, and the checks on the right](docs/pictures/window.png)

> **Early version.** Of the [roadmap](docs/roadmap.md), the live view, joints, the checks, lightening, drawings, and the simulation of machines are here, all of them new. Expect rough edges.

## What it does

- **Shows every edit.** The model is a [build123d](https://build123d.readthedocs.io/) script. Each time it is saved, the window rebuilds it. If a build fails, the window says so with the line, and keeps the last version that worked.
- **One view for both of you.** Either can orbit, zoom, hide, section, explode, or select. When you click a face and write "make this thicker", Claude knows which face. A cut goes through what you selected, and an arrow in the view pulls it along.
- **Gives every model its own window.** A new design opens an empty window at once, with its own history, and fills up as Claude works. Several can be open side by side.
- **Shows what changed.** Fade between the last version and the new one, with the change in volume.
- **Remembers how it got there.** The activity list says what Claude is doing, and you can play back every build. Save that as a video, in real time or as a timelapse of up to an hour.
- **Measures the real geometry.** Exact distances, angles, diameters, areas, and volumes, not estimates from the picture.
- **Knows what parts are made of.** Give a part one of 95 materials or your own density, and read its mass and center of mass. Set a mass limit for a part or an assembly, and every build says whether it is kept. A part takes the real color of its material until you choose another, also for single faces.
- **Asks first, and never guesses.** Claude puts all its questions to you at the start, looks up the rest in official sources, and writes down where each number comes from. Then it can work to the end without you.
- **Works with small agents.** After the questions, an agent with only the tools it needs, `live-cad:designer`, builds an assembly, and `live-cad:researcher` agents look facts up.
- **Builds parts that can be made.** Bent sheet metal with its flat pattern, plates, tubes, milled, turned, and printed parts, wires with real bends, and standard hardware.
- **Checks each build by itself**: parts that cut into each other or hang loose, and holes and walls that a shop cannot make. The stress in the parts that carry the load shows as colors on the model.
- **Moves.** Hinges, slides, and gears that follow each other. Drag a part and its joint follows your hand, up to its limits, or use the slider for the joint. Claude sees what collides on the way.
- **Runs by real physics.** Motors with their real torque and speed lift the real masses, loose parts fall and get gripped, and your own control code can drive. The run plays in the window, and Claude reads the loads and how hard each motor works.
- **Takes weight out.** Ribs and pockets sized by their loads, for plates, tubes, and machined or printed parts.
- **Writes the project report.** One PDF with a business summary and a technical binder. It has what you asked for, each requirement and its source, and the parts to make and buy. The checks follow, with the time and tokens it took.
- **Takes notes.** Pin a note to a face, and Claude reads it and marks it done.
- **Lets you try a move.** With the Move tool, drag a part to where you want it, then ask Claude to put it in the script.
- **Opens STEP and BREP files** from other CAD programs, and exports STEP, STL, 3MF, GLB, and BREP, as one file or one for each different part. With one file for each part, printed parts go out as STL and 3MF with their best side up. Flat patterns go out as DXF, one by one or laid out on stock sheets, and the cut list as CSV.
- **Lists what to order.** Say where a bought part comes from, and the cut list and the report group the parts by vendor, with packs, prices, and subtotals.
- **Draws engineering drawings** as PDF: the assembly with balloons and a parts list, and a dimensioned sheet for each part that is made. Each sheet has views, hole callouts, bends, fits, and a title block.
- **Lets Claude work at its own speed.** Claude asks the exact shapes by code instead of looking at pictures, and each edit it makes answers with the build result.

A drawing as it comes out, of the example gearbox:

![The assembly drawing of the example gearbox: a view with numbered balloons, front and side views with sizes, the parts list, and the title block](docs/pictures/drawing.png)

## Install

You need [Claude Code](https://code.claude.com/docs) and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv fetches Python and the CAD kernel by itself.

In the desktop app: select **+** next to the prompt box, then **Plugins**, then **Add marketplace**. Enter `XrxcGH/LiveCAD`, then add the plugin.

In a terminal:

```
claude plugin install live-cad --marketplace XrxcGH/LiveCAD
```

The first model takes a few minutes, because the CAD kernel is a large download. After that a small part rebuilds in a second or two.

### Updates

**Updates can come by themselves** once you turn them on: start `claude` in a terminal, enter `/plugin`, open the **Marketplaces** tab, select **livecad**, and turn on auto-update. In a terminal session, Claude Code then looks for a new version up to ten minutes after your first message, and the next session uses it. For the desktop app, quit and reopen it after you turn this on. We have not tested automatic updates ourselves.

**If you still have an old version,** run both commands in a terminal, then start a new session:

```
claude plugin marketplace update livecad
claude plugin update live-cad@livecad
```

The CAD panel says when a newer version is out. For this it asks GitHub for the latest release of `XrxcGH/LiveCAD`, at most once a day over all sessions. The request names only Live CAD: nothing about you, your work, or the model is sent, though GitHub sees your network address as with any visit. Where the installed copy can run the two commands itself, the line has an **Update** button. To turn the notice off and make no request, turn off **Say when a newer version is out** in the plugin's options.

### Add-on

Teams that build student competition robots can add [live-cad-robotics](https://github.com/XrxcGH/LiveCAD-Robotics) from the same marketplace: motors, drive math, and season checks. Nobody else downloads or loads any of it.

## Use it

Ask for a part: "Make a wall bracket for a 40 mm pipe, and show me as you go." Or open a file yourself:

```
/cad bracket.py
```

`/cad` alone opens the CAD panel, with the build state, activity, and notes. The 3D view opens in the desktop app's Browser pane. In a terminal, Claude gives you the address to open in your own browser.

The mouse works like Onshape at first. Choose Fusion or SolidWorks in the view's settings. On a trackpad, drag empty space to orbit.

## Safety

- **Opening a script runs it**, with your permissions, and saving it, or a local module that it imports, runs it again. Open only scripts that you or Claude wrote, or that you have read. STEP and BREP files do not run code.
- **Claude checks a model by code**: its `run` and `simulate` tools run Python that Claude writes, with your permissions, whatever kind of file is open. Whether Claude Code asks you first depends on your permission mode.
- What you or Claude set in the window, such as a color or a material, is saved in `NAME.look.json` beside the model. The loads of a simulation with a name are saved in `NAME.loads.json` there.
- The window is served on your own computer only (`127.0.0.1`), and each request needs a random key. Nothing is uploaded, and there is no usage tracking.
- The build history stays on your computer, in the plugin's data folder, up to 1 GB for each model. The finished shapes of its parts are beside it, up to 2 GB, so that an edit does not make them again. **Clear history** in the window deletes both. When two sessions open the same model at the same time, only the first keeps its history.
- For the report, the plugin keeps a record beside that history. It holds your requests that worked on the model, your answers to Claude's questions, and the pages and files that Claude opened for it. It also holds the time and tokens. **Clear history** deletes it too.
- On the first run, uv downloads its own build of Python from Astral, and the packages that [the worker](server/worker.py) lists from PyPI, in the versions that its lock file names. The first strength study, simulation, drawing, and report download their own packages in the same way. They are listed in [strength.py](server/strength.py), [physics.py](server/physics.py), [drawing.py](server/drawing.py), and [report.py](server/report.py).

## How it works

A small server watches the file and keeps the shared state. Worker processes stay warm to build the model. The page draws it. The plugin gives Claude thirteen tools: `open`, `view`, `inspect`, `run`, `check`, `simulate`, `look`, `export`, `film`, `report`, `release`, `note`, and `screenshot`. [The protocol](docs/protocol.md) describes how they talk.

To check a change:

```
claude plugin validate .
claude plugin test .
uv run --no-project --python ">=3.12,<3.15" server/test_server.py
uv run --no-project --python ">=3.12,<3.15" server/test_checks.py
```

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for the software that comes with the plugin.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/maker-mark-on-dark.svg"><img src="docs/assets/maker-mark-on-light.svg" width="20" height="20" alt="" align="top"></picture> Made by Eric Dean</p>
