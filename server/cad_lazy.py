"""Import build123d without what it rarely needs: that alone took half of a worker's start.

Each name below is only called, never subclassed or compared, so a stand-in can load the real one at its first use.
"""
import functools
import importlib
import sys
import types

RARE = {"scipy.optimize": ("minimize", "minimize_scalar"), "scipy.spatial": ("ConvexHull", "Voronoi"),
        "scipy.integrate": ("quad",), "sklearn.cluster": ("DBSCAN",),
        "IPython.lib.pretty": ("RepresentationPrinter", "pretty"), "requests": ()}


def real(module, name):
    if name.startswith("__"):  # the import system asks for these while the stand-in is still in place
        raise AttributeError(name)
    return getattr(importlib.import_module(module), name)


class Late:
    """Stands in for one name of a module that is not imported yet."""

    def __init__(self, module, name):
        self.where = module, name

    def __call__(self, *args, **kwargs):
        return real(*self.where)(*args, **kwargs)


stand_ins = {}
for module, names in RARE.items():
    if module not in sys.modules:
        stand_ins[module] = sys.modules[module] = types.ModuleType(module)
        for name in names:
            setattr(stand_ins[module], name, Late(module, name))
        stand_ins[module].__getattr__ = functools.partial(real, module)
try:
    import build123d  # noqa: F401
finally:
    for module, stand_in in stand_ins.items():  # from here on, everyone who asks gets the real one
        if sys.modules.get(module) is stand_in:
            del sys.modules[module]
