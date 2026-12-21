import math
import unittest

from qs import orient as o


def close(a, b, tol=1e-9):
    return all(abs(x - y) < tol for x, y in zip(a, b))


class OrientationTests(unittest.TestCase):
    def test_bottom_face_down_is_identity(self):
        r = o.from_picks(down=(0, 0, -1), x_dir=(1, 0, 0))
        self.assertTrue(r.is_identity())

    def test_side_face_down(self):
        # Part's -Y face goes on the jaws: part +Y must end up as world +Z.
        r = o.from_picks(down=(0, -1, 0), x_dir=(1, 0, 0))
        self.assertTrue(close(r.apply((0, 1, 0)), (0, 0, 1)))
        self.assertTrue(close(r.apply((1, 0, 0)), (1, 0, 0)))
        self.assertTrue(close(r.apply((0, 0, 1)), (0, -1, 0)))  # right-handed

    def test_up_pick_matches_down_pick(self):
        a = o.from_picks(down=(0, 0, 1), x_dir=(0, 1, 0))
        b = o.from_picks(up=(0, 0, -1), x_dir=(0, 1, 0))
        self.assertEqual(a.rows, b.rows)

    def test_x_dir_is_projected(self):
        r = o.from_picks(down=(0, 0, -1), x_dir=(1, 0, 5))
        self.assertTrue(r.is_identity())

    def test_x_parallel_to_up_rejected(self):
        with self.assertRaises(o.OrientationError):
            o.from_picks(down=(0, 0, -1), x_dir=(0, 0, 3))

    def test_needs_exactly_one_face(self):
        with self.assertRaises(o.OrientationError):
            o.from_picks()
        with self.assertRaises(o.OrientationError):
            o.from_picks(down=(0, 0, -1), up=(0, 0, 1))

    def test_fallback_x_when_part_x_is_up(self):
        r = o.from_picks(down=(-1, 0, 0))
        self.assertTrue(close(r.apply((1, 0, 0)), (0, 0, 1)))
        self.assertTrue(close(r.apply((0, 1, 0)), (1, 0, 0)))

    def test_rows_are_orthonormal(self):
        r = o.from_picks(down=(0.3, -0.5, -0.8), x_dir=(1, 0.2, 0))
        for a in r.rows:
            self.assertAlmostEqual(o.length(a), 1.0)
        self.assertAlmostEqual(o.dot(r.x_p, r.y_p), 0.0)
        self.assertTrue(close(o.cross(r.x_p, r.y_p), r.z_p))

    def test_quarter_turn_ccw(self):
        r = o.IDENTITY.turned(1)
        # Turning CCW from above: part +X now points along world +Y.
        self.assertTrue(close(r.apply((1, 0, 0)), (0, 1, 0)))
        self.assertEqual(o.IDENTITY.turned(4).rows, o.IDENTITY.rows)
        self.assertEqual(o.IDENTITY.turned(-1).rows, o.IDENTITY.turned(3).rows)

    def test_flip(self):
        r = o.IDENTITY.flipped()
        self.assertTrue(close(r.apply((0, 0, 1)), (0, 0, -1)))
        self.assertEqual(r.flipped().rows, o.IDENTITY.rows)

    def test_matrix16(self):
        m = o.IDENTITY.turned(1).matrix16((1, 2, 3))
        self.assertEqual(len(m), 16)
        self.assertEqual(m[3], 1)
        self.assertEqual(m[7], 2)
        self.assertEqual(m[15], 1.0)


class StockTests(unittest.TestCase):
    def test_no_allowance(self):
        p = o.plan_stock((0, 0, 0), (4, 2, 1), o.StockRule())
        self.assertEqual(p.size, (4, 2, 1))
        self.assertEqual(p.part_offset, (-2, -1, 0))

    def test_allowance_and_rounding(self):
        rule = o.StockRule(xy=0.1, top=0.2, bottom=0.5, round_to=0.5)
        p = o.plan_stock((10, 10, 10), (13.9, 11.0, 12.0), rule)
        self.assertTrue(close(p.size, (4.5, 1.5, 3.0)))
        self.assertAlmostEqual(p.face_top, 0.2)
        self.assertAlmostEqual(p.face_bottom, 0.8)   # rounding extra goes under the part
        self.assertTrue(close(p.part_offset, (-1.95, -0.5, 0.8)))

    def test_exact_size_not_bumped_by_float_noise(self):
        rule = o.StockRule(round_to=0.3175)
        p = o.plan_stock((0, 0, 0), (0.3175 * 7, 1, 1), rule)
        self.assertAlmostEqual(p.size[0], 0.3175 * 7)

    def test_seat_translation_puts_part_in_stock(self):
        rule = o.StockRule(xy=0.2, top=0.1, bottom=0.3)
        lo, hi = (5, -3, 7), (9, 1, 9)
        p = o.plan_stock(lo, hi, rule)
        t = o.seat_translation(lo, p)
        new_lo = tuple(lo[i] + t[i] for i in range(3))
        new_hi = tuple(hi[i] + t[i] for i in range(3))
        self.assertTrue(close(new_lo, (-2, -2, 0.3)))
        self.assertTrue(close(new_hi, (2, 2, 2.3)))
        self.assertAlmostEqual(new_hi[2] + p.face_top, p.size[2])

    def test_rotated_corners_to_stock(self):
        # 4x2x1 block stood on its end: X length becomes the height.
        r = o.from_picks(down=(-1, 0, 0), x_dir=(0, 1, 0))
        lo, hi = o.extents(r.apply(c) for c in o.box_corners((0, 0, 0), (4, 2, 1)))
        p = o.plan_stock(lo, hi, o.StockRule())
        self.assertTrue(close(sorted(p.size), (1, 2, 4)))
        self.assertAlmostEqual(p.size[2], 4)

    def test_negative_allowance_rejected(self):
        with self.assertRaises(ValueError):
            o.StockRule(xy=-1)


if __name__ == '__main__':
    unittest.main()


class StockModeTests(unittest.TestCase):
    LO, HI = (0, 0, 0), (4, 2, 1)

    def test_fixed_box(self):
        p = o.plan_fixed_box(self.LO, self.HI, (5, 3, 2), 0.05)
        t = o.seat_translation(self.LO, p)
        self.assertEqual(p.size, (5, 3, 2))
        self.assertAlmostEqual(p.face_top, 0.05)
        self.assertAlmostEqual(p.face_bottom, 2 - 1 - 0.05)
        self.assertTrue(close(o.sub(self.HI, o.scale(t, -1)), (2, 1, 1.95)))     # part top .05 below stock top
        with self.assertRaises(ValueError):
            o.plan_fixed_box(self.LO, self.HI, (3, 3, 2), 0.05)

    def test_relative_cylinder_lying_along_x(self):
        p = o.plan_cylinder(self.LO, self.HI, o.AXIS_X, radial=0.1, ends=0.2)
        d = (2 ** 2 + 1 ** 2) ** 0.5 + 0.2
        self.assertAlmostEqual(p.diameter, d)
        self.assertAlmostEqual(p.length, 4.4)
        self.assertEqual((p.shape, p.size[1]), ('cyl', p.diameter))            # jaws close on the diameter
        self.assertAlmostEqual(p.part_offset[2] + 0.5, d / 2)                   # part centred on the axis

    def test_fixed_cylinder_standing(self):
        p = o.plan_cylinder(self.LO, self.HI, o.AXIS_Z, top=0.05, diameter=5.0, length=2.0)
        self.assertEqual(p.size, (5.0, 5.0, 2.0))
        self.assertAlmostEqual(p.face_top, 0.05)
        with self.assertRaises(ValueError):
            o.plan_cylinder(self.LO, self.HI, o.AXIS_Z, diameter=4.0, length=2.0)   # diagonal 4.47

    def test_fixed_start_box_rounds_up_and_fits(self):
        lo, hi = (0, 0, 0), (7.62 + 0.05, 5.08 - 0.3, 2.0)          # 3.02" x 1.88" x .787"
        s = o.fixed_start(lo, hi, o.MODE_FIX_BOX, top=0.127, round_to=0.635)   # .050 top, 1/4" step
        self.assertAlmostEqual(s['fx'], 8.255)                       # 3.25"
        self.assertAlmostEqual(s['fy'], 5.08)                        # 2.00"
        self.assertAlmostEqual(s['fz'], 2.54)                        # .787 + .050 -> 1.00"
        p = o.plan_fixed_box(lo, hi, (s['fx'], s['fy'], s['fz']), 0.127)   # the start always fits
        self.assertAlmostEqual(p.face_top, 0.127)
        s = o.fixed_start(lo, hi, o.MODE_FIX_BOX, top=0.127, under=0.3, round_to=0.635)
        self.assertGreaterEqual(o.plan_fixed_box(lo, hi, (s['fx'], s['fy'], s['fz']), 0.127).face_bottom, 0.3)
        self.assertAlmostEqual(o.fixed_start(lo, hi, o.MODE_FIX_BOX)['fx'], 7.67)   # no step: exact

    def test_fixed_start_cylinder(self):
        s = o.fixed_start(self.LO, self.HI, o.MODE_FIX_CYL, o.AXIS_X, round_to=0.5)
        self.assertEqual((s['cdia'], s['clen']), (2.5, 4.0))         # diagonal 2.236 -> 2.5
        s = o.fixed_start(self.LO, self.HI, o.MODE_FIX_CYL, o.AXIS_Z, top=0.05, round_to=0.5)
        self.assertEqual((s['cdia'], s['clen']), (4.5, 1.5))         # diagonal 4.47, 1 + .05
        o.plan_cylinder(self.LO, self.HI, o.AXIS_Z, top=0.05, diameter=s['cdia'], length=s['clen'])
        self.assertEqual(o.fixed_start(self.LO, self.HI, o.MODE_REL_BOX), {})

    def test_from_solid(self):
        p = o.plan_solid(self.LO, self.HI, (-0.5, -0.25, -0.3), (4.5, 2.25, 1.2))
        self.assertTrue(close(p.size, (5.0, 2.5, 1.5)))
        t = o.seat_translation(self.LO, p)
        self.assertTrue(close(t, (-2.0, -1.0, 0.3)))          # solid's bottom centre lands on FM_Stock
        with self.assertRaises(ValueError):
            o.plan_solid(self.LO, self.HI, (0.5, 0, 0), (4.5, 2, 1))
