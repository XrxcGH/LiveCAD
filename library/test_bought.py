import unittest

from build123d import *

from bought import (AXIAL, BORES, FLANGES, RADIAL, SHAFTS, bearing, bearing_size, bearings, bore_groove, bore_ring,, nema_mount
                    dowel_pin, shaft_groove, shaft_ring)


def size(shape):
    box = shape.bounding_box()
    return box.size.X, box.size.Y, box.size.Z


def volume(shapes):
    return 0 if shapes is None else sum(s.volume for s in getattr(shapes, "solids", lambda: shapes)())


def triangles(shape):
    """As the server meshes it."""
    deflection = min(max(0.001 * shape.bounding_box().diagonal, 0.01), 0.5)
    return len(shape.tessellate(deflection, 0.3)[1])


class Bearings(unittest.TestCase):
    def test_every_size(self):
        for name in [*RADIAL, *AXIAL]:
            for closed in (True, False):
                if name in AXIAL and not closed:
                    continue
                with self.subTest(name=name, closed=closed):
                    made = bearing(name, closed)
                    d, D, B = bearing_size(name, closed)
                    across = FLANGES[name][0] if name in FLANGES else D
                    for got, want in zip(size(made), (across, across, B)):
                        self.assertAlmostEqual(got, want, places=3)
                    self.assertTrue(made.is_valid)
                    self.assertEqual(len(made.solids()), 1)
                    full = 0.785398 * (across ** 2 - d ** 2) * B
                    self.assertTrue(0.3 * 0.785398 * (D ** 2 - d ** 2) * B < made.volume < full)
                    self.assertEqual(made.process, "bought")
                    self.assertFalse(made.is_inside((0, 0, 0)))

    def test_labels_and_flange(self):
        self.assertEqual(bearing(608).label, "608 Ball Bearing")
        self.assertEqual(bearing("51104").label, "51104 Thrust Bearing")
        flanged = bearing("f688")
        self.assertTrue(flanged.is_inside((8.7, 0, -2)))
        self.assertFalse(flanged.is_inside((8.7, 0, 2)))

    def test_find_by_bore(self):
        self.assertIn("6804", bearings(bore=20))
        self.assertIn("51104", bearings(bore=20))
        self.assertNotIn("608", bearings(bore=20))
        self.assertEqual(bearings(bore=8, outer=22), ["608", "F608"])
        self.assertEqual(bearing_size("R8"), (12.7, 28.575, 7.938))
        self.assertEqual(bearing_size("R8", closed=False), (12.7, 28.575, 6.35))

    def test_mesh_is_light(self):
        for name in ("623", "6004", "6310", "F688", "R16", "51108"):
            for closed in (True, False):
                self.assertLess(triangles(bearing(name, closed)), 2000, (name, closed))


class Rings(unittest.TestCase):
    def fitted(self, ring, cutter, stock, row, diameter):
        seat, width, thickness, clearance = row
        self.assertTrue(ring.is_valid)
        self.assertEqual(len(ring.solids()), 1)
        self.assertGreater(ring.volume, 0)
        self.assertAlmostEqual(size(ring)[2], thickness, places=4)
        self.assertAlmostEqual(size(cutter)[2], width, places=4)
        grooved = stock - cutter
        self.assertLess(volume(ring.intersect(grooved)), 1e-4)
        self.assertLess(triangles(ring), 2000)

    def test_shafts(self):
        for d, row in SHAFTS.items():
            with self.subTest(d=d):
                ring = shaft_ring(d)
                self.fitted(ring, shaft_groove(d), Solid.make_cylinder(d / 2, 10, Plane((0, 0, -5))), row, d)
                radii = [Vector(v.X, v.Y, 0).length for v in ring.vertices()]
                self.assertAlmostEqual(min(r for r in radii), row[0] / 2, delta=0.02 * d)
                sunk = volume(ring.intersect(Solid.make_cylinder(d / 2, 10, Plane((0, 0, -5)))))
                self.assertTrue(0 < sunk < 0.7 * ring.volume)  # in the groove, and standing above the shaft
                self.assertLess(ring.bounding_box().max.Y, row[3] / 2)

    def test_bores(self):
        for D, row in BORES.items():
            with self.subTest(D=D):
                ring = bore_ring(D)
                housing = (Solid.make_cylinder(D / 2 + 8, 10, Plane((0, 0, -5)))
                           - Solid.make_cylinder(D / 2, 10, Plane((0, 0, -5))))
                self.fitted(ring, bore_groove(D), housing, row, D)
                inside = volume(ring.intersect(Solid.make_cylinder(D / 2, 10, Plane((0, 0, -5)))))
                self.assertTrue(0.3 * ring.volume < inside < ring.volume)  # standing in the bore, and in the groove
                self.assertLessEqual(size(ring)[1], row[0] + 1e-6)


class Pins(unittest.TestCase):
    def test_dowel(self):
        pin = dowel_pin(6, 24)
        for got, want in zip(size(pin), (6, 6, 24)):
            self.assertAlmostEqual(got, want, places=4)
        self.assertTrue(pin.is_valid)
        self.assertTrue(0.95 * 678 < pin.volume < 678.6)
        with self.assertRaisesRegex(ValueError, "above 0"):
            dowel_pin(6, 0)


class Motors(unittest.TestCase):
    def test_nema_mounting_sizes(self):
        self.assertEqual([(nema_mount(n)["spacing"], nema_mount(n)["pilot"]) for n in (17, 23, 34)],
                         [(31.0, 22.0), (47.14, 38.1), (69.6, 73.03)])
        with self.assertRaisesRegex(ValueError, "17, 23, or 34"):
            nema_mount(42)


class Unknown(unittest.TestCase):
    def test_near_names(self):
        for call, near in ((lambda: bearing("6011"), "6010"), (lambda: bearing_size("F6805"), "F6804"),
                           (lambda: shaft_ring(21), "20, 22"), (lambda: shaft_groove(48), "45, 50"),
                           (lambda: bore_ring(15), "16, 17, 18"), (lambda: bore_groove(100), "80, 85, 90")):
            with self.assertRaisesRegex(ValueError, near):
                call()


if __name__ == "__main__":
    unittest.main()
