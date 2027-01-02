# keep

Keep a part until its own source changes, so that editing one plate does not rebuild a whole machine.

    from keep import kept

    @kept
    def side_plate(width, rib):
        ...
        return part

    screw = kept(lambda size, length: SocketHeadCapScrew(size, length))

A call returns a copy of the kept result while its code, globals, imports and arguments are unchanged: what it
reads from a file, the clock or a random number is not noticed, and its side effects do not happen again.
Make only the shape in it. Set label, material, process, drawing, order, mass limit and study on what
it returns: changing one then builds no shape. Results stay in memory and on disk.

- `kept(function)`: Call `function` again only when something it depends on has changed. See the module's docstring.
