# A new design

Each model file has its own window and history. Give every new design its own folder and file, never that of another. With several models open, name the one you mean with `model`.

## Open the window first

Write the script with only its name, `open` it with `wait: 0`, then research:

```python
from build123d import *

result = Compound(label="PMP-000 Water Pump")
```

The person sees an empty window with that name. What you `say` in `view` shows in it: say each thing you look up as you start it.

## Ask everything at once

Within the first minutes, so that the person can leave and nothing waits for them later. Look up the rest at the same time: [research.md](research.md).

1. **List what decides the design**, and mark what the request already answers:
   - What it does, handles, or holds, and how it is judged: speed, force, reach, accuracy, life.
   - The space it has, what it bolts to, what must stay clear.
   - Loads, surroundings (heat, water, dust, people), and the safety it needs.
   - Rules or standards, and which version.
   - How it is made: machines, their limits, materials and stock on hand, metric or inch, how many.
   - What is bought: parts chosen or on hand, such as motors and controllers, and suppliers other than McMaster-Carr, the default for hardware and stock.
   - Limits on mass, size, cost, noise.
   - What they want at the end: a concept or parts ready to make, drawings (paper, projection, general tolerance), flat patterns, a cut list, a video, colors.
2. **Sort it.** What an official source answers, look up. What follows from known numbers, calculate. Ask all the rest.
3. **Ask all of it in one go**, with your question tool, in as many rounds right after each other as it takes, those that change the whole design first. Give choices with what they mean for the design, and say which you would take and why. A recommendation is not an answer: wait for theirs. Never ask what they already said or what you can look up.
4. **Say back what you will build** in a few lines, with every answer in it. Then build to the end without stopping.

## Hand an assembly to `live-cad:designer`

A new assembly, or a large change to one, goes to one `live-cad:designer` agent, which starts without this conversation and so costs far less. A single part, or a small change, you make yourself: a handover costs more than it saves. The agent cannot ask the person, so ask first.

Its brief holds all it needs:

- The folder and script that you opened, and any files the person gave.
- The request in the person's words, and every question with its answer, also "you choose".
- What was looked up, with document, version, page, and address.
- Their machines and stock, what they want at the end, and any rule of theirs or of the project that bears on the model.

While it works, do not edit its files. Send it at once, with `SendMessage`, what the person says. When it returns, ask the person its open questions and send the same agent the answers. Tell the person what it reports, also what falls short and what was not checked.
