import math
import unittest

from qs import softjaw as S


def lines(pts):
    """Closed polygon as line segments."""
    segs = []
    for k in range(len(pts)):
        a, b = pts[k], pts[(k + 1) % len(pts)]
        d = (b[0] - a[0], b[1] - a[1])
        segs.append((a, b, d, d))
    return segs


def r(p):
    return tuple(round(c, 6) + 0.0 for c in p)


class ReliefTests(unittest.TestCase):
    R = 0.1

    def test_square_gets_four_reliefs_outside_each_corner(self):
        c = S.reliefs(S.chain(lines([(0, 0), (2, 0), (2, 1), (0, 1)])), self.R)
        self.assertEqual(len(c), 4)
        d = self.R / math.sqrt(2)
        self.assertIn(r((2 - d, d)), [r(p) for p in c])           # inside the pocket, on the bisector
        for p in c:                                                # each circle passes through its tip
            tip = min([(0, 0), (2, 0), (2, 1), (0, 1)], key=lambda q: math.hypot(q[0] - p[0], q[1] - p[1]))
            self.assertAlmostEqual(math.hypot(tip[0] - p[0], tip[1] - p[1]), self.R)

    def test_clockwise_loop_same_answer(self):
        cw = S.reliefs(S.chain(lines([(0, 0), (0, 1), (2, 1), (2, 0)])), self.R)
        ccw = S.reliefs(S.chain(lines([(0, 0), (2, 0), (2, 1), (0, 1)])), self.R)
        self.assertEqual(sorted(r(p) for p in cw), sorted(r(p) for p in ccw))

    def test_l_shape_inside_corner_needs_nothing(self):
        L = [(0, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)]
        c = S.reliefs(S.chain(lines(L)), self.R)
        self.assertEqual(len(c), 5)                                # the (1,1) corner is concave
        self.assertNotIn(r((1 - self.R / math.sqrt(2), 1 - self.R / math.sqrt(2))), [r(p) for p in c])

    def test_rounded_corner_is_left_alone(self):
        # Square with one corner replaced by a tangent arc (approximated by its end tangents).
        segs = [((0, 0), (1.5, 0), (1, 0), (1, 0)),
                ((1.5, 0), (2, 0.5), (1, 0), (0, 1)),                # arc: tangent in, tangent out
                ((2, 0.5), (2, 1), (0, 1), (0, 1)),
                ((2, 1), (0, 1), (-1, 0), (-1, 0)),
                ((0, 1), (0, 0), (0, -1), (0, -1))]
        self.assertEqual(len(S.reliefs(S.chain(segs), self.R)), 3)

    def test_chain_fixes_reversed_segments(self):
        segs = lines([(0, 0), (2, 0), (2, 1), (0, 1)])
        segs[1] = S._rev(segs[1])
        segs = [segs[2], segs[0], segs[3], segs[1]]
        loop = S.chain(segs)
        for a, b in zip(loop, loop[1:] + loop[:1]):
            self.assertAlmostEqual(math.hypot(a[1][0] - b[0][0], a[1][1] - b[0][1]), 0)

    def test_relief_radius(self):
        self.assertAlmostEqual(S.relief_radius(0.0625 * 2.54), (0.15875 + 0.0102) / 2)


class DogBoneAndLevelTests(unittest.TestCase):
    def test_dog_bone_undercuts_both_walls(self):
        r_ = 0.1
        c = S.reliefs(S.chain(lines([(0, 0), (2, 0), (2, 1), (0, 1)])), r_)
        cx, cy = [p for p in c if p[0] > 1 and p[1] < 0.5][0]
        self.assertGreater(cx + r_, 2.0)             # past the right wall
        self.assertLess(cy - r_, 0.0)                # past the bottom wall
        self.assertAlmostEqual(math.hypot(2 - cx, cy), r_)   # edge through the tip

    def test_levels_flat_bottom(self):
        lv = S.levels(1.0, 1.0, 3)
        self.assertEqual(len(lv), 3)
        self.assertTrue(all(f == 1.0 for _, f in lv))
        self.assertTrue(all(0 < d < 1.0 for d, _ in lv))

    def test_levels_with_boss(self):
        lv = S.levels(1.0, 1.5, 2, clearance=0.02)
        self.assertEqual([f for _, f in lv], [1.0, 1.0, 1.25, 1.52])
        self.assertTrue(all(1.0 < d < 1.5 for d, _ in lv[2:]))
        with self.assertRaises(ValueError):
            S.levels(0.0, 0.5, 2)


class DetailTests(unittest.TestCase):
    def test_cusps_on_both_walls(self):
        d = S.relief_details(S.chain(lines([(0, 0), (2, 0), (2, 1), (0, 1)])), 0.1)
        self.assertEqual(len(d), 4)
        c, cusps = [x for x in d if x[0][0] > 1 and x[0][1] < 0.5][0]
        got = sorted(r(p) for p in cusps)
        q = 0.1 * math.sqrt(2)
        self.assertEqual(got, sorted([r((2 - q, 0)), r((2, q))]))     # r*sqrt2 along each wall

    def test_tight_round_corner_gets_a_bone(self):
        rho = 0.02                                                      # smaller than the 0.1 tool radius
        k = rho * (1 - 1 / math.sqrt(2))
        segs = [((0, 0), (2 - rho, 0), (1, 0), (1, 0)),
                ((2 - rho, 0), (2, rho), (1, 0), (0, 1)),               # quarter arc
                ((2, rho), (2, 1), (0, 1), (0, 1)),
                ((2, 1), (0, 1), (-1, 0), (-1, 0)),
                ((0, 1), (0, 0), (0, -1), (0, -1))]
        d = S.relief_details(S.chain(segs), 0.1)
        self.assertEqual(len(d), 4)
        tips = [x for x in d if x[0][0] > 1 and x[0][1] < 0.5]
        self.assertEqual(len(tips), 1)
        c = tips[0][0]
        self.assertAlmostEqual(math.hypot(2 - c[0], c[1]), 0.1)        # from the virtual tip (2, 0)
        big = [((0, 0), (1.5, 0), (1, 0), (1, 0)), ((1.5, 0), (2, 0.5), (1, 0), (0, 1)),
               ((2, 0.5), (2, 1), (0, 1), (0, 1)), ((2, 1), (0, 1), (-1, 0), (-1, 0)),
               ((0, 1), (0, 0), (0, -1), (0, -1))]
        self.assertEqual(len(S.relief_details(S.chain(big), 0.1)), 3)  # R0.5 fits the tool


class CornerClearanceTests(unittest.TestCase):
    def test_relief_clears_the_tip(self):
        r_, cl = 0.1, 0.0254
        d = S.relief_details(S.chain(lines([(0, 0), (2, 0), (2, 1), (0, 1)])), r_, clearance=cl)
        c, cusps = [x for x in d if x[0][0] > 1 and x[0][1] < 0.5][0]
        self.assertAlmostEqual(r_ - math.hypot(2 - c[0], c[1]), cl)   # edge .010" past the corner tip
        for q in cusps:                                                 # cusps still on the walls
            self.assertAlmostEqual(math.hypot(q[0] - c[0], q[1] - c[1]), r_)
