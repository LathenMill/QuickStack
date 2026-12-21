import unittest

from qs import names as nm
from qs import xform as X

IN = 2.54
Zup = lambda o, x: X.frame(o, x, X._cross((0, 0, 1), x), (0, 0, 1))
# Frames exactly as RigFixture rigged them (cm, each file's own coordinates).
PLATE = {  # Y-up file: Z axis = +Y, X = +X, Y = Z x X = -Z
    'FM_PlateMount': X.frame((0, 0, 0), (1, 0, 0), (0, 0, -1), (0, 1, 0)),
    'FM_WCS': X.frame((0, 10, 0), (1, 0, 0), (0, 0, -1), (0, 1, 0)),
    'FM_ZP_Left_96': X.frame((-9.6, 10, 0), (1, 0, 0), (0, 0, -1), (0, 1, 0)),
    'FM_ZP_Center_96': X.frame((0, 10, 0), (1, 0, 0), (0, 0, -1), (0, 1, 0)),
    'FM_ZP_Right_96': X.frame((9.6, 10, 0), (1, 0, 0), (0, 0, -1), (0, 1, 0)),
}
VISE = {
    'FM_ZP_96': Zup((0, 0, 0), (1, 0, 0)),
    'FM_Center': Zup((0, 0, 5.7), (1, 0, 0)),
    'FM_JawSeat_A1': Zup((0, 2.4, 2.401), (0, -1, 0)),
    'FM_JawSeat_A2': Zup((0, -2.4, 2.401), (0, 1, 0)),
}
JAW = {
    'FM_Bolt': Zup((0, 2.4, 2.401), (0, -1, 0)),
    'FM_Grip': Zup((0, 0.3, 8.601), (0, -1, 0)),
}
HOLDER = {'name': 'MG125', 'kind': nm.VISE}
JAWE = {'name': 'MG jaw', 'kind': nm.HARD_JAW}


def stack(pos='Center', rot=0, **off):
    return {'plate': {'urn': 'p', 'position': pos, 'pattern': '96', 'rotation': rot},
            'fixture': 'v', 'jaws': {'urn': 'j', 'position': 'A', 'seat': nm.SEAT_STEP},
            'offsets': off}


def r(v):
    return tuple(round(c, 6) + 0.0 for c in v)


class LayoutTests(unittest.TestCase):
    def test_center_stack(self):
        w = 0.875 * IN
        res = X.layout(stack(), PLATE, HOLDER, VISE, JAWE, JAW, w)
        occ = res['occ']
        # Plate turned from Y-up to Z-up, top face at Z 10.
        self.assertEqual(r(X.apply(occ['plate'], (0, 10, 0))), (0, 0, 10))
        # Vise bottom sits on the plate top.
        self.assertEqual(r(X.origin(occ['holder'])), (0, 0, 10))
        # Closed gap is 3 mm; jaws open by (W/2 - 0.3).
        self.assertAlmostEqual(res['slide'], 0.3 - w / 2)
        g1 = X.apply(occ['jaw1'], X.origin(JAW['FM_Grip']))
        g2 = X.apply(occ['jaw2'], X.origin(JAW['FM_Grip']))
        self.assertEqual(r(g1), r((0, w / 2, 18.601)))
        self.assertEqual(r(g2), r((0, -w / 2, 18.601)))
        # Stock bottom centre on the grip ledge, centred, Z up.
        st = occ['stock']
        self.assertEqual(r(X.origin(st)), r((0, 0, 18.601)))
        self.assertEqual(r(X.axis(st, 2)), (0, 0, 1))
        self.assertEqual(r(X.axis(st, 1)), (0, 1, 0))   # stock Y across the jaws
        self.assertEqual(r(X.axis(st, 0)), (1, 0, 0))   # and X stays machine X

    def test_rotation_and_position(self):
        res = X.layout(stack('Right', 90), PLATE, HOLDER, VISE, JAWE, JAW, 2.0)
        occ = res['occ']
        self.assertEqual(r(X.origin(occ['holder'])), (9.6, 0, 10))
        # Turned 90: jaws now open along world X.
        g1 = X.apply(occ['jaw1'], X.origin(JAW['FM_Grip']))
        self.assertEqual(r(g1), r((9.6 - 1.0, 0, 18.601)))
        self.assertEqual(r(X.origin(occ['stock'])), r((9.6, 0, 18.601)))

    def test_offsets(self):
        res = X.layout(stack(z_cm=0.5, x_cm=1.0), PLATE, HOLDER, VISE, JAWE, JAW, 2.0)
        o = X.origin(res['occ']['stock'])
        self.assertAlmostEqual(o[2], 19.101)
        self.assertAlmostEqual(abs(o[0]), 1.0)

    def test_targets_match_occurrences(self):
        res = X.layout(stack(), PLATE, HOLDER, VISE, JAWE, JAW, 2.0)
        occ, tg = res['occ'], res['targets']
        for role, frames in (('plate', PLATE), ('holder', VISE), ('jaw1', JAW), ('jaw2', JAW)):
            name, world = tg[role]
            self.assertTrue(X.close(X.mul(occ[role], frames[name]), world), role)

    def test_inverse(self):
        m = X.mul(X.trans((1, 2, 3)), X.rotz(30))
        self.assertTrue(X.close(X.mul(m, X.inv(m)), X.ident()))

    def test_missing_origin(self):
        with self.assertRaises(X.LayoutError):
            X.layout(stack('Nowhere'), PLATE, HOLDER, VISE, JAWE, JAW, 2.0)


if __name__ == '__main__':
    unittest.main()


# V562X (Y-up file) and its V562X-2R + V562X-5 jaw unit, as RigFixture rigs them.
Yup = lambda o, x: X.frame(o, x, X._cross((0, 1, 0), x), (0, 1, 0))
V562X = {
    'FM_ZP_96': Yup((0, 0.0635, 0), (1, 0, 0)),
    'FM_Center': Yup((0, 4.191, 0), (1, 0, 0)),
    'FM_JawSeat_A1': Yup((5.37, 4.191, 0), (-1, 0, 0)),
    'FM_JawSeat_A2': Yup((-5.37, 4.191, 0), (1, 0, 0)),
}
V5JAW = {
    'FM_Bolt': Yup((5.37, 4.191, 0), (-1, 0, 0)),
    'FM_Grip': Yup((3.1188, 7.4274, 0), (-1, 0, 0)),
}


class DovetailLayoutTests(unittest.TestCase):
    def test_dovetail_stock_sits_on_flats(self):
        from qs import orient as o
        A = 2.5 * IN
        dv = o.size_dovetail(A, nm.DOVETAIL_5TH_AXIS)
        res = X.layout(stack(), PLATE, {'name': 'V562X', 'kind': nm.VISE}, V562X,
                       {'name': 'V5 jaw', 'kind': nm.HARD_JAW}, V5JAW, dv.width, dv.depth)
        occ = res['occ']
        grip_z = 10 + (7.4274 - 0.0635)
        g1 = X.apply(occ['jaw1'], X.origin(V5JAW['FM_Grip']))
        g2 = X.apply(occ['jaw2'], X.origin(V5JAW['FM_Grip']))
        # Jaws close on the dovetail width (1.875"), not the stock width.
        self.assertAlmostEqual(abs(g1[0] - g2[0]), dv.width)
        self.assertAlmostEqual(g1[2], grip_z)
        # Stock bottom (bottom of the dovetail) .080 below the jaw top, centred.
        st = X.origin(occ['stock'])
        self.assertEqual(r(st), r((0, 0, grip_z - 0.2032)))
        self.assertAlmostEqual(res['slide'], 3.1188 - dv.width / 2)

    def test_flat_stock_on_the_dovetail_edge(self):
        """Edge grip: plain stock on the step at the bottom of the jaws' dovetail pocket (one
        dovetail depth below the lip edge), the lip edges closed on the full stock width."""
        A = 2.5 * IN
        depth = nm.DOVETAIL_5TH_AXIS['depth_cm']
        res = X.layout(stack(), PLATE, {'name': 'V562X', 'kind': nm.VISE}, V562X,
                       {'name': 'V5 jaw', 'kind': nm.HARD_JAW}, V5JAW, A, depth)
        occ = res['occ']
        grip_z = 10 + (7.4274 - 0.0635)
        g1 = X.apply(occ['jaw1'], X.origin(V5JAW['FM_Grip']))
        g2 = X.apply(occ['jaw2'], X.origin(V5JAW['FM_Grip']))
        self.assertAlmostEqual(abs(g1[0] - g2[0]), A)                     # lips on the stock sides
        st = X.origin(occ['stock'])
        self.assertEqual(r(st), r((0, 0, grip_z - depth)))                # bottom on the pocket step

    def test_dovetail_sizing(self):
        from qs import orient as o
        g = nm.DOVETAIL_5TH_AXIS
        dv = o.size_dovetail(2.5 * IN, g)
        self.assertAlmostEqual(dv.width, 1.875 * IN)
        self.assertAlmostEqual(dv.flat, 0.3125 * IN)
        self.assertEqual(dv.warnings, [])
        narrow = o.size_dovetail(1.75 * IN, g)          # 75% would leave .219 flats
        self.assertAlmostEqual(narrow.flat, 0.25 * IN)
        self.assertAlmostEqual(narrow.width, 1.25 * IN)
        self.assertTrue(narrow.warnings)
        with self.assertRaises(ValueError):
            o.size_dovetail(0.5 * IN, g)
        prof = dv.profile(3.0)
        self.assertEqual(len(prof), 8)
        self.assertAlmostEqual(max(p[0] for p in prof), 1.25 * IN)        # stock half width
        bottom = [p for p in prof if p[1] == 0.0]
        self.assertAlmostEqual(bottom[0][0], dv.width / 2 + dv.depth)      # 45 deg flank


class DualViseTests(unittest.TestCase):
    V562 = {'name': 'V562X', 'kind': nm.VISE}
    JAW = {'name': 'V5 jaw', 'kind': nm.HARD_JAW}

    def dual(self, rot=90, rot2=None, pos2='Right', pos='Left'):
        s = stack(pos, rot)
        s['plate2'] = {'position': pos2, 'rotation': rot if rot2 is None else rot2}
        return s

    def test_long_stock_across_two_vises(self):
        from qs import orient as o
        dv = o.size_dovetail(2.0 * IN, nm.DOVETAIL_5TH_AXIS)
        res = X.layout_stack(self.dual(), PLATE, self.V562, V562X, self.JAW, V5JAW, dv.width, dv.depth)
        occ = res['occ']
        self.assertAlmostEqual(res['span'], 19.2)                     # Left to Right receivers
        stud = X.origin(V562X['FM_ZP_96'])                            # vise bottom on the plate top
        self.assertEqual(r(X.apply(occ['holder'], stud)), (-9.6, 0, 10))
        self.assertEqual(r(X.apply(occ['holder_b'], stud)), (9.6, 0, 10))
        st = occ['stock']
        self.assertEqual(r(X.origin(st))[:2], (0, 0))                 # centred between the vises
        self.assertEqual(r(X.axis(st, 0)), (1, 0, 0))                 # long along the base
        for j in ('jaw1', 'jaw2', 'jaw1_b', 'jaw2_b'):
            g = X.apply(occ[j], X.origin(V5JAW['FM_Grip']))
            self.assertAlmostEqual(abs(g[1]), dv.width / 2)           # all four jaws on the dovetail

    def test_opposite_rotation_still_lines_up(self):
        res = X.layout_stack(self.dual(90, 270), PLATE, self.V562, V562X, self.JAW, V5JAW, 2.0, 0.2)
        self.assertAlmostEqual(res['span'], 19.2)

    def test_jaws_must_face_same_way(self):
        with self.assertRaises(X.LayoutError):
            X.layout_stack(self.dual(90, 0), PLATE, self.V562, V562X, self.JAW, V5JAW, 2.0, 0.2)

    def test_jaws_along_the_line_rejected(self):
        # Rotation 0: jaws open along X, so the two vises' stock lines are offset along X... and the
        # stock frames line up along their own Y: the stock can't span both.
        with self.assertRaises(X.LayoutError):
            X.layout_stack(self.dual(0), PLATE, self.V562, V562X, self.JAW, V5JAW, 2.0, 0.2)


class ClampRangeTests(unittest.TestCase):
    V562X_FWD = (0.83, 7.8)
    V562X_REV = (6.03, 12.8)

    def test_wide_stock_dovetail_capped_at_vise_max(self):
        from qs import orient as o
        dv = o.size_dovetail(5.0 * IN, nm.DOVETAIL_5TH_AXIS, clamp=self.V562X_FWD)
        self.assertAlmostEqual(dv.width, 7.8)                     # 78 mm, not 75% of 127 mm
        self.assertAlmostEqual(dv.flat, (5.0 * IN - 7.8) / 2)
        self.assertTrue(any('vise max' in w for w in dv.warnings))
        self.assertFalse(any('Dovetail under 75%' in w for w in dv.warnings))

    def test_reversed_range_fits_without_override(self):
        from qs import orient as o
        dv = o.size_dovetail(5.0 * IN, nm.DOVETAIL_5TH_AXIS, clamp=self.V562X_REV)
        self.assertAlmostEqual(dv.width, 0.75 * 5.0 * IN)          # 95.25 mm is inside 60.3-128
        self.assertEqual(dv.warnings, [])

    def test_small_dovetail_widened_or_refused(self):
        from qs import orient as o
        dv = o.size_dovetail(6.0, nm.DOVETAIL_5TH_AXIS, clamp=(4.7, 10.0))   # 75% = 45 mm < 47
        self.assertAlmostEqual(dv.width, 4.7)                                 # flats 6.5 mm >= 6.35
        with self.assertRaises(ValueError):                                   # flats would be 6.0 mm
            o.size_dovetail(6.0, nm.DOVETAIL_5TH_AXIS, clamp=(4.8, 10.0))

    def test_flat_jaws(self):
        from qs import orient as o
        o.check_flat_clamp(5.0, self.V562X_FWD)
        with self.assertRaises(ValueError):
            o.check_flat_clamp(8.0, self.V562X_FWD)

    def test_parse_ranges(self):
        r = nm.parse_ranges('A 8.3-78, R: 60.3 – 128')
        self.assertEqual({k: tuple(round(x, 4) for x in v) for k, v in r.items()},
                         {'A': (0.83, 7.8), 'R': (6.03, 12.8)})
        self.assertEqual(nm.format_ranges(r), 'A 8.3-78, R 60.3-128')
        with self.assertRaises(ValueError):
            nm.parse_ranges('wide open')
        self.assertEqual(nm.parse_ranges(''), {})


class TurnedJawTests(unittest.TestCase):
    JAW = dict(V5JAW, FM_GripRev=Yup((5.2212, 7.4274, 0), (1, 0, 0)))
    VISE = dict(V562X, FM_JawSeat_R1=V562X['FM_JawSeat_A1'], FM_JawSeat_R2=V562X['FM_JawSeat_A2'])

    def place(self, pos, w):
        s = stack()
        s['jaws']['position'] = pos
        return X.layout(s, PLATE, {'name': 'V562X', 'kind': nm.VISE}, self.VISE,
                        {'name': 'V5', 'kind': nm.HARD_JAW}, self.JAW, w, 0.2032)

    def test_reversed_grips_on_the_other_dovetail(self):
        w = 10.0                                   # 100 mm: inside R (60.3-128), outside A
        res = self.place('R', w)
        occ = res['occ']
        g1 = X.apply(occ['jaw1'], X.origin(self.JAW['FM_GripRev']))
        g2 = X.apply(occ['jaw2'], X.origin(self.JAW['FM_GripRev']))
        self.assertAlmostEqual(abs(g1[0] - g2[0]), w)          # closes on the dovetail width
        self.assertAlmostEqual(g1[2], 10 + 7.4274 - 0.0635)    # same jaw-top height
        # The jaw is turned: its X axis points the opposite way to the forward jaw's.
        fwd = self.place('A', 6.0)['occ']['jaw1']
        self.assertAlmostEqual(X.axis(occ['jaw1'], 0)[0], -X.axis(fwd, 0)[0])
        # Grip sits 24.0 mm further out than forward for the same jaw-on-pin position.
        self.assertAlmostEqual(res['slide'], (5.37 + 0.1488) - w / 2)

    def test_stock_still_centred_on_flats(self):
        st = X.origin(self.place('R', 9.0)['occ']['stock'])
        self.assertEqual(r(st), r((0, 0, 10 + 7.4274 - 0.0635 - 0.2032)))

    def test_turned_rule(self):
        self.assertTrue(X.is_turned({'position': 'R'}))
        self.assertTrue(X.is_turned({'position': 'A', 'reversed': True}))
        self.assertFalse(X.is_turned({'position': 'A'}))


RISER = {   # 100 mm riser, Z-up: stud underneath, one 96 receiver on top
    'FM_ZP_96': X.frame((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)),
    'FM_ZP_Center_96': X.frame((0, 0, 10), (1, 0, 0), (0, 1, 0), (0, 0, 1)),
}


class RiserTests(unittest.TestCase):
    V562 = {'name': 'V562X', 'kind': nm.VISE}
    JAW = {'name': 'V5', 'kind': nm.HARD_JAW}

    def with_riser(self, pos='Center', rot=90, dual=False):
        s = stack(pos, rot)
        s['riser'] = {'urn': 'r', 'position': 'Center', 'pattern': '96'}
        if dual:
            s['plate2'] = {'position': 'Right', 'rotation': rot}
        return s

    def test_vise_lifted_by_the_riser(self):
        plain = X.layout_stack(stack('Center', 90), PLATE, self.V562, V562X, self.JAW, V5JAW, 4.0, 0.2032)
        up = X.layout_stack(self.with_riser(), PLATE, self.V562, V562X, self.JAW, V5JAW, 4.0, 0.2032,
                            riser_frames=RISER)
        stud = X.origin(V562X['FM_ZP_96'])
        self.assertEqual(r(X.apply(up['occ']['riser'], (0, 0, 0))), (0, 0, 10))      # riser on the plate
        self.assertEqual(r(X.apply(up['occ']['holder'], stud)), (0, 0, 20))          # vise on the riser
        dz = X.origin(up['occ']['stock'])[2] - X.origin(plain['occ']['stock'])[2]
        self.assertAlmostEqual(dz, 10.0)                                              # stock 100 mm higher
        # The riser turns with the stack rotation, and the vise keeps the same orientation.
        self.assertEqual(r(X.axis(up['occ']['holder'], 0)), r(X.axis(plain['occ']['holder'], 0)))

    def test_two_vises_get_a_riser_each(self):
        res = X.layout_stack(self.with_riser('Left', 90, dual=True), PLATE, self.V562, V562X, self.JAW,
                             V5JAW, 4.0, 0.2032, riser_frames=RISER)
        self.assertEqual(r(X.apply(res['occ']['riser'], (0, 0, 0))), (-9.6, 0, 10))
        self.assertEqual(r(X.apply(res['occ']['riser_b'], (0, 0, 0))), (9.6, 0, 10))
        self.assertAlmostEqual(res['span'], 19.2)

    def test_missing_riser_frames(self):
        with self.assertRaises(X.LayoutError):
            X.layout(self.with_riser(), PLATE, self.V562, V562X, self.JAW, V5JAW, 4.0)


class RiserRotationTests(unittest.TestCase):
    def test_vise_turns_on_the_riser(self):
        V, J = {'name': 'V562X', 'kind': nm.VISE}, {'name': 'V5', 'kind': nm.HARD_JAW}
        base = stack('Center', 0)
        base['riser'] = {'urn': 'r', 'position': 'Center', 'pattern': '96'}
        turned = dict(base, riser=dict(base['riser'], rotation=90))
        a = X.layout(base, PLATE, V, V562X, J, V5JAW, 4.0, 0.2032, riser_frames=RISER)
        b = X.layout(turned, PLATE, V, V562X, J, V5JAW, 4.0, 0.2032, riser_frames=RISER)
        # Riser itself doesn't move; the vise turns 90 degrees on top of it.
        self.assertTrue(X.close(a['occ']['riser'], b['occ']['riser']))
        ax, bx = X.axis(a['occ']['holder'], 0), X.axis(b['occ']['holder'], 0)
        self.assertAlmostEqual(sum(p * q for p, q in zip(ax, bx)), 0.0)          # 90 degrees apart
        self.assertEqual(r(X.origin(b['occ']['stock'])), r(X.origin(a['occ']['stock'])))  # still centred


class HeldStackTests(unittest.TestCase):
    def test_op2_stack_lands_on_the_flipped_part(self):
        V, J = {'name': 'MG', 'kind': nm.VISE}, {'name': 'MG jaw', 'kind': nm.HARD_JAW}
        op1 = X.layout(stack(), PLATE, V, VISE, J, JAW, 5.0)
        S = op1['occ']['stock']                                   # where Op 1 put the stock
        part = ((-2.0, -1.5, 0.3), (2.0, 1.5, 2.3))               # part box in stock coordinates
        top = ((part[0][0] + part[1][0]) / 2, (part[0][1] + part[1][1]) / 2, part[1][2])
        held = X.flipped_frame(S, top)
        op2 = X.place_held(X.layout(stack(), PLATE, V, VISE, J, JAW, 3.0), held)
        # Op 2's jaws grip the part's 3.0 width; its grip ledge is at the part's top face, upside down.
        g1 = X.apply(op2['occ']['jaw1'], X.origin(JAW['FM_Grip']))
        g2 = X.apply(op2['occ']['jaw2'], X.origin(JAW['FM_Grip']))
        world_top = X.apply(S, top)
        self.assertAlmostEqual(g1[2], world_top[2])
        self.assertAlmostEqual(abs(g1[1] - g2[1]), 3.0)
        # The Op 2 plate is turned over: its mount Z points down, above the part.
        self.assertAlmostEqual(X.axis(op2['occ']['plate'], 1)[2] if False else
                               X.apply(op2['occ']['plate'], (0, 1, 0))[2] - X.apply(op2['occ']['plate'], (0, 0, 0))[2], -1.0)
        self.assertGreater(X.apply(op2['occ']['plate'], (0, 0, 0))[2], world_top[2])
        self.assertNotIn('stock', op2['occ'])


class TableMountTests(unittest.TestCase):
    def test_vise_without_plate_sits_on_its_bottom_centre(self):
        s = stack()
        s['plate'] = None
        res = X.layout(s, None, {'name': 'V562X', 'kind': nm.VISE}, V562X,
                       {'name': 'V5', 'kind': nm.HARD_JAW}, V5JAW, 4.0, 0.2032)
        stud = X.origin(V562X['FM_ZP_96'])
        self.assertEqual(r(X.apply(res['occ']['holder'], stud)), (0, 0, 0))     # on the table origin
        self.assertEqual(r(X.axis(res['occ']['holder'], 1)), (0, 0, 1))         # Y-up file stood up
        self.assertEqual(res['targets']['holder'][0], 'FM_ZP_96')


class FixedJawTests(unittest.TestCase):
    KURT = {   # Z-up vise: fixed jaw seat at Y +5 (X toward the moving jaw), moving jaw seat at Y -5
        'FM_ZP_96': Zup((0, 0, 0), (1, 0, 0)),
        'FM_Center': Zup((0, 0, 5), (1, 0, 0)),
        'FM_JawSeat_A1': Zup((0, 5, 5), (0, -1, 0)),
        'FM_JawSeat_A2': Zup((0, -5, 5), (0, 1, 0)),
    }
    SOFT = {'FM_Bolt': Zup((0, 5, 5), (0, -1, 0)), 'FM_Grip': Zup((0, 4, 7), (0, -1, 0))}

    def place(self, centering, w):
        s = stack()
        s['plate'] = None
        return X.layout(s, None, {'name': 'DX6', 'kind': nm.VISE, 'centering': centering}, self.KURT,
                        {'name': 'soft', 'kind': nm.SOFT_JAW}, self.SOFT, w)

    def test_fixed_jaw_stays_and_part_sits_against_it(self):
        res = self.place(False, 3.0)
        g1 = X.apply(res['occ']['jaw1'], X.origin(self.SOFT['FM_Grip']))
        g2 = X.apply(res['occ']['jaw2'], X.origin(self.SOFT['FM_Grip']))
        self.assertEqual(r(g1)[:2], (0, 4))                      # jaw 1 never moved
        self.assertAlmostEqual(abs(g1[1] - g2[1]), 3.0)          # jaw 2 closed to the 3.0 width
        self.assertAlmostEqual(X.origin(res['occ']['stock'])[1], 4 - 1.5)   # stock against jaw 1

    def test_centering_still_centres(self):
        res = self.place(True, 3.0)
        self.assertAlmostEqual(X.origin(res['occ']['stock'])[1], 0.0)


class CarriageTests(unittest.TestCase):
    CAR = {'FM_Bolt': Zup((0, -5, 5), (0, 1, 0))}      # rigged where the vise's jaw 2 seat is

    def place(self, centering, w):
        s = stack()
        s['plate'] = None
        return X.layout(s, None, {'name': 'DX6', 'kind': nm.VISE, 'centering': centering},
                        FixedJawTests.KURT, {'name': 'soft', 'kind': nm.SOFT_JAW}, FixedJawTests.SOFT, w,
                        carriage_frames=self.CAR)

    def test_carriage_rides_with_the_moving_jaw(self):
        narrow, wide = self.place(False, 2.0), self.place(False, 5.0)
        self.assertNotIn('carriage1', narrow['occ'])                     # fixed jaw has none
        moved = X.origin(wide['occ']['carriage2'])[1] - X.origin(narrow['occ']['carriage2'])[1]
        jaw_moved = X.origin(wide['occ']['jaw2'])[1] - X.origin(narrow['occ']['jaw2'])[1]
        self.assertAlmostEqual(moved, jaw_moved)                          # same travel as jaw 2
        self.assertAlmostEqual(moved, -3.0)                               # opened 3.0 more

    def test_centering_vise_moves_both(self):
        res = self.place(True, 3.0)
        self.assertIn('carriage1', res['occ'])
        self.assertIn('carriage2', res['occ'])

    def test_rig_carriage(self):
        from qs import rig as R
        out = R.plan(nm.CARRIAGE, {'up': (0, 0, 1), 'bolt': (0, -5, 5), 'face_normal': (0, 1, 0)})
        self.assertEqual(list(out), ['FM_Bolt'])
        self.assertEqual(r(out['FM_Bolt'][1]), (0, 1, 0))


class SeparateCarriageTests(unittest.TestCase):
    # Vise file without the carrier: fixed jaw seat + the ways (top at Z 3), X toward the fixed jaw.
    VISE = {
        'FM_ZP_96': Zup((0, 0, 0), (1, 0, 0)),
        'FM_Center': Zup((0, 0, 5), (1, 0, 0)),
        'FM_JawSeat_A1': Zup((0, 5, 5), (0, -1, 0)),
        'FM_Slide': Zup((0, -3, 3), (0, 1, 0)),
    }
    # Carrier file in its own coordinates: bottom at the origin, jaw screws 2 up, facing +Y.
    CAR = {'FM_Slide': Zup((10, 10, 0), (0, 1, 0)), 'FM_Bolt': Zup((10, 10.2, 2), (0, 1, 0))}

    def place(self, w):
        s = stack()
        s['plate'] = None
        return X.layout(s, None, {'name': 'DX6', 'kind': nm.VISE, 'centering': False}, self.VISE,
                        {'name': 'soft', 'kind': nm.SOFT_JAW}, FixedJawTests.SOFT, w, carriage_frames=self.CAR)

    def test_carrier_sits_on_the_ways_and_jaw2_closes(self):
        res = self.place(3.0)
        car_bottom = X.apply(res['occ']['carriage2'], (10, 10, 0))
        self.assertAlmostEqual(car_bottom[2], 3.0)                        # carrier on the ways
        self.assertAlmostEqual(car_bottom[0], 0.0)                        # centred across
        g1 = X.apply(res['occ']['jaw1'], X.origin(FixedJawTests.SOFT['FM_Grip']))
        g2 = X.apply(res['occ']['jaw2'], X.origin(FixedJawTests.SOFT['FM_Grip']))
        self.assertAlmostEqual(abs(g1[1] - g2[1]), 3.0)                   # jaws close on the width
        self.assertAlmostEqual(g1[2], g2[2])                              # both grips at one height

    def test_validation_and_rig(self):
        self.assertEqual(nm.validate(nm.VISE, list(self.VISE)), [])
        self.assertTrue(nm.validate(nm.VISE, ['FM_ZP_96', 'FM_Center', 'FM_JawSeat_A1']))   # no ways
        from qs import rig as R
        out = R.plan(nm.VISE, {'up': (0, 0, 1), 'x': (0, 1, 0), 'stud': (0, 0, 0), 'center': (0, 0, 5),
                               'seat1': (0, 5, 5), 'ways': (0, -3, 3)})
        self.assertIn('FM_Slide', out)
        self.assertNotIn('FM_JawSeat_A2', out)
        self.assertEqual(r(out['FM_Slide'][1]), (0, 1, 0))                # toward the fixed jaw


class TwoPositionCarrierTests(unittest.TestCase):
    """Self-centering vise whose carriers take the jaw in two places (A, B), jaws reversible. The
    vise has only A (and R) seats; B comes from the carrier's FM_Bolt_B."""
    VISE = dict(FixedJawTests.KURT, FM_JawSeat_R1=FixedJawTests.KURT['FM_JawSeat_A1'],
                FM_JawSeat_R2=FixedJawTests.KURT['FM_JawSeat_A2'])
    # Carrier file: jaw face toward +Y; position B's screw holes 1.5 further back from the face.
    CAR = {'FM_Bolt': Zup((0, 0, 2), (0, 1, 0)), 'FM_Bolt_B': Zup((0, -1.5, 2), (0, 1, 0))}
    JAW = dict(FixedJawTests.SOFT, FM_GripRev=Zup((0, 6, 7), (0, 1, 0)))

    def place(self, pos, w, rev=False):
        s = stack()
        s['plate'] = None
        s['jaws'] = {'urn': 'j', 'position': pos, 'reversed': rev, 'seat': nm.SEAT_STEP}
        return X.layout(s, None, {'name': 'KSC3', 'kind': nm.VISE, 'centering': True}, self.VISE,
                        {'name': 'jaw', 'kind': nm.HARD_JAW}, self.JAW, w, carriage_frames=self.CAR)

    def test_jaws_land_the_same_and_carriers_shift(self):
        a, b = self.place('A', 3.0), self.place('B', 3.0)
        for role in ('jaw1', 'jaw2', 'stock'):
            self.assertEqual(r(X.origin(a['occ'][role])), r(X.origin(b['occ'][role])))
        for role, toward in (('carriage1', -1), ('carriage2', 1)):    # jaw 1 at +Y, jaw 2 at -Y
            # B's holes are 1.5 further back on the carrier, so for the same jaw spot the carrier
            # sits 1.5 closer to the centre.
            shift = X.origin(b['occ'][role])[1] - X.origin(a['occ'][role])[1]
            self.assertAlmostEqual(shift, 1.5 * toward)
            # The B mounting point is right under the jaw's bolt.
            self.assertEqual(r(X.apply(b['occ'][role], X.origin(self.CAR['FM_Bolt_B']))),
                             r(X.origin(b['targets'][role][1])))
        self.assertEqual(b['targets']['carriage1'][0], 'FM_Bolt_B')
        self.assertEqual(a['targets']['carriage1'][0], 'FM_Bolt')

    def test_reversed_on_either_position(self):
        for pos in ('A', 'B'):
            res = self.place(pos, 4.0, rev=True)
            g = X.origin(self.JAW['FM_GripRev'])
            g1, g2 = X.apply(res['occ']['jaw1'], g), X.apply(res['occ']['jaw2'], g)
            self.assertAlmostEqual(abs(g1[1] - g2[1]), 4.0)
            self.assertAlmostEqual((g1[1] + g2[1]) / 2, 0.0)
        legacy = self.place('R', 4.0)                       # position R = A reversed: A's holes
        self.assertEqual(legacy['targets']['carriage1'][0], 'FM_Bolt')

    def test_one_position_carrier_unchanged(self):
        car = {'FM_Bolt': self.CAR['FM_Bolt']}
        self.assertEqual(X.carriage_bolt('A', car), 'FM_Bolt')
        self.assertEqual(X.carriage_bolt('B', car), 'FM_Bolt')     # vise B seats, plain carrier
        self.assertEqual(X.vise_seat_position('B', self.VISE, car), 'B')   # -> missing seat error
        self.assertEqual(X.vise_seat_position('B', self.VISE, self.CAR), 'A')

    def test_separate_carrier_on_ways_uses_the_position(self):
        car = dict(SeparateCarriageTests.CAR, FM_Bolt_B=Zup((10, 8.7, 2), (0, 1, 0)))
        s = stack()
        s['plate'] = None
        s['jaws']['position'] = 'B'
        res = X.layout(s, None, {'name': 'DX6', 'kind': nm.VISE, 'centering': False}, SeparateCarriageTests.VISE,
                       {'name': 'soft', 'kind': nm.SOFT_JAW}, FixedJawTests.SOFT, 3.0, carriage_frames=car)
        g1 = X.apply(res['occ']['jaw1'], X.origin(FixedJawTests.SOFT['FM_Grip']))
        g2 = X.apply(res['occ']['jaw2'], X.origin(FixedJawTests.SOFT['FM_Grip']))
        self.assertAlmostEqual(abs(g1[1] - g2[1]), 3.0)
        self.assertAlmostEqual(X.apply(res['occ']['carriage2'], (10, 10, 0))[2], 3.0)   # still on the ways

    def test_rig_carrier_with_two_positions(self):
        from qs import rig as R
        out = R.plan(nm.CARRIAGE, {'up': (0, 0, 1), 'bolt': (0, 0, 2), 'bolt_b': (0, -1.5, 2),
                                   'face_normal': (0, 1, 0), 'slide': (0, 0, 0)})
        self.assertEqual(sorted(out), ['FM_Bolt', 'FM_Bolt_B', 'FM_Slide'])
        self.assertEqual(r(out['FM_Bolt_B'][1]), (0, 1, 0))
        self.assertEqual(nm.validate(nm.CARRIAGE, list(out)), [])

    def test_names(self):
        self.assertEqual(nm.carrier_bolt_name('A'), 'FM_Bolt')
        self.assertEqual(nm.carrier_bolt_name('R'), 'FM_Bolt')
        self.assertEqual(nm.carrier_bolt_name('b'), 'FM_Bolt_B')
        self.assertEqual(nm.carrier_positions(['FM_Bolt', 'FM_Bolt_B', 'FM_Slide']), ['A', 'B'])
        self.assertEqual(nm.vise_positions(list(self.VISE), list(self.CAR)), ['A', 'B', 'R'])
        self.assertEqual(nm.range_keys(['A', 'B', 'R']), ['A', 'AR', 'B', 'BR', 'R'])
        ranges = nm.parse_ranges('A 0-60, AR 50-110, B 40-100, BR 90-150')
        self.assertEqual(nm.range_key('B', True, ranges), 'BR')
        self.assertEqual(nm.range_key('B', False, ranges), 'B')
        self.assertEqual(nm.range_key('B', True, {'R': (1, 2)}), 'R')   # older single reversed range
        self.assertEqual(nm.range_key('R', True, ranges), 'R')


class UnevenSeatTests(unittest.TestCase):
    """Self-centering vise whose seats aren't the same distance from FM_Center (e.g. lead-screw
    ends rigged as seats). The jaws must still close on the stock width, centred."""
    EVEN = FixedJawTests.KURT
    UNEVEN = dict(FixedJawTests.KURT, FM_JawSeat_A2=Zup((0, -7, 5), (0, 1, 0)))

    def place(self, vise, w):
        s = stack()
        s['plate'] = None
        return X.layout(s, None, {'name': 'Lang', 'kind': nm.VISE, 'centering': True}, vise,
                        {'name': 'soft', 'kind': nm.SOFT_JAW}, FixedJawTests.SOFT, w)

    def grips(self, res):
        g = X.origin(FixedJawTests.SOFT['FM_Grip'])
        return X.apply(res['occ']['jaw1'], g), X.apply(res['occ']['jaw2'], g)

    def test_uneven_seats_close_on_the_width(self):
        for w in (2.0, 4.0, 6.0):
            res = self.place(self.UNEVEN, w)
            g1, g2 = self.grips(res)
            self.assertAlmostEqual(abs(g1[1] - g2[1]), w)          # was 6.0 for 4.0 stock before
            self.assertAlmostEqual((g1[1] + g2[1]) / 2, 0.0)       # centred on FM_Center
            self.assertAlmostEqual(res['gap'], w)
            self.assertAlmostEqual(X.origin(res['occ']['stock'])[1], 0.0)

    def test_even_vise_unchanged(self):
        res = self.place(self.EVEN, 3.0)
        g1, g2 = self.grips(res)
        self.assertAlmostEqual(g1[1], 1.5)
        self.assertAlmostEqual(g2[1], -1.5)
        self.assertAlmostEqual(res['gap'], 3.0)
