# How it looks

The window is an engineering tool that sits beside a chat, often about 850 px wide and 1,300 px tall. Onshape is the reference for layout, density, and the way a model is shown. We follow its order of things, not its artwork: icons, names, and marks are our own. What makes ours different is the build timeline: every step Claude takes is a mark that can be read, clicked, and played.

Test of every picture: beside Onshape showing a real machine, would an engineer take it for the same class of software?

**Contents:** [What made it look like a toy](#what-made-it-look-like-a-toy), [Colors](#colors), [Type and spacing](#type-and-spacing), [Window](#window), [The model](#the-model), [Films and pictures](#films-and-pictures)

## What made it look like a toy

- Black outlines about 3 px wide, like a cartoon.
- Flat, matte faces in two tones: no reflections, no shadow where parts meet, nothing under the model.
- Random pastel colors on parts without a color.
- A flat white page behind the model.
- A few large controls with much empty space, and results in floating cards.
- In the film, a white box with large text, parts that pop in, and parts that leave the frame.

## Colors

Light is the default, whatever the app around it uses, because that is how the reference looks. A menu offers light, dark, and "same as the app", kept in a cookie because the port changes.

| Name | Light | Dark | Used for |
|---|---|---|---|
| `--bar` | `#ebecee` | `#1c2025` | Title bar and the row of tabs |
| `--chrome` | `#ffffff` | `#262b31` | Toolbar, tree, side panels, rails |
| `--raised` | `#ffffff` | `#313840` | Inputs, menus, dialogs |
| `--hover` | `#eef2f7` | `#353d47` | Hovered rows and tools |
| `--line` | `#d0d4d9` | `#3d454f` | Hairlines between regions |
| `--ink` | `#23282e` | `#e7eaee` | Text and icon strokes |
| `--quiet` | `#5f6873` | `#a2abb7` | Units, secondary text |
| `--accent` | `#1a56c4` | `#5b9bff` | The one primary button, focus, the active tool and tab, icon accents |
| `--select` | `#e67a00` | `#ff9f33` | The selection in the view, and nothing else |
| `--row` | `#b3dcf7` | `#2c4a66` | The selected row in the tree and in lists |
| `--cubelit` | `#ffffff` | `#606a77` | A side of the view cube in full light |
| `--cubedark` | `#b4c0ce` | `#39424d` | A side of the view cube in full shade |

Green, amber, and red mean passed, warning, and failed, and are never decoration. Text keeps 4.5:1 contrast and controls 3:1, in both themes.

The view behind the model is plain white in light and an even `#2b3138` in dark.

The axes X, Y, and Z are `#d6322c`, `#277e35`, and `#2b50d8` in light, and `#ff7a70`, `#6fd07f`, and `#8fb0ff` in dark. Their letters have an outline in the color of the view, because the cube or the gradient of "Studio" can be behind them.

## Type and spacing

- The system font, because the window sits inside a desktop app: 13 px for rows, 13 px semibold for section heads, 16 px semibold for the model's name, 11 px for the status line. Nothing smaller.
- Numbers use tabular figures and line up on the right, with the unit in `--quiet`.
- Rows are 26 px, tools 30 px, with a 4 px grid. Corners are 2 to 3 px, or 0 where regions meet. Shadows only on menus and dialogs.
- Text is centered in its row by its capitals: the space above and below differs by at most 2 px, and by 1 px in the film's table. Texts of different sizes in one row share a baseline.
- Inputs and selects are 26 px high, 6 px apart, with 8 px inside on both sides. Content starts 12 px from a panel's edge on both sides. A heading has 12 px above it and 6 px below. `server/test_spacing.js` checks this in every panel, menu, and dialog.
- Icons are 20 px line drawings of the thing itself (a cube being cut, two plates apart, a caliper), 1.25 px strokes in `--ink` with one part in `--accent`. They are drawn as one family.

## Window

```
+ title 40 -------------------------------------------------------------+
| menu  Gearbox     Build 23                            mm, g   [Export] |
+ toolbar 38: one row of icons in groups, no labels --- [Search tools..] +
+ tree ----------+ view ------------------------------------------+ rail +
| filter         |                                          cube   | info |
| Instances (64) |                                         +axes   | look |
|  Origin        |                                         display | list |
|  Planes        |                                                 | log  |
|  > Frame       |                                                 | note |
|  > Drive Train |                                                 |      |
|                |                                                 |      |
|                | what Claude is doing          mass angle length |      |
+----------------+-------------------------------------------------+------+
| timeline 40:  play  [marks, one per build]                        Live  |
+ tabs 30: Whole Model | Frame | Drive Train | Motor ----------------------+
```

- **Title bar:** the model's name in bold, the build in `--quiet`, and one blue button, Export.
- **Toolbar:** one row of icons, thin separators between groups, a tooltip with name and key on each. Tools with variants have a small arrow. A "Search tools" box at the end finds any command by name (Alt C). When the width shrinks, groups move into "More" from the right.
- **Tree:** filter on top, then "Instances (64)" in bold, then the origin and planes in `--quiet` (each can be shown), then sub-assemblies and parts, each with an icon. Copies group under one row with a count. A row reads name first, then the part number in `--quiet`; copies end in <1>, <2>. The convention for names is in the skill. The eye shows only on hover or when hidden.
- **Rail** at the right edge: tabs that open a docked panel beside it, one at a time: Properties, Appearance and material, Parts table with quantities and mass, Activity, and Notes. Properties is an aligned table with edits in place. With nothing selected it shows the whole model.
- **View:** the cube at the top right has rounded edges, arrows around it, and the three colored axes with letters at its corner. Below it is one menu for display mode, projection, and named views. Mass, angle, and length sit at the bottom right. A star on the mass means that parts without a material are left out of it; its tooltip says how many. One calm status line sits at the bottom left ("Building, 12 of 64 parts"). A part that a joint moves shows an open hand and follows a left drag. It moves only with the hand, without easing. While the Section dialog is open, one arrow on the cut pulls it.
- **Timeline** is always there. Each build is a small mark whose shape says what happened: opened, parts added, changed, removed, or failed. Runs of close builds group together. Hover tells what and when, and a click shows that build.
- **Tabs** at the bottom: the whole model, then one per top-level sub-assembly. A tab shows that one alone and fits it.
- **Dialogs** are compact panels at the top left of the view, with keep and cancel in their header.
- Below 700 px the tree becomes a drawer and the rail a row in the menu. Nothing scrolls sideways at 320 px.

### Right-click menu

Plain rows of 24 px, hairlines between groups, an icon only where it helps. Items that need another step end in an ellipsis. It opens from the tree and from the view, and acts on the whole selection.

1. Properties…, Assign material…, Edit appearance…
2. Copy reference, Export…
3. Hide, Hide other parts, Show all, Isolate, Make transparent…, Move…, and for a part that a joint moves, Turn or slide…, which opens the Motion panel at its joint
4. Add a note for Claude
5. Zoom to selection, Select copies, Show how it was made

Nothing is listed that does not work yet.

### Material dialog

Two tabs. **Library:** a search box ("Search by material or category") with the focus in it, then a list with "None" first. Each row has the name and, below it in `--quiet`, the density. The present material is marked and scrolled into view. **Custom:** a density with its unit, and for printed parts an infill percentage of a library material. The part shows each choice at once; keep or cancel in the header decides.

### Appearance dialog

Two tabs. **Palette:** a row of the colors this model already uses, then an even grid of small square swatches: neutral, warm, and cool grays, and eight hues, each from light to dark in seven steps. **Mixer:** a field for saturation and brightness with a hue strip. Below both: a preview, an opacity slider with its number, a hex field, R, G, and B, and custom colors with a plus to keep one. For a face the title is "Face appearance" and opacity is left out. While it is open the selection is only an orange outline, so that the color can be judged.

### Units

A menu offers millimeters and grams, or inches and pounds. It changes what the window shows and accepts, never the model.

## The model

- **Real materials:** black nylon, brushed aluminum, brass, and steel read as such at a glance, side by side. Physically based shading under soft studio light, brightest from the upper left, gentle enough that faces of one part differ by tone and no face burns out. Neutral tone mapping, so that a color set by a person stays that color.
- **Color from the material:** a part looks like what it is made of. The server gives each material its real color, and a person can set any other.
- **Colors** in the menu, the film dialog, and the film tool: "Materials", or "Sub-assemblies", which gives each top-level sub-assembly a muted color of a color-blind-safe set. Screws, bearings, and the like stay metal, and a color that a person or the script set always wins. It changes only what is shown.
- **Finish from the material:** machined aluminum, steel, stainless, brass, black oxide, anodized, plastic, clear polycarbonate, rubber, carbon fiber, and wood each have their own roughness and metalness.
- **Without a material:** a light, slightly cool gray in a few close tones, so that neighbors can be told apart. No pastels.
- **Edges** are what make a mechanical model readable: crisp, dark, and 1 px, in a very dark tone of the part's own color. On black parts they are a little lighter than the part, so that a black machine does not become a blob. Tangent edges are fainter or absent. Edges fade as parts get small on screen.
- **Bought parts** look as they are sold: the socket head and set screws of the library are black oxide. A material or color from the script or a person wins.
- **Metal** catches the light: a soft gradient across a large face, a highlight along a shaft, and a fine light line where a surface falls away at a corner. Black anodize and black oxide are lifted a little, so that a black cylinder still reads as round.
- **Depth:** soft occlusion where parts meet and inside cavities. No floor and no shadow on the ground in the window; the display menu offers "Studio", which adds both.
- **At rest** the picture refines within about half a second to smooth edges and soft occlusion. While moving it stays quick, also at 2,500 parts.
- **Hover** gives a thin outline. **Selection** gives an orange outline and a light tint, which leaves the material readable.
- **Section faces** take a muted tone of the part with fine 45 degree hatching.

## Films and pictures

- The "Studio" look at still quality: soft gradient behind, shadow on the ground, perspective with a narrow field of view, always with the whole model in frame.
- New parts glide in along the direction they would explode, about half a second each and slightly staggered, and settle. A changed part gets a brief accent edge. A removed part leaves the way it came.
- The camera never jumps. It eases, turns slowly, and widens before the model outgrows the frame.
- A part can show how it was made: its outline, the blank it grows to, then its features, about 0.7 s each.
- After a build the window does this by itself for every new or changed part, one after another at its place in the model, with the line at the bottom naming it. It is a playback of operations that really ran, a few seconds later. Nothing waits for it: it is usually at most about 10 s behind, and up to about 30 s while saves keep coming. A new part that is not made within 3 s stands there as a quiet see-through ghost, so that nothing is missing and nobody takes it for finished; when its time runs out it glides in. A click or Escape shows everything.
- At the end the machine can run through its joints. Each move starts and stops softly, and the camera has made room for all of it before the first one.
- **Text:** no boxes. A soft shade at the bottom carries one line on what is being done. Below it runs a hairline with a mark per build. The model's name stands at the top left.
- **Specs table** at the top right, like the title block of a drawing: a hairline frame, hairlines between rows, quiet labels at the left, and tabular values at the right, over a faint wash of the background. Rows: number (when there is one), size, mass, parts, builds, and time. Its width and rows are fixed, so nothing jumps while values count up, and the camera keeps the model clear of it. An option leaves it out.
