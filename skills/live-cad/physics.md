# Physics, strength, and heat

## Run it by real physics

`simulate` answers what a pose cannot: does the motor lift it, how fast, does it stop in time, does it tip, does the grip hold. It needs the joints, and a material or density on every part.

```python
motor("Shoulder", torque=2.6, speed=5676, ratio=48)   # one motor, from its data sheet
friction("Shoulder", 0.5)
load("ARM-000 Arm/ARM-301 Gripper", 2.0)               # kg that it carries
goal("Shoulder", 90, at=0.2); goal("Shoulder", 0, at=2)
```

- Where the controller limits the current, keep `torque` and `speed` of the data sheet and add `limit=`, the largest torque in N·m at the motor. A smaller `torque` would make the speed under load wrong.
- Take torque and speed from the data sheet, never from memory. Friction and efficiency are rarely known: ask, or try best and worst case and say so.
- A motor that needs over half its stall torque for longer than a moment gets hot: change ratio or motor, and simulate again.
- Loose things (`free`), a `floor`, and `touching()` cost time: use them only for what you ask. The first such run takes longest.
- The person sees each run play. `film` with `motion: "simulation"` ends the video with it.

## Strength

Give the parts that carry the load a study, with the real loads and where they come from. A study is of one part, fixed by hand, with loads by hand or from a simulation. It gives stress, bending, buckling under those loads, and the lowest natural frequency, and says nothing about fatigue or impact.

- When something shakes the part, such as a motor, give `above=` in Hz (shaken at up to F Hz with A g: `above=2*F`, and a load `acceleration` of 1.33 × A along the shaking, or along each axis in turn when the direction is not known, with the weight on top; not for random vibration), and the mass it carries with `carried(faces, kg)`, or the frequency comes out far too high. `from_run` brings that of joints, but `acceleration` does not pull on it: for shaking give all by hand.
- When a force acts, or the center of such a mass stands, away from the faces that hold it, give that point as `at=(x, y, z)`: its moment often counts for more than the force.
- For a part on either side of a joint, give the run a `name`, then take its loads in the script with `from_run("Lift", "Shoulder", {"Elbow": faces})`: the joint that holds it, and those it carries. The check says when the run is out of date.
- By hand: the `force` and `moment` in the answer act on the part that the joint moves, in the axes of the model as built, which turn with it, the moment about the joint's point. For buckling, put the force at the center of mass of what the joint moves, with the moment about that center. Both include starts and stops. The part that holds the joint gets the opposite, turned by the joint's value at that time (print `joints["Shoulder"].value` in `control`; on a slide, the point has also moved by it). About the axis, or along a slide, teeth and belts pass it by: with `follows`, leave out the moment about the axis (on a slide, the force along it), except friction and a stop; for the joint it follows, count only the motor's `torque`, friction, and a stop. Add what teeth or a belt push, also with `from_run`: torque divided by the pitch radius, times 1.06 for teeth of 20°.

## Heat

In still air a part about as warm everywhere gets watts / (h × outer area in m²) warmer than the room. h is 5 to 10 W/m²K: judge with 5. `inspect` gives the area of all faces, also those inside. Ask for the watts: room temperature plus that rise must stay under `bd_materials.resolve(name).material.max_service_temp.min`, in °C (wood, paper, and textile have none). This leaves out hot spots, sun, a closed case, and heat that flows into other parts.
