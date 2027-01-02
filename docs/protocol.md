# Protocol

Three pieces share one view of the model:

- **Server** (`server/server.py`, standard library only): holds the state, watches the source file, runs builds, serves the page.
- **Worker** (`server/worker.py`, build123d): runs the script or reads the STEP file, writes meshes and measurements, and answers questions about the shapes. See Speed.
- **Page** (`server/page/`, three.js): draws the state and sends back what the person does.

The plugin (`hooks/register.tsx`) talks to the server over the same HTTP API as the page. Claude works through that API with code and text. It never has to click in the page or look at a picture to know what the model is.

Units are millimeters, degrees, mm³, and mm². Z is up.

**Contents:** [Access](#access), [References](#references), [State](#state), [Requests](#requests), [Build files](#build-files), [Scripts](#scripts)

## Access

The server listens on `127.0.0.1` only, on `--port` or a free port; when the port given stays taken for 5 s, it takes a free one and makes a new random token, because an open page would still send the old one to the old port. It prints one JSON line on stdout when it is ready: `{"url": "http://127.0.0.1:PORT/?t=TOKEN", "port": PORT, "token": "TOKEN"}`.

- The token comes from the environment variable `LIVE_CAD_TOKEN`, or is random. It is not taken from the command line, which other users of the machine can read. Model scripts get neither it nor any other variable whose name looks like a key, token, or password, except those of `uv`.
- Every `/api/` request needs it, as an `X-Token` header or a `t` query value. Otherwise: 403.
- A request whose `Host` is not `127.0.0.1:PORT` or `localhost:PORT` gets 403.
- `/` and `/static/` need no token. They hold no private data.
- Every answer carries a content security policy that allows only the server's own files, `X-Content-Type-Options: nosniff`, and `Referrer-Policy: no-referrer`.
- With `--parent-stdin`, the server exits when its standard input closes, and takes its worker with it.

## References

| Ref | Means |
| --- | --- |
| `bracket/post` | A part: the labels from the root to the part, joined by `/`. A repeated label gets `~2`, `~3`. |
| `bracket/post#face12` | Face 12 of that part, counted from 1 in OpenCascade order |
| `bracket/post#edge7` | Edge 7 of that part, counted the same way |

## State

`GET /api/state` answers it. `GET /api/events` is a server-sent event stream that sends it as event `state` on connect and after each change, at most 30 times a second.

```jsonc
{
  "rev": 41,                       // goes up by one on every change
  "pages": 1,                      // open pages
  "model": { "path": "C:/work/bracket.py", "name": "bracket.py", "files": ["C:/work/bracket.py", "C:/work/sizes.py"] },   // files: what is watched; a new project also has its "title"; or null
  "build": {
    "status": "ok",                // idle | setup | building | ok | error | new (a script with an empty `result`)
    "id": 7,                       // the build this status is about
    "seconds": 1.8,
    "progress": null,              // or { "done": 12, "total": 40, "label": "side plate" } while building
    "log": "text the script printed, last 4000 characters",
    "error": null,                 // or { "message", "file", "line", "traceback" }
    "shown": 6,                    // last good build, the one to draw; null before the first
    "previous": 5,                 // the good build before it, for compare; or null
    "summary": { "parts": 2, "volume": 21000.0, "area": 9000.0, "bbox": [[x,y,z],[x,y,z]], "warnings": ["post is not a valid solid"] },   // with requirements and dropped, see Requirements
    "change": { "volume": -120.0, "added": [], "removed": [], "changed": ["bracket/post"], "renamed": [] },  // against previous; or null. renamed: names that now stand for another part
    "at_once": 0                   // made parts with a number that the build before did not have; 0 for the first build of a file that had parts
  },
  "view": {
    "camera": { "position": [x,y,z], "target": [x,y,z], "up": [x,y,z], "height": 120, "projection": "orthographic" },  // or null
    "goto": null,                  // see Moving the camera
    "hidden": [], "ghost": [],     // part refs; ghost draws see-through
    "highlight": {},               // ref -> CSS color
    "selection": [],               // refs, oldest first
    "section": null,               // or { "axis": "x"|"y"|"z", "offset": 12.5, "flip": false }
    "explode": 0,                  // 0 to 1
    "mode": "shaded",              // shaded | plain (no edges) | wireframe | xray
    "stress": null,                // or the ref of a part to draw in the colors of its stress study
    "by": "claude",                // who sent the last change: claude, person, or a page's own id
    "compare": 0,                  // 0: only the new model, 1: only the previous one
    "moves": {},                   // part ref -> { "position": [dx,dy,dz], "rotation": [rx,ry,rz] }
    "pose": { "Shoulder": 35 }     // joint -> degrees or mm, see Joints; one that is left out is at 0
  },
  "look": {                        // set in the window; wins over the script
    "bracket/post": { "material": "petg", "density": null, "color": "#e8a33d", "opacity": 1 },
    "bracket/post#face2": { "color": "#d33" }
  },
  "mass": { "total": 58.2, "center": [x,y,z], "missing": ["bracket/screw"], "surfaces": [],     // grams, moves and pose ignored; null without a model
            "limits": [ { "ref": "bracket", "mass": 58.2, "max": 50, "missing": 1 } ] },   // see Mass limits
  "checks": null,                  // or what was found in the shown build, see Checks
  "measure": null,                 // or the last answer of /api/measure
  "notes": [ { "id": 3, "ref": "bracket/post#face2", "point": [x,y,z], "text": "too thin", "by": "person", "done": false } ],
  "release": null,                 // or { "running", "release": "B", "done", "total", "error", "path" } of the last release
  "film": null,                    // or { "id", "path", "done": 0.4, "error": null } while one is made and until the next
  "simulation": null,              // or the last one, see Simulation
  "steps": null,                   // or { "build": 6, "running": true, "made": 0, "left": 0, "error": null }, see Steps
  "tracing": null,                 // or { "build": 6, "parts": { REF: MESH }, "ready": [MESH], "running": true }, see Steps
  "activity": [                    // what happened, oldest first, the last 200
    { "id": 12, "time": 1790000000.0, "kind": "build", "by": "server", "text": "Changed Post", "detail": "Changed: BRK-102 Post\nVolume: -120 mm³", "refs": ["bracket/post"], "ok": true, "build": 7 } ]
}
```

`height` is the height of the view in mm at the target, so zoom means the same in both projections.

A move is a preview: the source does not change. `rotation` is intrinsic X-Y-Z about the part's own bounding-box center, then `position` is added. When a rebuild changes a part's own bounding box, the server drops that part's move, because the source now holds it.

Refs to parts that a new build no longer has are dropped from `hidden`, `ghost`, `highlight`, `selection` and `moves`. Face and edge refs are dropped from `selection` and `highlight` when their part changed. Notes stay.

## Requests

All bodies and answers are JSON unless said otherwise. A bad request answers 400 with `{ "error": "what is wrong" }`.

| Request | Body | Answer |
| --- | --- | --- |
| `GET /api/state?wait=60` | | The state, after waiting up to `wait` seconds for a running build to end. With a wait above 0, the watched files are looked at first, so that a save just made is built before the answer. |
| `POST /api/open` | `{ "path": "...", "wait": 60 }` | Opens a `.py`, `.step`, `.stp` or `.brep` file, builds it and watches it. Waits up to `wait` seconds for the build to end, then answers the state. |
| `POST /api/saved` | `{ "path": "...", "wait": 20 }` | Says that a file was just saved. When it is watched, builds at once instead of waiting for the watcher, then answers the state. Otherwise answers `null`. |
| `POST /api/rest` | `{}` | Stops the idle workers, because the work went on in another model. A build under way is still made and checked, and then its workers go too. The next job starts one again, except the list of materials, which a window asks for by itself: its worker goes as soon as it has answered. |
| `POST /api/rebuild` | `{ "wait": 60 }` | Builds again in a new process, then answers the state. |
| `POST /api/check` | `{ "wait": 60 }` | Waits up to `wait` seconds for the checks of the newest build, then answers the state. |
| `POST /api/run` | `{ "code": "...", "timeout": 30 }` | Runs Python on the shown shapes, see Asking by code. |
| `POST /api/simulate` | `{ "code": "...", "seconds": 3, "name"?: "Lift", "wait": 60 }` | Runs the shown build by real physics, then answers the state, see Simulation. It takes the place of one that still runs. With `name`, its loads are kept beside the script. |
| `GET /api/simulation?id=ID` | | How everything moved, see Simulation. |
| `POST /api/release` | `{ "wait"?, "by"?, ... }` | Writes one `.zip` with the whole project, see Release. |
| `POST /api/export` | `{ "path", "refs"?, "each"?, "format"?, "sheets"?, "overwrite"? }` | Writes a file, see Exporting. |
| `GET /api/export?format=step&ref=..` | | The same as a download. `ref` may repeat; none means everything. With `each=1`, one `.zip` with a file per different part, named as `each` names them, and with `sheets=1` as well, a file per stock sheet. The header `X-Left` names what a file lacks. |
| `POST /api/activity` | `{ "text", "kind"?, "refs"?, "ok"?, "by"? }` | Adds a line to the activity, answers it. |
| `GET /api/history` | | What playback and films need, see History. |
| `POST /api/history/clear` | `{}` | Deletes every kept build but `shown` and `previous`, the recorded activity and view changes, the project record, and what was kept for speed: shapes, drawing sheets, and results that are not shown. |
| `POST /api/film` | See Films | Starts a film, answers the state. |
| `POST /api/film/cancel` | `{}` | Stops it and deletes the unfinished file. |
| `POST /api/view` | Any keys of `view`; optional `"by"` | Replaces those keys. An unknown key or a wrong type changes nothing and answers 400. So does, with `by` `claude`, a ref in `selection` or `highlight` that is no part and no face or edge that a part has, one in `moves` that is no whole part, or one in `hidden`, `ghost`, or `goto.fit` that is neither a part nor a group (`goto.fit` also takes faces and edges); a group there stands for its parts. Answers the state. |
| `POST /api/measure` | `{ "a": ref, "b": ref }`, `b` optional | See Measuring. |
| `POST /api/notes` | `{ "text", "ref"?, "point"?, "by"? }` | Adds a note, answers it. |
| `POST /api/notes/done` | `{ "id": 3 }` | Marks it done, answers it. |
| `POST /api/look` | `{ "refs": [..], "material"?, "density"?, "color"?, "opacity"? }` | Changes the look of parts or faces, see Materials and colors. Answers the state. |
| `GET /api/materials` | | `[ { "name", "title", "group", "density", "color" } ]`, sorted by group and title. |
| `GET /api/diff.json?b=6` | | What build 6 added and removed, see Compare. |
| `POST /api/shot` | `{ "width": 1200, "height": 800, "scene"?, "path"?, "overwrite"? }` | Asks the newest page for a picture, answers `{ "png": "base64" }`, or `{ "path", "size" }` when it is written to a `.png`. 409 when no page is open, 504 after 10 s without an answer. |
| `POST /api/record` | `{ "entries": [...] }` | Adds to the project record, see Report. |
| `POST /api/report` | See Report | Writes the project report, answers `{ "path", "pages", "missing": [...], "undrawn": [...], "film", "checking" }`: sections with nothing to say, and what the drawings lack. `checking` says that checks still run, so the report does not have their results. It first waits up to 180 s for a film that is being made, which the report then lists, and then up to 60 s for a build and its checks. `film` is `null`, the last film's error, or `"still running"`. |
| `GET /api/model.json?b=6` | | The build's parts, see Build files. 404 when it is gone. |
| `POST /api/steps` | `{}` | Starts the job that finds how the parts of the shown build were made, and answers the state at once, see Steps. 400 without a build of a script, 409 while one runs. |
| `GET /api/steps?b=6` | | `{ MESH: [ { "mesh", "matrix" } ] }` for the parts of build 6 that have steps, see Steps. Steps are found only for the build that is shown; an earlier one has those found until then. 404 when the build is gone. |
| `GET /api/field?key=KEY` | | A stress result, see Checks. |
| `GET /api/mesh/HASH` | | One mesh, see Build files. It never changes. |

The server keeps every build, so that the page can play back how the model came to be. Builds share meshes, so an old one costs little.

### Speed

- One warm worker always waits. A build, a measurement, a question, or an export takes an idle worker, the last used first. When none is left idle, the server starts another in the background, once the first one is ready. At most two measurements, questions, or exports run at a time; the rest wait their turn, and a build never waits.
- A worker goes back to idle after its job. It first forgets the modules it loaded from the person's folders and undoes what a script commonly leaves behind. It is replaced after a crash, a timeout, a thread left running, 100 builds, or 1.5 GB. A worker that passes 4 GB during a job is stopped, and the job fails with a message that says so. The variable `LIVE_CAD_MEMORY` sets another number of GB. One over 1 GB is also stopped when the whole computer has less than 0.5 GB left.
- A worker runs with the versions in `server/worker.py.lock`, and no other.
- A save during a build stops that build and starts the new one.
- A mesh is named by a hash of its exact shape, without its place. A shape that was meshed before, in this build or an earlier one, is not meshed again. Copies of a screw are one mesh.
- On an edit of one part, the page fetches that part's mesh and nothing else.

### Asking by code

`/api/run` gives Claude the exact shapes, so one request can answer what would take many clicks. The code runs with these names:

| Name | Is |
| --- | --- |
| `parts` | ref to build123d shape, in its place. Loaded when used. |
| `info` | ref to the entry of `model.json` joined with that of its mesh |
| `pose({joint: value})`, `joints` | How the model stands from there on, for all that is above and below; and what joints there are |
| `measure(a, b=None)` | The answer of Measuring, without the lists of faces and edges, which are in `info` |
| `view(**keys)`, `look(refs, **keys)` | What `/api/view` and `/api/look` do, applied when the code ends without an error |
| everything in `build123d` | |

It answers `{ "output": "what it printed, at most 8,000 characters", "error": null, "seconds": 0.1 }`. Of more output, the middle is left out, and a note says so. `error` is null or a string. When another build is shown by the time the code ends, changes that name a face or edge are not applied, because it may be numbered differently, and `error` says to run it again. A last line that is an expression is printed. Changing a shape there changes nothing in the model.

### Joints

A script gives a part or a labeled Compound a joint with `library/motion.py`; everything in it moves along. How the model is built is 0 on every joint. `model.json` lists them, and names the one that moves each part:

```jsonc
"joints": [ { "name": "Elbow", "kind": "hinge", "ref": "lamp/lower/upper", "point": [0,0,198], "direction": [0,1,0],   // in place
              "limits": [-150, 150],       // degrees, or mm for a "slide"; null without
              "on": "Shoulder",            // the joint that carries it, or null
              "follows": null } ]          // or [joint, ratio]: its value is the ratio times the value of that one
```

A part of joint J goes to M(J) times its place as built, where M(J) is M of the joint that carries J, times the turn about its axis or the slide along it, both as built. `server/cad_motion.py` and `server/page/joints.js` hold this. `view.pose` moves the joints that follow none, within their limits; anything else is refused. After a rebuild it keeps the values that still fit. Measuring, exports, and the mass are of the model as built.

After the other checks, each joint goes through its limits while the others stay at 0, a hinge without limits once around, and a slide without limits not at all. `motion` tells where two parts then cut into each other that do not as built. Steps are as small as the parts are close: at least one for each millimeter of motion where they touch, up to 120 for a pair.

### Mass limits

A script gives a part or a labeled Compound a mass limit in kg, `elevator.max_mass = 8.6`; everything in it counts, a bought unit whole. It goes on last: a boolean makes a new shape without it. A limit that is not a finite number above 0 fails the build. `model.json` lists them as `"limits": [ { "ref": "crane/elevator", "max": 8600 } ]`, `max` in grams, and each part that counts has `"limits": [0]`, indexes into that list; a part in none has no such key, and a build of an older version has no list.

The state's `mass.limits` has each with its `mass` in grams, weighed with the materials and densities that the window has, and `missing`, the number of its parts without a mass: for want of a density, which `mass.missing` names, or of a volume, as an open surface, which `mass.surfaces` names. A drawn line or point weighs nothing and does not count. A limit is over when `mass` is above `max` (both are rounded to a microgram). One that is not over while parts are missing is not known to be kept: checks with no finding then read "Passed, 1 limit not checked", and not in green, as with `unclosed` of the checks. Each one over counts as a thing to look at, as a finding of a check does.

### Requirements

A script says with `require` of `library/` what a part or a labeled Compound has to keep: a size, a gap, a mass, or a number that it computes. They hang on the shape as `_required`, so copies, kept parts, and sub-assemblies in other files bring theirs, and a boolean, a fillet, or a mirror makes a shape without them. One whose name then is on no part that is shown is listed as not known, with an empty `ref` and no `refs`.

A mass with a name is the mass limit of its part, with `"name"` in `limits` of `model.json` and in the state's `mass.limits`. The worker measures the others at the end of the build, in the pose that each one names, and writes them into the summary. A script without any has no such key, and nothing is measured:

`"requirements": [ { "name": "Clear of the frame", "ref": "crane/boom", "ok": false, "text": "4.99 mm between tip and post, at least 5", "refs": ["crane/boom/tip", "crane/frame/post"], "pose": { "Luff": 90 } } ]`

`ok` is `null` when it is not known whether it is kept. It is so when the limit is within what a mesh can be off and the exact shapes cannot tell either, when a joint or a part of that name is not there, when two different requirements have one name (two mass limits with one name are each judged by their own limit), when a number is not finite, and when the 3 seconds for all of them are over. `text` then says why. It never fails a build. Distances are measured on the meshes, and on the exact shapes where those leave it open, unless too many of their faces are close to each other. They are kept for the next builds.

A joint's name in `pose` means the closest joint of that name in the tree, so each copy of an arm is measured with its own shoulder moved. A name with a number is that one joint, and the other names are still the closest. `pose` in the summary has the names that the model gives them. A size, or a gap with `to`, is not known when a name in its pose moves no part of what is measured, as when a cut dropped the joint and the name now means another's.

A gap without `to` is between each part inside and each part outside, except the pairs that touch as built (within 0.05 mm), which hold it. Such a pair is broken when the two cut into each other in the pose, by more than their meshes can be off, and not known when they do so as built too and the pose makes it more.

`"dropped": ["Clear of the frame", "Mass (left on 1 of 2 parts)"]` in the summary names those that the build before had, or had on more parts. The activity line of the build says it too. A broken one counts as a thing to look at. With one that is not known, checks with no finding read "Passed, 1 not known", and not in green.

### Checks

After every build the server checks it in the background, in slices of about 3 seconds in a warm worker that no build needs. A newer build ends the check. What was looked at once is kept in `checks.json` in the data folder, so the next check looks only at what changed.

```jsonc
"checks": {
  "build": 7, "running": false, "seconds": 8.2, "error": null,
  "progress": null,                // or { "done": 40, "total": 200, "label": "Fit and making" }
  "overlaps": [ { "a": ref, "b": ref, "pairs": [[ref, ref]], "count": 4, "volume": 35.2, "depth": 0.8, "center": [x,y,z],
                  "kind": "overlap",       // or "fit": it overlaps on purpose, as a thread of a screw or nut, a press fit
                                           // of at most 0.1% of the diameter plus 0.03 mm, or wires in one bundle
                  "hint": "..." } ],       // only for an overlap that a thread would explain: how to name that thread
  "motion": [ { "joint": "Shoulder", "kind": "hinge", "a": ref, "b": ref, "from": 62, "to": 80, "worst": 80, "volume": 410 } ],
  "loose": [[ref, ref]],           // parts, or groups of parts, that touch nothing else
  "unclosed": [ref],               // no closed solids, so overlaps with them can be missed: each open surface, and a part that
                                   // is a solid with one, or whose mesh has a gap, where it was not checked: in motion, or
                                   // as built when the exact check failed
  "screws": { "findings": [ { "rule": "short", "text": "...", "count": 4, "screws": [ref], "parts": [ref] } ],   // or "pass", "off", "held"
              "checked": 12, "skipped": [ { "why": "a slot, or a hole that is open to one side", "count": 2, "screws": [ref] } ] },
  "making": [ { "refs": [ref], "process": "laser", "name": "Laser cut",
                "findings": [ { "rule": "hole-size", "text": "...", "faces": [3, 5] } ] } ],   // only parts with findings
  "strength": [ { "refs": [ref], "ok": true, "safety": 3.1, "needs": 2, "stress": 88, "yield": 276, "deflection": 0.2, "limit": null,
                  "buckling": 4.2, "frequency": 310, "above": null,
                  "where": [x,y,z], "field": KEY, "notes": ["..."] } ]   // the numbers are null when it could not be solved
}
```

`screws` is about the screws, nuts, and heat-set inserts of `bd_warehouse` and round holes: a screw that does not pass its hole (`pass`), sits beside its thread (`off`), has no thread, nut, or insert, or only a hole that gives under 50% of a full thread (`held`), or too little thread in it (`short`, by the rule of `machining.engagement`). A clearance hole behind the thread is `held` only when no other checked screw joins that part to the part with the thread (to what a nut's or an insert's screw clamps), and is not looked for behind a set screw. A tapped hole counts as thread over its whole length, unless the part's `drawing` thread for that diameter says a `depth`. `screws` and `whole` (the screws that rely on such a hole) are there only when the model has them. What they explain is not an overlap as well. In `model.json` such a part has `"fastener": { "kind": "screw", "d": 5, "pitch": 0.8, "length": 40, "thread": [18, 40] }`, `thread` from the head down, with `set` or `shoulder` true for a set or shoulder screw; a nut or insert has `length` and no `thread`.

In a strength result, `buckling` is the factor on the loads at which the part buckles, and it must reach `needs`. It is also `null` when the loads do not make the part buckle below 1000 times. `frequency` is the lowest natural frequency in Hz of the part as it is held, with the masses that the study says it carries (one at a point turns about its own center as if it were spread like its faces), and lowered for loads that press it: by a factor of at most the root of 1 - 1 / `buckling`. `above` is the least frequency the study asks for. A density set in the window counts in place of the study's, at once, and a note says so. When it is below that of the solid material, as with infill, that note adds that stiffness and strength are still those of the solid material. A material set in the window does not count: the study fails with a note, until the script has that material.

A script says on the part itself how it is made and loaded. Set these last: a boolean, a fillet, or a mirror gives a new shape without them. On a builder (`with BuildPart() as p:`) they count as on its shape, `p.part`, where the shape has none of its own. So do its label, material, color, joint, and mass limit.

| Attribute | Value |
| --- | --- |
| `part.process` | `laser`, `waterjet`, `router`, `bend`, `tube`, `mill`, `mill5`, `turn`, `millturn`, `gear` (turned and milled, with cut teeth), `print`, `bought`, or `wire`. Without it a part is not checked for making, and the last two never are. |
| `part.k` | The K-factor of a bent part, for its flat pattern, 0.44 when it sets none. `library/sheet_metal.py` sets it. |
| `part.wire` | From `library/wiring.py`: name, gauge, color, ends, and cut length, for the cut list. |
| `part.order` | Where a bought part comes from: `{ "vendor", "number", "price", "pack", "currency", "link" }`, of which only `vendor` is needed. `price` is for one pack, in `currency` (three capital letters, `USD` when not given), `pack` is a whole number of at least 1 (1 when not given), no number is above a billion, and `link` starts with `https://`. `name` is what the line of the order list is called, else the label of its first part. For material cut from a length, `stock` (the length that is sold, mm) and `cut` (the length this part takes, mm, not longer than `stock`) come together: `price` is then for one length, and there is no `pack`. Such an order may stand on a part that is made, for its raw material. Any other key, or an order without `stock` on a part that is not bought, fails the build. |
| `part.study` | From `strength.study(...)` in `library/`. Solved by `server/strength.py`, in a process of its own. A load with `force` or `mass` may have `at`, the point where it acts, in the part's own frame like every vector there: its faces then hold it as the end of a rigid arm without weight, which turns with them. Without `at` it is spread over the faces. A load from `strength.from_run(...)` also has `from`: the `run` and its `id`, the `holder` and the `carried` joints, `raw`, `held` (the force in N through the holder), and the `place` of the part in the whole model when `study` was called. `from` changes nothing in the answer. Its `acceleration` is at the point `about` of a part that turns with `turning` (rad/s) and `speeding` (rad/s²): away from that point the solver adds what these two do. Its `force` at each carried joint has `inert`, the kg that the joint moves, times the share: they stand at `at` and lower the natural frequency, and nothing else, because the force has their weight. The checks compare it with `NAME.loads.json` and the joints, masses, and centers of mass of now, also those of joints tied to these by `follows`, and the study fails with a note when they no longer agree. |
| `part.drawing` | What its drawing says that no shape shows, see Drawings. |

They stand in `model.json` as `process`, `study`, `wire`, and `order`. An assembly that is `bought`, such as a bearing, comes in one piece: its parts carry `unit`, the ref of that assembly, and count as one in lists and checks; the assembly carries their `order`, and an order inside it while it has none fails the build. Screws, nuts, washers, bearings, bushings, keys, retaining rings, O-rings, sprockets, pipe flanges, and the rails, motors, and other parts of OpenBuilds are `bought` by themselves when they come from `bd_warehouse`. In an assembly of its `open_builds` that the script does not call `bought` itself, a child with a `process` or an `order` of its own is a piece of its own, outside the `unit` of that assembly, and is `bought` when it has no `process`. The other parts there also carry `"kit": true`: the checks for overlaps and motion look at those on different joints. Your own shop's limits go into `shop.json` beside the model, by process: `{ "laser": { "max_thickness": 10 } }`.

What is ordered and not drawn, such as sheets, wire, connectors, glue, or tape, goes into `supplies.json` beside the model: `[ { "name", "needed", "vendor", "number", "price", "pack", "currency", "link" } ]`, of which `name`, `needed`, and `vendor` are needed, and the rest is as in `part.order`. `needed` is a number above 0, a fraction only with a `pack`, such as 12.5 of a 100 ft roll with `"pack": 100`. It is read for a `.csv` export and for the report, and a mistake in it fails them.

`GET /api/field?key=KEY` answers the surface as it was solved, in the part's own coordinates, little-endian: two uint32, how many vertices and triangles; for each vertex seven float32, its x, y, z, the stress in MPa, and the displacement x, y, z in mm; for each triangle three uint32, its vertices.

### Exporting

`path` is absolute, and its ending gives the format: `.step`, `.stl`, `.3mf`, `.glb`, `.brep`, `.dxf`, `.csv`, or `.pdf`. A `.dxf` is the flat pattern of one part whose process starts from a sheet, in mm, with the layers `CUT`, `BEND`, and `MARK`. A `.csv` is the cut list: what to make, buy, and wire. It holds up to three tables, each with one head row and a blank line before the next: the parts, with number, make or buy, and mass, then what to order, then the wires. Every row fills every column: `n/a` is what cannot apply to the part, `Not stated` what the model does not say. What to order is one row for each line of a vendor, with the parts needed and the packs to order, and after them one for each bought part with no vendor yet. Parts with the same vendor and number are one line, which takes its name and link from the first that gives one, and without a `name` the label of the first part. Its price and pack come from the first that gives both, and when none does, each from the first that gives it. Without a number, only parts with the same name and order are one line, whatever their `cut`. Lengths of `stock` that differ are lines of their own. The line of a length shows it as its pack, such as `914.4 mm`, and the lengths to order as its packs: each piece, the longest first, goes into the first length that still has room for it, with 3 mm for each saw cut. What `supplies.json` lists stands under its vendor too, all of it whatever `refs` says, on the line of a part with the same number and no `stock` when there is one, so a spare length is a line of its own and needs its own price. The answer to a `.csv` export counts the different ones with no vendor in `unsourced`, when there are any. A `.pdf` holds the drawings, see Drawings. With `each`, `path` is a folder, `format` is needed, and every different part becomes one file: what is a row of its own in the parts list of a drawing. So parts of the same shape with another number, material, or mass get files of their own. The parts inside a bought unit, and wires, get files of their own too, but no drawing. A `.dxf` takes those with the same pattern, material, process, and name together. Printed parts go into those `.stl` and `.3mf` files as they lie on the printer: on the side that leaves the least hanging, on z = 0, in the middle. With `sheets` as well, and the format `dxf`, all flat parts are laid out on stock sheets, for each process, material, and thickness, and every sheet becomes one file, with its outline on the layer `SHEET`. The size of a sheet is the `sheet` of the process, which `shop.json` can set. Parts keep 5 mm, their thickness, or two cutters between them, whichever is most, and 10 mm to the border. Each of those files also says how much of the sheet is `used`, `left` names what does not fit on one, and `old` the sheets of an earlier layout that still lie in the folder. The answer is `{ "files": [ { "path", "refs", "count", "size" } ], "left": [text] }`, where `left` names what a drawing lacks and why. A `.pdf` also answers `titles`, the title of each sheet in order, of all its files. A file that exists answers 400 without `overwrite`.

### Release

`POST /api/release` writes `releases/NAME-A.zip` beside the model, then `-B`, and so on. It takes the texts of `/api/report` without `drawings`, all optional. Inside is one folder `NAME-A`: `Start Here.pdf`, then `1 Report` (the report with its drawings), `2 Requirements`, `3 Research`, `4 Drawings` (the assembly and each made part, with a REV cell), `5 CAD` (STEP of the whole and of each made part, the script and its local modules), `6 Manufacturing` (flat patterns and 3MF, only when there are any), `7 Parts and Orders` (`parts.csv`, and `orders.csv` and `wires.csv` when there is something in them), `8 Time and Tokens`, `shapes.json`, and `manifest.json` with units, revisions, what changed since the last release, the open points, and the size and SHA-256 of every other file. All files are of one build: a change while they are written ends it with an error. The zip gets its name only once it is whole and agrees with its manifest, and no file is written over. Absolute paths, the account name, and the window's token are taken out of what it holds, a name that is also a word, such as `max`, only in paths, addresses, and words such as `made by max`, so that no note changes, and the words of the requests stand only in the report.

Nothing about the design stops it. Overlaps, loose parts, failed checks, requirements not met, what the drawings leave open, and a PDF, DXF, or 3MF that fails are open points, in `Start Here.pdf`, the report, the manifest, and the answer; with any, the package is not ready to make. Refused are a model that does not build, checks that run or ended with an error, different parts with one number, and a last release that cannot be read.

A made part keeps its revision while its shape, material, process, and drawing notes are the same. Shapes that are not the same to the last digit are compared by their faces, with 0.001 mm of slack, also after a quarter turn: another angle that is written into the geometry counts as a change, and so do free-form faces, which cannot be compared this way. The zips in `releases` are the record of the revisions: do not delete a release that was handed out. Bought parts have no revision. When nothing changed since the last release, none is written.

The answer is `{ "running", "release", "previous", "path", "done", "total", "files", "parts", "unchanged", "open": [{ "name", "detail" }], "changes": [{ "part", "from", "to", "text" }], "not_checked" }`. After `wait` seconds it says `running`, and the same request goes on waiting.

### Drawings

`server/cad_drawing.py` lays out the sheets in the worker, and `server/drawing.py` prints them as a PDF, in a process of its own. Of several parts comes first the assembly, with balloons and a parts list, then a sheet for each different part that is made: views, sizes, holes, bends, notes, and a title block. Wires are not drawn: under the picture of the assembly stands how many it leaves out, without those that are bought. Every number is measured from the shape but the nominal diameter of a fit: a class counts from the designer's diameter, so under a class such as H7 the sheet prints that. Every sheet of a set has one template, on A3, or ANSI B with `paper` inch: the frame and, at its right, a column 130 mm wide with, from the top, the isometric view (not to scale), the hole table, bend table, or parts list, the notes, and the title block, whose cells are always the same. What a table cannot take goes on to a further sheet. The views stand left of the column with the middle of the part on a fixed point: beside each other, or, for a long part and where a side view's texts need the room, under the main view, where an end view is labeled `VIEW FROM THE RIGHT`. An assembly has its front and side views in a band at the bottom. Only where a part fits at no scale, or the balloons of an assembly cannot all stand round its picture, is the sheet a larger paper with the whole template enlarged. Balloons point at a face of their part that shows. A thread as deep as its through hole reads `THRU`. A title block shows `REV` only for a part with `rev`, on the assembly sheets with the option `rev`.

What the shape cannot tell, the script says with `part.drawing`, a dictionary of any of these:

| Key | Value |
| --- | --- |
| `tolerance` | General tolerance, such as `"±0.1 mm unless stated"`. |
| `finish` | Surface finish, such as `"Ra 1.6"`. |
| `fits` | `[ { "diameter": 22, "text": "H7" } ]`: added to every hole or shaft of that diameter, and where `bore()` of `machining` cut a seat for it, only there. A class in small letters is for a shaft and one in capitals for a hole. On a gear, holes beside a bore of their size take no fit. |
| `threads` | `[ { "diameter": 8.5, "text": "M10×1.5 - 6H" } ]`: a hole of that diameter is tapped. With `"depth": 8`, the sheet prints the depth when the text gives none, and the screw check counts no more than that many mm of thread from the end where the screw goes in. The fit check takes an overlap no deeper than a thread as meant where the hole, or what is in it, has that diameter. Screws and nuts of `bd_warehouse` name their thread by themselves, and retaining rings their groove; a bought part with a modeled thread there needs no name. |
| `datum` | `[x, y, z]`: where the sizes start, in the part's own coordinates. |
| `notes` | `[text]`. |

`shop.json` beside the model holds what is the same on all sheets: `{ "drawing": { "paper": "mm" or "inch", "projection": "third" or "first", "tolerance", "finish", "drawn_by" } }`. Without them a sheet is in mm, on A3, in third angle projection, and its tolerance says "Not stated".

After a `.pdf` export, `/api/export` and `/api/report` also answer what the sheets leave open or say against the model, only when there is something: `"gaps": [ { "rule": "depth", "text": "...", "parts": ["GBX-102 Front Plate"] } ]`. Only parts that are made are looked at. The rules, the worst first: `thread` (a callout that does not fit its hole, a depth that the hole cannot hold, or a screw that holds in a hole whose thread is not named), `fit` (a model outside the limits of its class, a class on a diameter that is not nominal, or a bore with the size of a fit that is not named), `number` (one number on different parts), `depth`, `tolerance`, `material`, `sizes` (left to the CAD model), and `unread` (what was not compared), which is not counted. The depth of a thread is read only as `x 12`, `12 deep`, or `depth 12` right behind the thread and its class. A note of the designer can close an open point, never a contradiction of size or depth. The download names the count in the header `X-Gaps`, and an export that counts any adds a line of kind `export` to the activity. An empty list means that none of these was found, not that the drawing is complete.

### Moving the camera

A client that knows only what to look at sets `goto`. The page works out the camera, moves there smoothly, then posts the real `camera` and `goto: null`.

```jsonc
{ "view": "iso",                 // iso | front | back | left | right | top | bottom, optional
  "orbit": [15, -10],            // turn right and up by degrees, optional
  "zoom": 1.5,                   // above 1 is closer, optional
  "fit": ["bracket/post"] }      // frame these; [] frames everything visible, optional
```

Front looks along +Y (seen from -Y). Right is seen from +X.

### History

The server keeps its data in `--data`: every build, the activity, and how the view moved. It is there again after a restart, so that a design made over many days is one history. The plugin starts one server for each model file, with a data folder of its own, so every model has its own window and its own history. When another server already uses that folder, this one uses a temporary folder instead. Without `--data`, the folder is temporary too. Above 1 GB the oldest builds go first, but never `shown` or `previous`. A build with a damaged or locked file is left on disk and not listed; `history/clear` deletes it.

```jsonc
{
  "builds": [ { "id", "time", "path", "name", "seconds", "summary", "change", "mass" } ],   // good builds, oldest first
  "activity": [ ... ],                                                // all of it, not only the last 200
  "views": [ { "time", "build", "camera", "hidden", "ghost", "highlight", "section", "explode", "mode" } ]   // at most one a second while it changes
}
```

### Simulation

`POST /api/simulate` runs the shown build with MuJoCo in a process of its own, `server/physics.py`. Each joint carries one rigid body, with the mass, center, and inertia of its parts from their exact shapes and the densities that the window shows. What no joint moves is fixed, unless the code says `stand()`. The code says what drives the machine; the start of `server/physics.py` lists its names. A material or density is needed for every part.

```jsonc
"simulation": {
  "id": "9f2c…", "build": 7, "seconds": 3, "running": false, "done": 1,
  "error": null,                   // or why it stopped, with the line of the code
  "output": "",                    // what the code printed, the last 4,000 characters
  "name": null,                    // or the name under which its loads were kept
  "summary": {
    "joints": { "Shoulder": {      // degrees or mm, N, N·m, seconds
      "end": 35, "speed": 327,     // where it ends, and its highest speed
      "force": [[x,y,z], t], "moment": [[x,y,z], t],   // the largest through the joint, and when: what acts ON the part that the joint moves,
                                   // in the axes of the model as built, as that part stood then. The part that holds the joint
                                   // gets the opposite, turned by the joint's value at that time.
                                   // The moment is about the joint's point, which goes along on a slide
      "drive": [0.5, 1.8],         // of a joint that follows another: the most that it gets from it, N·m or N
      "torque": [1.67, 1.8], "power": 3.5, "stall": 0.93,   // with a motor: the largest at the joint, in W, and its share of the stall torque (not of `limit=`)
      "goals": [ { "target": 35, "settled": 0.47, "overshoot": 0.66 } ] } },   // settled: seconds to within 2%, or "never"
    "energy_J": 0.49,
    "contacts": [ { "a": ref, "b": "floor", "force": 20, "t": 1 } ],   // the five hardest
    "loose": { "line/box": { "at": [x,y,z], "moving": false } },       // center of mass at the end; "base" is the machine after stand()
    "notes": [ "…" ] }             // what to know about these numbers, when there is something
}
```

`GET /api/simulation?id=ID` answers `{ "seconds", "fps": 60, "joints": { "Shoulder": [0, …] }, "free": { ref: [[16 numbers], …] }, "base": [[16 numbers], …] or null, "torque": { "Shoulder": [0, …] } }`, one value per frame. The matrices are column-major and multiply the place as built from the left. The page plays a new run once, and the **Motion** panel plays it again. It never changes `view.pose`. The last 20 runs are kept.

A run with a `name` (1 to 60 letters, digits, spaces, `-`, or `_`) also writes its loads to `NAME.loads.json` beside the script, for `strength.from_run` in `library/`. Only a script can have one. A run with the same name takes the place of the one before, and the file keeps 20: the oldest that no study uses goes first. It is part of the project: **Clear history** leaves it, and writing it starts no build. When it cannot be written, `summary.notes` says why, and `name` stays `null`.

```jsonc
{ "Lift": {
  "id": "9f2c…", "build": 7, "seconds": 3, "standing": false,   // standing: with stand()
  "gravity": [0, 0, -1],           // the pull in g on what stands still
  "weights": { "Shoulder": [3.2, x,y,z] },   // kg of everything that the joint moves, also through other joints, and its
                                   // center of mass as built
  "joints": { "Shoulder": { "kind": "hinge", "point": [x,y,z], "direction": [x,y,z], "on": null, "limits": [0, 90] or null,
                            "follows": ["Motor", -0.25] or null } },   // as they were
  "loads": { "Shoulder": {         // for each joint, the instant when the most goes through it
    "moment": { "t": 0.41, "raw": 1.1,   // raw: the peak of a single step, divided by the mean over 10 ms that is given here,
                                   // which is taken in the axes of the part that holds the joint
      "size": 12.4,                // that mean, N·m or N: a moment about the point of the joint's line closest to what it moves.
                                   // Below 1 mm times the largest force it says nothing: then this is the instant of that force
      "center": [x,y,z],           // the center of mass of what the joint moves, without what it carries, mm, as built
      "pull": [x,y,z],             // in g at that center, in the axes of that part, like the vector of strength.acceleration
      "turning": [x,y,z], "speeding": [x,y,z],   // how fast it turns, in rad/s, and how that changes, in rad/s²
      "joints": { "Shoulder": {    // the joint itself and those it carries, and for one on the fixed frame the others there
        "value": 35, "force": [x,y,z], "moment": [x,y,z],   // degrees (-180 to 180) or mm, N, and N·m, as in the summary
        "drive": 0,                // what gears, belts, or others that follow give it along its axis, N·m or N: in force and
                                   // moment too, but the part that holds the joint does not feel it
        "weight": [3.7, x,y,z] } } },   // like `weights`, but with each load() of the code, and the center is where it stands at
                                   // that instant, in the axes and the place of the part that the joint moves, as built;
                                   // what hangs on a hinge without a motor counts at the height of its axis
    "force": { … },                // the same for the largest force
    "frame": { "moment": { … } } } } } }   // only for a joint on the fixed frame, and only what differs from the two above: the
                                   // instants when the most goes into the frame, which does not feel `drive`
```

### Films

A film is playback saved as an MP4 file (H.264). The page draws every frame at its exact time, so a film looks the same on a slow computer, and making one is not tied to its length.

```jsonc
{
  "path": "C:/work/machine.mp4",     // absolute; needs "overwrite" when it exists
  "from": 12, "to": 340,           // build numbers, optional: from the first build of the model that was built last, to the last build
  "speed": 1,                      // times real time, or
  "seconds": 45,                   // how long the film is, up to 3600; one of the two, 30 seconds when neither is given
  "gap": 2,                        // no wait between two events lasts longer than this many seconds of the film (above 0, up to 3600); null keeps the real waits
  "camera": "orbit",               // orbit | follow | grow | still | recorded, see below
  "size": [1920, 1080],            // even numbers from 64 to 4096
  "fps": 30,                       // a whole number from 1 to 60
  "captions": true,                // one line on what is being done, with the timeline
  "specs": true,                   // the table at the top right: number, size, mass, parts, builds, and time
  "background": "light",           // light | dark
  "colors": "materials",           // materials | assemblies: one color for each top-level sub-assembly
  "motion": false,                 // after the last build, the machine runs: true, the poses to go through, like [{ "Lift": 300 }, {}], or "simulation"
  "steps": false,                  // show how parts are made, see Steps
  "wait": 120                      // answer when it is done, or after this many seconds
}
```

| Camera | Direction | In frame |
|---|---|---|
| `orbit` | turns slowly | the whole model, from further away as it grows |
| `follow` | turns slowly | the parts that are new or changed in each build, and the whole model at the end |
| `grow` | the angle of the window now | the whole model, from further away as it grows |
| `still` | the angle of the window now | room for the largest build, from the first frame to the last |
| `recorded` | as the window turned at the time, with its cuts and hidden parts | the whole model |

The server sends event `film` with this and an `id` to the newest page. The page sends its progress to `POST /api/film/ID/progress` as `{ "done": 0.4 }` and the finished file to `POST /api/film/ID`, or `{ "error": "..." }` to `POST /api/film/ID/error`. The server writes the file as it arrives, up to 4 GB, to a temporary name beside `path`, and then renames it. Progress shows in `film`. The person's own film from the page is a download and does not pass through the server.

With `motion`, the motion takes 2 seconds for each pose, 60 at most, and one at the end, and the history gets what that leaves of `seconds`, but no less than a fifth of it: the film is longer only when the motion takes more than about four fifths, or when `speed` is given. `true` moves each joint through its limits in turn, and a hinge without limits half a turn each way. It starts and ends as built. The camera makes room for the whole way, and the caption names the joint that moves and its value. `"simulation"` plays the last simulation of the shown build in real time instead.

With `steps`, the page first has the steps of the last build found. After the last build its 12 largest parts with steps play them alone, and the film is longer than `seconds` by 5 s at most. The machine runs after that.

A new or changed part with steps is made in front of the viewer, one after another, and the other new parts go in between, all in the order of assembly (see Ways in), within 10 s of film time or less when the next build comes sooner. Without steps a new part goes into place on its way (see Ways in) with a short fade, a changed part changes with a short glow, and a removed part fades out. In a film faster than that, these get shorter, never longer than the time to the next build.

### Pictures

The server sends event `shot` with `{ "id": "...", "width": 1200, "height": 800 }` to the newest page only. The page draws one frame at that size, without waiting for an animation frame because a hidden page gets none, and sends the PNG bytes to `POST /api/shot/ID`.

With a `scene`, the picture does not come from the window but from a second view, which the person does not see change:

`{ "view": "front", "refs": [ref], "explode": 0.6, "section": { "axis": "x", "offset": 0, "flip": false }, "background": "white" }`

Everything is optional. `refs` shows only those parts or assemblies. The model fills the picture, on white.

### Report

The report is a PDF: a summary of one or two pages, then a binder with the request, the questions and answers, the requirements, the sources, pictures, parts, checks, files, builds, time, tokens, the share of the plan, and the engineering drawings, at their own paper size. `server/binder.py` gathers it and `server/report.py` lays it out, in a process of its own. With `document` in its JSON, `report.py` lays out one single document instead: `start` (one page, with `release`: `letter`, `ready`, `open` as `name` and `detail`, and `folders` as `name` and `what`), `requirements`, `research`, `parts`, or `record`. Each has a title band, no cover, and no contents. With `tokens_mixed` true no token count is printed, as other work ran in the same conversation. A path under a user's folder prints as the name of the file.

`POST /api/report` takes what nothing else knows:

`{ "path": "...pdf", "purpose": "...", "result": "...", "open": [], "risks": [], "next": [], "plan": "pro" | "max" | "ultra", "prepared_for": "...", "prepared_by": "...", "paper": "a4" | "letter", "drawings": true, "overwrite": false }`

The rest comes from three places. What is not there is left out or named as missing, and never filled in.

1. **The model**: the shown build, its parts, its checks, its history, and pictures from the open page.
2. **`requirements.md` beside the model**: each Markdown table there whose heads have `Requirement` (with `Value`, `Source`, `Check`, `Result`), `Document` (with `Version`, `Place`, `Address`, `Used for`), or `Decision` (with `Why`). A requirement that the build measured, one with the same name but for case and spaces at its ends, takes its result from there. Measured ones that are in no table get a row of their own without a source. Two rows with the name of a measured one are both "not known". A result that nothing measured stays as it is written, and the report says that it was written by hand.
3. **The project record**, `record.jsonl` in the data folder. The plugin adds to it when a turn ends that worked on the model. One line each, with `t` in milliseconds:

| Line | Fields |
| --- | --- |
| `request` | `text`, as the person wrote it |
| `question` | `question`, `answer` or `null` |
| `opened` | `how` (`search`, `page`, or `file`), `what`, `by` (the agent, or empty) |
| `time` | `category`, `seconds` |
| `tokens` | `model`, `category`, `input`, `output`, `cache_read`, `cache_write`, `carried` (read again from what the conversation held before the project, not part of `cache_read`; 0 if missing) |
| `mixed` | `why` (`start` or `compaction`): the project's share of the tokens cannot be told |
| `plan` | `window`, `used` in percentage points |

With a `mixed` line, the report prints no token counts.

### Measuring

The worker measures the exact geometry, not the mesh, and ignores moves.

```jsonc
{ "a": "bracket/post#face1", "b": "bracket/base#face3",
  "distance": 12.0,              // shortest distance; with b
  "points": [[x,y,z],[x,y,z]],   // where it is; with b
  "axis_distance": 40.0,         // between two round faces or edges with parallel axes
  "angle": 0.0,                  // between two flat faces, straight edges or axes, 0 to 90
  "properties": { "a": { ... }, "b": { ... } } }   // the entries of model.json
```

Without `b`, the properties of a whole part are its entry of `model.json` joined with that of its mesh, faces and edges included. `measure` in the state leaves those two lists out. A part inside a solid is at distance 0 from it.

### Materials and colors

A part's material, density, and color come from the script (`part.material`, `part.color`), unless `look` sets them.

- `material` is a name from `GET /api/materials`, which are those of the `bd_materials` package. It gives the density, and the color unless `color` is set. The colors are those of the real materials (`server/cad_materials.py`), because the package gives every plastic white and every steel one gray.
- `density` is in g/cm³ and wins over the material's, for a printed part with infill or a material that is not listed.
- `color` is `#rgb` or `#rrggbb`. `opacity` is 0.1 to 1.
- A face takes only `color`. It wins over its part's.
- `null` clears one key. When no key is left, the ref leaves `look`.
- An unknown material, a face that does not exist, or a density that is not above 0 answers 400 and changes nothing.

The server keeps `look` in `NAME.look.json` beside the model, written when someone sets something, and reads it when the model is opened. A script and a STEP file work alike. For each face the file also keeps its type, center, normal, and area, so that its color follows it when a rebuild numbers it differently, moves it, or resizes it; the file is then updated. A color never moves to a face that was there, unchanged, in the build before. Not followed: a flat face that ends up in the plane of another face of the build before, a face that changes both place and area a lot when more than one changed face of its type faces the same way, a round face that does so, a face that moved far among more than 100 of its area, and any change made while the model was not open that is more than a small move or the same area elsewhere. A change that follows one by the same person on the same parts, or on some of them, within 60 seconds and with no other line between, is one activity line with it; when it puts the looks back as they were, the line is removed. A change reads the file again, so that what another session or a person wrote is kept. The file is not locked: of changes that two sessions make in the same instant, some can be lost or refused. A damaged file, one over 1 MB, or one with more than 300 colored faces shows no looks, and a change answers 400 and leaves it as it is. A face that is gone leaves `look` but stays in the file, and comes back if the face does.

`mass` is the sum of volume times density. `missing` lists parts without a density. They count as nothing, so the page must say so beside the total.

### Compare

`diff.json` has the form of `model.json`. Each changed part gives up to two entries with the same `ref`, and `"side": "added"` or `"removed"`, made by subtracting the exact shapes. Added and removed parts are there whole. The server makes it at the first request and keeps it with the build. 404 without a build before it of the same file, or when a kept file is damaged.

## Build files

`model.json`:

```jsonc
{
  "id": 6,
  "parts": [
    {
      "ref": "bracket/post", "label": "post",
      "mesh": "3f9a0c…",           // which mesh
      "matrix": [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,6,1],   // where it is: 16 numbers, column by column; null when it does not move
      "color": "#e8a33d",          // null when neither the script nor its material sets one
      "material": "petg", "density": 1.27,       // from the script, g/cm³; null when it sets none
      "bbox": [[..],[..]], "center": [0,0,24],   // in place
      "joint": "Shoulder",         // the joint that moves it; left out when none does
      "limits": [0]                // the mass limits it counts for; left out when none
    }
  ],
  "joints": [],                    // see Joints
  "limits": []                     // see Mass limits
}
```

A mesh is a little-endian block: a uint32 with the length of the JSON, the JSON padded with spaces to a multiple of four bytes, the float32 values, then the uint32 values. Its JSON, in the mesh's own coordinates:

```jsonc
{
  "volume": 8042.5, "area": 2412.7, "center": [0,0,18], "bbox": [[..],[..]], "valid": true,
  "positions": 1200, "normals": 1200, "lines": 600,    // how many floats of each, in this order
  "indices": 2400,                                     // how many uint32
  "faces": [ { "start": 0, "count": 6, "type": "plane", "area": 201.1, "center": [..], "normal": [0,0,1], "radius": null, "axis": null } ],
  "edges": [ { "start": 0, "count": 12, "type": "circle", "length": 50.3, "center": [..], "radius": 8.0, "axis": [0,0,1] } ]
}
```

`lines` are edge segments, two points of three floats each. `faces[i]` is face `i + 1`. Its `start` and `count` are elements of the indices. `edges[i]` is edge `i + 1`; its `start` and `count` are elements of the lines. `type` is `plane`, `cylinder`, `cone`, `sphere`, `torus` or `other` for a face, and `line`, `circle` or `other` for an edge.

Everything in the state, in requests, and in the answer of Measuring is in place, not in the mesh's own coordinates.

The `bbox` of a part turned by another angle than a quarter turn comes from the mesh, and can be up to 0.1% of its size too small. `parts[ref].bounding_box()` in `run` gives exact limits.

## Steps

A build keeps nothing about how a part was made. `POST /api/steps` runs the script once more in a warm worker, one job at a time, and every `@kept` function is called again without reading or writing what is kept. The job gets `{ref: mesh}` of the shown build. It finds each part again by its ref and takes it only when volume, area, face count, and box are those of the mesh, since a `@kept` part that a build read from the disk has another hash than a new one. For each mesh, the largest first, it writes `mesh/MESH.steps` under the name that the build gave it: at most 5 earlier states of the part, oldest first. An error or `sys.exit` in the script ends the job with `error`. After the script has run it stops at 60 s and keeps what it has; `made` counts the files it wrote and `left` the meshes it had no time for. A part that the script no longer makes so gets nothing, and neither does a part that is bought or a wire.

Each state is a mesh and where it stood in the coordinates of the part's mesh; a matrix that presses the first one flat stands for the outline of its sketch. The states come from build123d's boolean operations, fillets, and chamfers, and for a plate or another prism from its outline, then its round holes, then the rest, an order that is inferred and not the script's. A gear starts from the outline of its toothed end, and a ring gear has its teeth from the start. A helical gear does not grow from its outline: the twisted blank takes its place. A damaged file means no steps. Tidying keeps the meshes that the steps of a used mesh name.

**Parts being made.** A build of a script also notes, while it runs, what each shape was made from. It is answered as soon as it is done. Right after, the same worker, which still holds the shapes, finds the steps of the new and changed parts that are not bought and no wire, in the order of the script, in rounds of at most 5 s, with no second run of the script. `tracing` says which: `parts` of that build that are new or changed, and those of earlier builds that still lack steps (a kept part that was read again among them), `ready` the meshes that are done with, with or without steps (one that there was no time for is not among them, and is searched after a later build), and `running` while it goes on. When the time of a round runs out, a question or a check that finds no warm worker ends it after the operation under way, or the computer is low on memory, the worker keeps the shapes and the search goes on once no build, check, or other job needs that worker, as long as the build is still the shown one; no worker is started for it, and `running` stays true until then. `ended` says why a round ended. Then the worker forgets the shapes, and only then is its memory measured against the limit. A new build ends the search, and what it left is found again after that build. A part under way when the search ends its worker is done with, without steps, and so is one that alone takes two rounds in a row. The search counts as the warm worker that comes back, so that none is started beside it. Nothing is found while the computer is low on memory: the search waits. With each shape that a `@kept` function returns, at most 5 of the shapes it was made from are kept, in memory and on disk, so that a part has its steps also in a build that did not call the function. While a new build ends the search, the window holds the part until that build is there and has searched it, for up to 30 s after the part's first build, and shows the parts whose steps are there first. When that build fails, the part glides in and is not made.

The window then plays those parts by itself, a few seconds after the operations ran: each new part shows its outline, blank, and features at its place, and until its turn it does not show, or after 3 s stands there as a see-through ghost. The other parts stay. A changed part keeps its old shape until its turn. It then goes on from that shape when it is one of its states, and otherwise the old shape stays until the new one takes its place, with the changed faces lit. A part that only moved is at its new place at once. A part without steps goes in on its way (see Ways in), and so does one whose steps are still being searched when its 30 s are over. Copies and bought parts come in with the part they belong to. A removed part is gone at once. Everything shows at most about 10 s after its build, and about 30 s after its first build while saves keep ending the search for its steps: when the parts do not fit in that one after another, several play at once, and a part that the next build finds unshown keeps that time and how far it came. A click, Escape, any other key but those of the camera, or anything outside the view shows everything at once; so do a hidden page and an old build. A page opened later does not play what it did not see come. The camera moves only when what is being made is out of view or very small, once for a whole wave (for all that is left when there are no waves), never after the person or Claude aimed it, and a fit counts the parts that are not made yet. The line names the part for a screen reader, not each of its stages. With reduced motion the states are cuts. "Show parts being made" in the menu turns it off.

The window also asks for the steps when a person chooses Show how it was made, or when a film has `steps`. It waits for `tracing` of that build first, and runs the script once more, as above, only for the parts that have no steps yet. A play that the person asks for ends the parts being made, and a new build ends both.

**Ways in.** The page works out how each arriving part gets to its place, in a worker of its own (`page/paths.js`), from the meshes alone and for at most 20 s. The window and films use the same answer. It takes the new parts off again, what can leave first, and plays that backwards: parts come in waves, and of two parts that touch, the smaller one comes after the other. A part that sits in or on a bigger new one comes after it, not before it. A part that rests on another, or stands in a hole of it, comes after it. A part moves along the axis of a round face that it shares with a neighbor, or else off a flat face or along an axis, the shortest way out. It passes into nothing on the way and starts outside everything. Only along the axis that two parts share, and at the radius where they overlap in their place, as a screw does in its thread, may more follow. What is not known to be free is not: a part too large to look at whole, or one without an answer. When no straight move is free it takes two, and when there are none it fades in at its place. The window waits for the answer while the search runs, for at most 20 s after the build, with the line "Working out the order of assembly"; new parts stand as ghosts after 3 s, and one or two made parts do not wait. A film waits 15 s; playback does not wait. Without an answer parts fade in at their places, in the script's order; an answer that comes later orders what has not begun, and a part that has shown stays. A newer build ends the window's search for an older one, and with reduced motion there is none. The window makes and adds the parts wave by wave, each coming in for at least 0.5 s; a part that only changes has its new shape before anything new comes. A removed part leaves the way it would have come. With Studio on, the floor of the window follows what comes and goes softly; it is at its place at once when a model is opened, when Studio comes on, in a still picture, and with reduced motion.

## Scripts

A script is ordinary build123d. The worker runs it as `__main__` in its own folder and shows, in this order of preference:

1. What it passed to `show()` or `show_object()`, imported from `ocp_vscode` or not imported at all.
2. A top-level variable called `result`.
3. Every top-level build123d shape or builder that is not already inside another one.

A builder inside another builder is not shown by itself, unless its mode is `PRIVATE`. A shape with children becomes a tree of parts. A shape without a label takes its variable's name. In a ref, `/`, `#`, and characters that do not print become `_`, and a name is cut at 80 characters. A ref over 300 characters loses its first levels.

A `result` that is a Compound with a label and nothing in it is a new project: `status` is `new`, the window shows its name and what Claude says, and no build is kept.

A STEP file that refers to other files is not opened.

A label may start with a part number, as in `GBX-101 Front Plate`: two to six capital letters or digits, a hyphen, two to five digits, and a space. The window shows number and name apart, and the activity leaves the number out. Nothing changes a label.
