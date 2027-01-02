# gears

Involute gears for hobbing, shaping, or broaching. Millimeters and degrees.

A gear lies from Z=0 to its width, its axis on Z, with a tooth centered on +X. A positive helix angle is a right
hand; with a helix, the module and the pressure angle are those of the cutter. `backlash` thins each tooth by that
much on the pitch circle. Each gear is one solid with the process "gear": give it a label and a material.

- `spur(module, teeth, width, bore=0, pressure_angle=20, shift=0, helix=0, backlash=0, hub=None, keyway=None)`: External gear. `shift` is the profile shift x module; under 17 teeth at 0 shift are undercut, as hobbed. `hub` is (diameter, length) on the +Z face. `keyway` is (width, depth into the hub from the bore), on +X, to be broached: DIN 6885 has the sizes.
- `ring(module, teeth, width, outer=None, pressure_angle=20, shift=0, helix=0, backlash=0)`: Ring gear, teeth inside, to be shaped or broached; a space is centered on +X. `outer` is the outside diameter.
- `rack(module, teeth, width, height=None, pressure_angle=20, helix=0, backlash=0)`: Straight rack along +X from 0, pitch line on Y=0, teeth toward +Y, `height` from the back to the tips. A gear meshes with its axis at (n x pitch, pitch radius + shift x module), turned -90 degrees; the pitch is pi x module / cos(helix). With a helix the ends run along the teeth.
- `pair(a, b)`: (center distance, angle) for gear `a` as built and `b`, a gear or a ring: move `b` to X = distance, or to X = -distance for a ring, and turn it by the angle about its own axis. No backlash but that of the teeth.
- `contact(a, b)`: (contact ratio, warnings) of pinion `a` with a gear, a ring, or a rack `b`, at the distance of `pair`. A warning says that the ratio is under 1.2, that it is lower than given because a gear is undercut, or that the pair interferes.
