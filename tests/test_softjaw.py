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


def arc(center, rad, a0, a1, n=8):
    """Circular arc from angle a0 to a1 (degrees, CCW if a1 > a0) as a segment with sample points."""
    def pt(a):
        return (center[0] + rad * math.cos(math.radians(a)), center[1] + rad * math.sin(math.radians(a)))
    sgn = 1 if a1 > a0 else -1
    def tan(a):
        return (-math.sin(math.radians(a)) * sgn, math.cos(math.radians(a)) * sgn)
    pts = [pt(a0 + (a1 - a0) * k / n) for k in range(n + 1)]
    return (pt(a0), pt(a1), tan(a0), tan(a1), pts)


def with_points(segs):
    """Line segments with their two ends as sample points."""
    return [s + ([s[0], s[1]],) for s in segs]


class CurvedAndConcaveTests(unittest.TestCase):
    R = 0.1

    def d_shape(self, ccw=True):
        # Flat side along x = 0 from (0,-1) up to (0,1), half circle bulging to -x back down.
        line = ((0, -1), (0, 1), (0, 1), (0, 1))
        half = arc((0, 0), 1.0, 90, 270)
        loop = [line, half[:4]]
        return loop if ccw else [S._rev(sg) for sg in reversed(loop)]

    def test_d_shape_winding_counts_the_arc(self):
        self.assertAlmostEqual(S.signed_area(self.d_shape()), math.pi / 2, places=6)
        self.assertAlmostEqual(S.signed_area(self.d_shape(False)), -math.pi / 2, places=6)

    def test_d_shape_gets_two_reliefs_either_direction(self):
        for ccw in (True, False):
            loop = self.d_shape(ccw)
            self.assertEqual(len(S.reliefs(loop, self.R)), 2)
            self.assertEqual(len(S.relief_details(loop, self.R)), 2)

    def test_slot_with_two_arcs_has_no_reliefs(self):
        # Obround: straight sides joined by tangent half circles -> no sharp corners.
        loop = [((0, 0), (2, 0), (1, 0), (1, 0)), arc((2, 0.5), 0.5, -90, 90)[:4],
                ((2, 1), (0, 1), (-1, 0), (-1, 0)), arc((0, 0.5), 0.5, 90, 270)[:4]]
        self.assertGreater(S.signed_area(loop), 0)
        self.assertEqual(S.reliefs(loop, self.R), [])

    def test_polygon_area_unchanged_for_straight_lines(self):
        sq = S.chain(lines([(0, 0), (2, 0), (2, 1), (0, 1)]))
        self.assertAlmostEqual(S.signed_area(sq), 2.0)

    def test_l_and_u_outlines_keep_their_order(self):
        L = [(0, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)]
        U = [(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (1, 1), (1, 3), (0, 3)]
        for shape in (L, U):
            segs = with_points(lines(shape))
            mixed = [segs[2], S._rev(segs[0][:4]) + ([segs[0][1], segs[0][0]],)] + segs[3:] + [segs[1]]
            chained, poly = S.chain_points(mixed)
            self.assertEqual(len(chained), len(shape))
            self.assertEqual(len(poly), len(shape))
            # The outline visits the corners in order (either direction), starting anywhere.
            k = shape.index(tuple(poly[0]))
            fwd = [shape[(k + i) % len(shape)] for i in range(len(shape))]
            back = [shape[(k - i) % len(shape)] for i in range(len(shape))]
            self.assertIn([tuple(p) for p in poly], (fwd, back))

    def test_post_in_u_opening_is_outside_the_part(self):
        U = [(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (1, 1), (1, 3), (0, 3)]
        _, poly = S.chain_points(with_points(lines(U)))
        self.assertFalse(S.inside((1.5, 2.0), poly))     # in the U's opening
        self.assertTrue(S.inside((0.5, 2.0), poly))      # in a leg
        self.assertTrue(S.inside((1.5, 0.5), poly))      # in the base

    def test_concave_l_reliefs_only_on_convex_corners(self):
        L = [(0, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)]
        self.assertEqual(len(S.reliefs(S.chain(lines(L)), self.R)), 5)


class JawGapTests(unittest.TestCase):
    KSC3_A, KSC3_B = (0.8, 4.76), (4.74, 8.7)        # KSC3 125 jaw positions A and B

    def test_auto_is_about_half_the_part(self):
        self.assertAlmostEqual(S.auto_gap(2.413, self.KSC3_A), 1.143)       # .95 in part -> .45 in
        self.assertAlmostEqual(S.auto_gap(5.0, self.KSC3_A, step=0.1), 2.5)

    def test_auto_follows_the_jaw_position(self):
        self.assertAlmostEqual(S.auto_gap(7.62, self.KSC3_A), 3.81)         # 3 in part
        self.assertAlmostEqual(S.auto_gap(7.62, self.KSC3_B), 4.84)         # B can't close to 1.5 in
        self.assertAlmostEqual(S.auto_gap(12.0, self.KSC3_A), 4.66)         # A can't open to half

    def test_auto_narrow_part_and_no_range(self):
        self.assertAlmostEqual(S.auto_gap(1.3, self.KSC3_A), 0.8)           # keeps all the jaw it can
        self.assertAlmostEqual(S.auto_gap(2.413), 1.143)
        self.assertGreater(S.auto_gap(0.2), 0.0)

    def test_auto_always_passes_the_check_when_a_gap_exists(self):
        for clamp in (self.KSC3_A, self.KSC3_B, None):
            for k in range(1, 200):
                w = k * 0.0833
                if clamp and w <= clamp[0] + 1e-6:
                    continue
                self.assertIsNone(S.check_gap(S.auto_gap(w, clamp), w, clamp)[0], (w, clamp))

    def test_check(self):
        self.assertEqual(S.check_gap(1.143, 2.413, self.KSC3_A), (None, None))
        self.assertIn('8.0 mm to 47.6 mm', S.check_gap(0.1, 2.413, self.KSC3_A)[0])
        self.assertIn('as wide as the part', S.check_gap(2.54, 2.413, self.KSC3_A)[0])
        self.assertIn('only close to 47.4 mm', S.check_gap(4.8, 2.413, self.KSC3_B)[0])
        err, warn = S.check_gap(2.2, 2.413, self.KSC3_A)
        self.assertIsNone(err)
        self.assertIn('under each side', warn)
        self.assertIsNotNone(S.check_gap(0.1, None, self.KSC3_A)[0])        # Soft Jaws: range only

    def test_check_only_offers_0_where_0_works(self):
        for gap, width in ((0.1, 2.413), (2.54, 2.413)):
            self.assertIn('0 to let QuickStack pick it', S.check_gap(gap, width, self.KSC3_A)[0])
            err = S.check_gap(gap, width, self.KSC3_A, auto=False)[0]
            self.assertNotIn('QuickStack', err)
            self.assertTrue(err.endswith(('in that range.', 'smaller gap.')), err)

    def test_a_range_that_may_be_wrong_only_warns(self):
        """KSC3 soft jaws cut at 5 mm, not measured yet: they still have the hard jaw's 8.3 to 78."""
        hard = (0.83, 7.8)
        self.assertIsNotNone(S.check_gap(0.5, 2.413, hard)[0])
        err, warn = S.check_gap(0.5, 2.413, hard, unsure=True)
        self.assertIsNone(err)
        self.assertIn('5.0 mm is outside the vise\'s clamping range (8.3 mm to 78.0 mm)', warn)
        self.assertEqual(S.check_gap(1.143, 2.413, hard, unsure=True), (None, None))
        self.assertIn('as wide as', S.check_gap(2.5, 2.413, hard, unsure=True)[0])    # wrong on any vise
        err, warn = S.check_gap(0.5, 0.8, hard, unsure=True)
        self.assertIsNone(err)
        self.assertIn('outside', warn)
        self.assertIn('under each side', warn)

    def test_auto_gap_on_a_part_the_doubtful_range_rules_out(self):
        gap = S.auto_gap(0.8, (0.83, 7.8), unsure=True)
        self.assertLess(gap, 0.8)
        self.assertIsNone(S.check_gap(gap, 0.8, (0.83, 7.8), unsure=True)[0])
        self.assertAlmostEqual(S.auto_gap(2.413, (0.83, 7.8), unsure=True), S.auto_gap(2.413, (0.83, 7.8)))

    def test_start_gap(self):
        self.assertEqual(S.start_gap({'op2_gap': 1.5, 'op2_gap_set': True}, 'op2', True), 1.5)
        self.assertIsNone(S.start_gap({'op2_gap': 1.5, 'op2_gap_set': False}, 'op2', True))
        old = {'softjaw': {'opening_cm': 2.0}}                              # cut before Orient had the gap
        self.assertEqual(S.start_gap(old, 'op2', True), 2.0)
        self.assertIsNone(S.start_gap(old, 'op3', True))
        self.assertIsNone(S.start_gap(old, 'op2', False))                   # New From Job
        self.assertIsNone(S.start_gap(None, 'op2', True))
