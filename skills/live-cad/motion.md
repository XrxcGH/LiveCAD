# Make it move

Give everything that moves in the real machine a joint, with its real limits, as you build it:

```python
arm = Compound(label="ARM-200 Upper Arm", children=[plate, tube, motor])
hinge(arm, Axis((0, 0, 400), (0, 1, 0)), "Shoulder", limits=(-30, 110))
hinge(gear, Axis((36, 0, 0), (0, 0, 1)), "Second Gear", follows=("Motor", -18 / 54))
```

- Nest the tree as the machine moves: the forearm inside the upper arm, so that the shoulder carries the elbow. `on="Shoulder"` says it when the tree does not.
- Build the model with every joint at 0. The checks move each joint through its limits, the others at 0, and name what collides and where.
- Joints that collide only in some poses need your own look: `pose({"Shoulder": 90, "Elbow": -120})` in `run`, then `measure`. Go through every pose the machine will really use.
- `view(pose={...})` shows a pose to the person, who can also drag a part that a joint moves, or use its slider in the Motion panel.
