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
        self.assertEqual(len(lv), 5)                 # just inside both ends, and three between
        self.assertTrue(all(f == 1.0 for _, f in lv))
        self.assertTrue(all(0 < d < 1.0 for d, _ in lv))

    def test_levels_with_boss(self):
        lv = [(d, f) for d, f in S.levels(1.0, 1.5, 2, clearance=0.02) if d > 1.0]
        # Each outline goes down to where the next one takes over; clearance under the tip.
        self.assertEqual([round(f, 6) for _, f in lv], [1.125, 1.375, 1.499, 1.52])
        self.assertTrue(all(d < 1.5 for d, _ in lv))
        with self.assertRaises(ValueError):
            S.levels(0.0, 0.5, 2)

    def test_levels_boss_step_has_clearance(self):
        lv = S.levels(1.0, 2.0, 1, clearance=0.02, changes=[1.2])
        self.assertAlmostEqual(dict(lv)[1.2 - S.EDGE], 1.22)
        self.assertAlmostEqual(lv[-1][1], 2.02)


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


class ShapeChangeTests(unittest.TestCase):
    """The user's sample part, "Quickstack softjaw test" (inches in the file, cm here): held 1.000"
    deep, a .738 x .319 neck down to .750" and a 1.700 x .700 flange below it."""
    NECK = [(x * 2.54, y * 2.54) for x, y in rect(.112, -.115, .85, .203)]
    FLANGE = [(x * 2.54, y * 2.54) for x, y in rect(-.85, -.35, .85, .35)]

    def plan(self, slices, flange_at=0.75):
        lv = S.levels(2.54, 2.54, slices, changes=[-1.905, 2.54 * flange_at, 2.54])
        out = [([self.FLANGE if d > 2.54 * flange_at else self.NECK], f) for d, f in lv]
        return lv, out, S.needed(out)

    def test_flange_is_found_with_one_section(self):
        lv, secs, keep = self.plan(1)
        self.assertEqual([secs[i] for i in keep], [([self.FLANGE], 2.54)])     # one clean pocket

    def test_thin_flange_is_found(self):
        for slices in (1, 3, 9):
            lv, secs, keep = self.plan(slices, flange_at=0.99)
            self.assertEqual([secs[i][0] for i in keep], [[self.FLANGE]])

    def test_sloped_wall_seen_at_both_ends(self):
        lv = S.levels(2.0, 2.0, 1, changes=[0.5, 1.5])
        got = [round(d, 6) for d, _ in lv]
        self.assertEqual(got, [0.001, 0.499, 0.501, 1.0, 1.499, 1.501, 1.999])

    def test_changes_close_together(self):
        lv = S.levels(1.0, 1.0, 1, changes=[0.5, 0.5001, 0.9999])
        self.assertEqual([round(d, 6) for d, _ in lv], [0.001, 0.499, 0.501, 0.999])

    def test_both_kept_when_each_sticks_out(self):
        self.assertEqual(S.needed([([rect(0, 0, 4, 1)], 1.0), ([rect(1, -1, 2, 2)], 1.0)]), [0, 1])

    def test_small_deep_boss_keeps_the_wide_outline(self):
        wide, boss = [rect(0, 0, 4, 4)], [rect(1, 1, 2, 2)]
        self.assertEqual(S.needed([(wide, 1.0), (boss, 1.5)]), [0, 1])
        self.assertEqual(S.needed([(boss, 1.0), (wide, 1.5)]), [1])            # the deep one takes it all

    def test_two_feet(self):
        feet = [rect(0, 0, 1, 1), rect(3, 0, 4, 1)]
        self.assertEqual(S.needed([(feet, 1.0), ([rect(0, 0, 4, 1)], 1.0)]), [1])
        self.assertEqual(S.needed([(feet, 1.0), ([rect(0, 0, 2, 1)], 1.0)]), [0, 1])

    def test_narrow_notch_is_not_covered(self):
        # A notch between the points of the other outline: only its own points show it.
        notched = [(0, 0), (4, 0), (4, 2), (2.1, 2), (2.1, 1), (1.9, 1), (1.9, 2), (0, 2)]
        self.assertFalse(S.covers(notched, rect(0, 0, 4, 2)))
        self.assertTrue(S.covers(rect(0, 0, 4, 2), notched))

    def test_section_without_outline_is_kept(self):
        self.assertEqual(S.needed([([], 1.0), ([rect(0, 0, 1, 1)], 1.0)]), [0, 1])


class OneLevelTests(unittest.TestCase):
    """The part sits and locates on one level; the others get clearance."""
    CL = 0.0254
    # "QS Test 6" (cm): a 4.5 x 1.6 in plate, a 2 x 1 in block on it and a 1 x .3 in boss on that.
    PLATE, BLOCK, BOSS = rect(-5.715, -2.032, 5.715, 2.032), rect(-2.54, -1.27, 2.54, 1.27), rect(-1.27, -.381, 1.27, .381)

    def run_it(self, steps, d_main, reach=None, slices=3, cl=CL, pick=None):
        """steps: [(outlines, ends at)]. Returns what's really cut {name index: (floor, sits)} and one_level's rest."""
        tip = steps[-1][1]
        plan = S.levels(d_main, tip, slices, clearance=cl, changes=[e for _, e in steps])
        polys = [next(o for o, e in steps if d < e) for d, _ in plan]
        self.got = S.one_level(plan, polys, d_main, tip, cl, reach, pick)
        self.levels = S.level_list(plan, polys, d_main, tip, reach)
        out, sit, got, on_main = self.got[:4]
        cut = {}
        for i in S.needed([(p, f) for p, (_, f, _) in zip(polys, out)]):
            k = [o for o, _ in steps].index(polys[i])
            if out[i][1] > cut.get(k, (0, 0))[0]:
                cut[k] = (round(out[i][1], 5), out[i][2])
        return cut, sit, got, on_main

    def across_x(self, half_gap):
        return lambda polys: S.reach_into(polys, (1.0, 0.0), (-half_gap, half_gap))

    def test_real_part_sits_on_the_plate(self):
        steps = [([self.PLATE], .635), ([self.BLOCK], 1.27), ([self.BOSS], 1.905)]
        cut, sit, got, on_main = self.run_it(steps, .635, self.across_x(.127))
        self.assertEqual(cut, {0: (.635, True), 1: (1.2954, False), 2: (1.9304, False)})
        self.assertAlmostEqual(sit, .635)
        self.assertAlmostEqual(got, 5.715 - .127)
        self.assertTrue(on_main)

    def test_wide_level_above_the_resting_face_gets_clearance(self):
        steps = [([self.PLATE], .3), ([self.BLOCK], 1.0)]
        cut, sit, _, on_main = self.run_it(steps, 1.0, self.across_x(.5))
        self.assertEqual(cut, {0: (.3254, False), 1: (1.0, True)})
        self.assertTrue(on_main)

    def test_resting_face_over_the_gap_goes_to_a_level_the_jaws_can_hold(self):
        steps = [([self.PLATE], .3), ([self.BLOCK], 1.0)]
        cut, sit, _, on_main = self.run_it(steps, 1.0, self.across_x(3.0))
        self.assertEqual(cut, {0: (.3, True), 1: (1.0254, False)})
        self.assertAlmostEqual(sit, .3)
        self.assertFalse(on_main)

    def test_nothing_reaches_the_jaws(self):
        _, _, got, on_main = self.run_it([([self.BLOCK], 1.0)], 1.0, self.across_x(3.0))
        self.assertLess(got, 0)
        self.assertTrue(on_main)

    def test_hollow_underside_sits_on_its_rim(self):
        # Outlines fill holes, so the rim looks like the body. Clearance under it would leave it on nothing.
        cut, sit, _, _ = self.run_it([([self.PLATE], 1.5)], 1.0)
        self.assertEqual(cut, {0: (1.5, True)})
        self.assertAlmostEqual(sit, 1.5)

    def test_flange_below_a_neck_is_one_level(self):
        cut, _, _, _ = self.run_it([([self.BLOCK], .5), ([self.PLATE], 1.0)], 1.0)
        self.assertEqual(cut, {1: (1.0, True)})

    def test_chamfered_bottom_edge_still_locates(self):
        # The wall above a chamfer is the same level: it must stay at zero.
        plan = S.levels(1.0, 1.0, 3, changes=[.95])
        polys = [[rect(*(v * (1 - max(0, d - .95) / 2) for v in (-2, -2, 2, 2)))] for d, _ in plan]
        out = S.one_level(plan, polys, 1.0, 1.0, self.CL).plan
        self.assertTrue(all(s and f == 1.0 for _, f, s in out))

    def test_short_wall_gets_help_from_the_level_above(self):
        # A .053" shoulder under a tall wall: the jaws must still hold the part by the tall wall.
        cut, sit, _, on_main = self.run_it([([self.PLATE], .5), ([self.BLOCK], .635)], .635)
        self.assertEqual(cut, {0: (.635, True)})
        self.assertTrue(on_main)
        cut, _, _, _ = self.run_it([([self.PLATE], .5), ([self.BLOCK], .754)], .754)     # .100" is enough
        self.assertEqual(cut, {0: (.5254, False), 1: (.754, True)})

    def test_zero_clearance(self):
        cut, _, _, _ = self.run_it([([self.PLATE], .635), ([self.BLOCK], 1.27)], .635, cl=0.0)
        self.assertEqual(cut, {0: (.635, True), 1: (1.27, False)})

    REAL = property(lambda self: [([self.PLATE], .635), ([self.BLOCK], 1.27), ([self.BOSS], 1.905)])

    def test_levels_to_pick_from(self):
        self.run_it(self.REAL, .635, self.across_x(.127))
        self.assertEqual([(round(v.depth, 4), round(v.below, 4), v.sits) for v in self.levels],
                         [(.635, -1.27, True), (1.27, -.635, False), (1.905, 0.0, False)])
        self.assertEqual(self.levels[1].outlines, [self.BLOCK])
        self.assertAlmostEqual(self.levels[2].reach, 1.27 - .127)

    def test_picked_level_is_the_only_one_to_size(self):
        cut, sit, _, on_main = self.run_it(self.REAL, .635, self.across_x(.127), pick=-.635)
        self.assertEqual(cut, {0: (.6604, False), 1: (1.27, True), 2: (1.9304, False)})
        self.assertFalse(on_main)
        self.assertFalse(self.got.missing)
        self.assertAlmostEqual(self.got.wall, .635)

    def test_pick_stays_with_the_part_when_the_depth_changes(self):
        deeper = [([self.PLATE], .9), ([self.BLOCK], 1.535), ([self.BOSS], 2.17)]
        self.assertAlmostEqual(self.run_it(deeper, .9, pick=0.0)[1], 2.17)

    def test_picked_level_with_a_short_wall_is_left_as_picked(self):
        cut, _, _, _ = self.run_it([([self.PLATE], .5), ([self.BLOCK], .635)], .635, pick=0.0)
        self.assertEqual(cut, {0: (.5254, False), 1: (.635, True)})
        self.assertAlmostEqual(self.got.wall, .135)              # so Soft Jaws can warn

    def test_picked_level_over_the_gap_is_kept_and_its_reach_told(self):
        cut, sit, got, _ = self.run_it(self.REAL, .635, self.across_x(2.0), pick=0.0)
        self.assertAlmostEqual(sit, 1.905)
        self.assertLess(got, 0)

    def test_pick_that_is_gone_goes_back_to_automatic(self):
        cut, sit, _, _ = self.run_it(self.REAL, .635, pick=.3)
        self.assertAlmostEqual(sit, .635)
        self.assertTrue(self.got.missing)

    def test_level_cut_away_by_a_deeper_one_is_not_offered(self):
        self.run_it([([self.BLOCK], .5), ([self.BOSS], .9), ([self.PLATE], 1.4)], 1.4)
        self.assertEqual([round(v.depth, 4) for v in self.levels], [1.4])

    def test_depth_covers_every_step(self):
        """"QS Test 7" (cm): .25 in was the plate only, and its two steps went on to .75 in."""
        self.assertEqual(S.start_depth({'tip_depth_cm': .635, 'sits_below_cm': -.635}, 1.27), (.635, -.635))
        old, pick = S.start_depth({'depth_cm': .635, 'sits_below_cm': .635}, 1.27)
        self.assertAlmostEqual(old, 1.905)                                # the same place as it was cut at
        self.assertAlmostEqual(pick, -.635)
        self.assertEqual(S.start_depth({}, 0.0), (.635, None))
        self.assertEqual(S.start_depth(None, 1.27), (1.905, None))

    def test_bolts_in_the_jaw_file_are_not_jaws(self):
        self.assertEqual(S.jaw_parts([307.853, 4.037, 4.037]), [0])       # a KSC3 125 soft jaw with its two bolts
        self.assertEqual(S.jaw_parts([4.037, 291.559, 4.037]), [1])
        self.assertEqual(S.jaw_parts([150.0, 140.0]), [0, 1])             # a jaw in two halves
        self.assertEqual(S.jaw_parts([]), [])

    def test_what_the_pocket_runs_into(self):
        fmt = lambda cm: '{:.2f} cm'.format(cm)
        self.assertIsNone(S.hit_note([], fmt))
        bolt, carrier = 'a bolt or pin in the soft jaws', 'Jaw Carrier'
        note = S.hit_note([(carrier, 4.57), (bolt, 2.3), (bolt, 2.154)], fmt)
        self.assertIn('runs into a bolt or pin in the soft jaws (2.15 cm below the jaw top) and Jaw Carrier (4.57 cm '
                      'below the jaw top).', note)

    def test_body_found_by_shape_not_name(self):
        jaw, one, two = ((-6.35, -3.3, -4.14, 6.35, 2.79, .43), (1.7, -.8, -1.99, 3.3, .8, 2.01),
                         (-3.3, -.8, -1.99, -1.7, .8, 2.01))
        file = [('Normal', jaw, 307.853), ('Body1', one, 4.037), ('Body2', two, 4.037)]
        self.assertEqual(S.find_body(file, ('Body1', jaw, 307.853)), 0)   # named like a bolt: the bolt was replaced
        self.assertEqual(S.find_body(file, ('Normal', two, 4.037)), 2)
        self.assertEqual(S.find_body(file + [('Cut', jaw, 291.559)], ('x', jaw, 291.6)), 3)
        self.assertEqual(S.find_body(file, ('Body2', (0,) * 6, 1.0)), 2)
        self.assertIsNone(S.find_body(file + [('Body2', one, 1.0)], ('Body2', (0,) * 6, 1.0)))    # can't tell: don't guess
        self.assertEqual(S.find_body(file[:1], ('x', (0,) * 6, 1.0)), 0)

    def test_jaw_gap(self):
        self.assertEqual(S.jaw_gap([(-6.2, -.127), (.127, 6.2)]), (-.127, .127))
        self.assertIsNone(S.jaw_gap([(-1, 1)]))
        self.assertIsNone(S.jaw_gap([(-1, 1), (0, 3)]))

    def test_reliefs_only_where_the_part_has_a_corner(self):
        part, step = ((0, 0), .1, []), ((1, 1), .1, [])
        self.assertEqual(S.part_corners_only([((.036, .036), .1, []), step], [part], .0254), [((.036, .036), .1, [])])


class RestingFaceTests(unittest.TestCase):
    def test_covered_underside_is_not_it(self):
        faces = [(1.19, 0.0), (1.02, 1.0)]                       # the underside is bigger but covered
        self.assertEqual(S.resting_face(faces, lambda k: (0.0, 1.0)[k]), 1.0)

    def test_plate_with_a_boss(self):
        self.assertEqual(S.resting_face([(0.2, 1.0), (5.0, 0.0)], lambda k: 1.0), 0.0)

    def test_only_asks_while_it_matters(self):
        asked = []
        S.resting_face([(0.1, 1.0), (5.0, 0.0), (0.2, 2.0)], lambda k: asked.append(k) or 1.0)
        self.assertEqual(asked, [1])
        self.assertIsNone(S.resting_face([], None))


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


class DrilledReliefTests(unittest.TestCase):
    TOOL, PAST = 0.635, 0.025

    def corner(self, deg):
        """A triangle's reliefs; the corner at (0, 0) has the angle deg, one wall along +X."""
        a = math.radians(deg)
        tri = S.chain(lines([(0, 0), (5, 0), (5 * math.cos(a), 5 * math.sin(a))]))
        d = S.corner_reliefs(tri, self.TOOL, S.RELIEF_DRILLED, self.PAST)
        return a, min(d, key=lambda x: math.hypot(*x[0]))

    def test_square_corner_size(self):
        d = S.corner_reliefs(S.chain(lines([(0, 0), (4, 0), (4, 2), (0, 2)])), self.TOOL, S.RELIEF_DRILLED, self.PAST)
        self.assertEqual(len(d), 4)
        for _, r_, _ in d:
            self.assertAlmostEqual(2 * r_ * 10, 4.87, places=2)         # mm, Fixture Manager's number
        self.assertAlmostEqual(S.square_drill(self.TOOL, self.PAST), 2 * d[0][1])

    def test_end_mill_never_runs_into_the_corner(self):
        for deg in (31, 45, 60, 90, 120, 150):
            a, (c, r_, cusps) = self.corner(deg)
            self.assertAlmostEqual(r_ - math.hypot(*c), self.PAST)       # past the tip
            stop = self.TOOL / 2 / math.tan(a / 2)                       # where the mill touches each wall
            for q in cusps:
                self.assertAlmostEqual(math.hypot(*q), stop + self.PAST)
                self.assertAlmostEqual(math.hypot(q[0] - c[0], q[1] - c[1]), r_)
            for q in ((stop, 0), (stop * math.cos(a), stop * math.sin(a))):
                self.assertLess(math.hypot(q[0] - c[0], q[1] - c[1]), r_)

    def test_smaller_than_the_mill_at_a_square_corner(self):
        self.assertLess(self.corner(90)[1][1], self.TOOL / 2)

    def test_very_sharp_corner_gets_the_mill_size(self):
        self.assertAlmostEqual(self.corner(20)[1][1], self.TOOL / 2)

    def test_same_either_direction(self):
        pts = [(0, 0), (4, 0), (4, 2), (0, 2)]
        got = [sorted((round(c[0], 6), round(c[1], 6), round(r_, 6)) for c, r_, _ in S.corner_reliefs(
            S.chain(lines(p)), self.TOOL, S.RELIEF_DRILLED, self.PAST)) for p in (pts, pts[::-1])]
        self.assertEqual(got[0], got[1])

    def test_mill_style_is_unchanged(self):
        loop = S.chain(lines([(0, 0), (4, 0), (4, 2), (0, 2)]))
        r_ = S.relief_radius(self.TOOL)
        self.assertEqual(S.corner_reliefs(loop, self.TOOL, clearance=self.PAST),
                         [(c, r_, q) for c, q in S.relief_details(loop, r_, clearance=self.PAST)])

    def test_start_style(self):
        self.assertEqual(S.start_style({}, 'drilled'), 'drilled')            # new job: Settings
        self.assertEqual(S.start_style({'depth_cm': 1}, 'drilled'), 'mill')  # cut before there was a choice
        self.assertEqual(S.start_style({'relief_style': 'drilled'}, 'mill'), 'drilled')
        self.assertEqual(S.start_style({'relief_style': '?'}, 'drilled'), 'mill')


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


class TouchOff(unittest.TestCase):
    """OP 2's zero on the part, set off the jaws. Numbers from a real job: jaws on the KSC3, .750" part depth."""
    JAWS = [((-6.223, -6.35, 13.3467), (-.127, 6.35, 17.9187)), ((.127, -6.35, 13.3467), (6.223, 6.35, 17.9187))]
    X, Z = (0.0, 1.0, 0.0), (0.0, 0.0, -1.0)           # turned over, X along the jaws

    def said(self, origin, unit='in', per_cm=1 / 2.54):
        return S.touch_off('G55', S.jaws_in_wcs(origin, self.X, self.Z, self.JAWS), unit, per_cm)

    def test_model_bottom_is_down_in_the_jaws(self):
        text, line = self.said((0, 0, 15.2517))
        self.assertIn('0.7500 in BELOW the top of the jaws', text)
        self.assertIn('top of the jaws = Z0.7500, middle of both jaws = X0.0000 Y0.0000', text)
        self.assertEqual(line, 'G55 AS OP 2. JAW TOPS Z0.7500, JAW MIDDLE X0.0000 Y0.0000 IN')

    def test_model_top_is_over_them(self):
        text, line = self.said((0, 0, 11.4417))
        self.assertIn('0.7500 in above the top of the jaws', text)
        self.assertIn('JAW TOPS Z-0.7500', line)

    def test_level_and_mm(self):
        self.assertIn('level with the top of the jaws', self.said((0, 0, 13.3467))[0])
        self.assertIn('JAW TOPS Z19.050', self.said((0, 0, 15.2517), 'mm', 10.0)[1])

    def test_part_off_the_middle(self):
        """The zero is .5" along world Y and .1" along world X from the middle of the jaws."""
        x, y, z = S.jaws_in_wcs((.254, 1.27, 15.2517), self.X, self.Z, self.JAWS)
        self.assertAlmostEqual(x, -1.27)
        self.assertAlmostEqual(y, -.254)                # Y = Z x X = world +X
        self.assertAlmostEqual(z, 1.905)

    def test_the_note_never_loses_a_number(self):
        from qs import setup_notes as N
        for unit, per_cm in (('in', 1 / 2.54), ('mm', 10.0)):
            line = S.touch_off('G55', (-31.0, -31.0, -31.0), unit, per_cm)[1]
            self.assertTrue(N.zero_line(line).endswith(unit.upper()), N.zero_line(line))

    def test_zero_measured_on_the_part(self):
        axes = ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0))         # turned over: top is the low side in the job
        point = lambda top, *boxes: tuple(round(v, 6) for v in S.box_point([b[0] for b in boxes], [b[1] for b in boxes], axes, top))
        one = ((3.0, 3.5, 4.0), (4.0, 3.0, 2.0))
        self.assertEqual(point(True, one), (3.0, 3.5, 3.0))
        self.assertEqual(point(False, one), (3.0, 3.5, 5.0))
        self.assertEqual(point(False, one, ((6.0, 3.5, 5.5), (2.0, 1.0, 1.0))), (4.0, 3.5, 6.0))      # a second body
