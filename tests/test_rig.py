import unittest

from qs import names as nm
from qs import rig as R


def r(v):
    return tuple(round(c, 4) + 0.0 for c in v)


class RigTests(unittest.TestCase):
    def test_dovetail_grip_matches_hand_measured_v5_jaw(self):
        # V5 top jaw (Y-up file, cm): top plane Y 7.4274; 45-deg undercut from (3.195, 7.3512)
        # to (3.3254, 7.2208), facing down and toward the centre.
        top = ((4.0, 7.4274, 0.0), (0, 1, 0))
        flank = ((3.2602, 7.2860, 0.0), (-0.70710678, -0.70710678, 0))
        g = R.grip_from_faces(top, flank)
        self.assertEqual(r(g), (3.1188, 7.4274, 0.0))            # same as the RigFixture preset

    def test_vise_plan_matches_v562x_preset(self):
        picks = {'up': (0, 1, 0), 'x': (1, 0, 0), 'stud': (0, 0.0635, 0), 'center': (0, 4.191, 0),
                 'seat1': (5.37, 4.191, 0), 'seat2': (-5.37, 4.191, 0)}
        out = R.plan(nm.VISE, picks, reversible=True)
        self.assertEqual(sorted(out), ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2',
                                       'FM_JawSeat_R1', 'FM_JawSeat_R2', 'FM_ZP_96'])
        o, x, z = out['FM_JawSeat_A1']
        self.assertEqual((r(o), r(x), r(z)), ((5.37, 4.191, 0), (-1, 0, 0), (0, 1, 0)))
        self.assertEqual(r(out['FM_JawSeat_A2'][1]), (1, 0, 0))   # X toward the centre

    def test_jaw_plan(self):
        picks = {'up': (0, 1, 0), 'x': (1, 0, 0), 'bolt': (5.37, 4.191, 0),
                 'grip': (3.1188, 7.4274, 0), 'grip_rev': (5.2212, 7.4274, 0)}
        out = R.plan(nm.HARD_JAW, picks)
        self.assertEqual(r(out['FM_Bolt'][1]), (-1, 0, 0))        # bolt -> grip
        self.assertEqual(r(out['FM_GripRev'][1]), (1, 0, 0))

    def test_plate_positions_named_by_x(self):
        picks = {'up': (0, 1, 0), 'x': (1, 0, 0), 'mount': (0, 0, 0), 'wcs': (0, 10, 0),
                 'receivers': [(9.6, 10, 0), (-9.6, 10, 0), (0, 10, 0)]}
        out = R.plan(nm.PLATE, picks)
        self.assertEqual(sorted(k for k in out if k.startswith('FM_ZP_')),
                         ['FM_ZP_Center_96', 'FM_ZP_Left_96', 'FM_ZP_Right_96'])
        self.assertEqual(r(out['FM_ZP_Left_96'][0]), (-9.6, 10, 0))

    def test_x_edge_need_not_be_flat(self):
        o, x, z = R.frame((0, 0, 0), (1, 0.3, 0), (0, 1, 0))
        self.assertEqual(r(x), (1, 0, 0))
        with self.assertRaises(R.RigError):
            R.frame((0, 0, 0), (0, 2, 0), (0, 1, 0))

    def test_parallel_faces_rejected(self):
        with self.assertRaises(R.RigError):
            R.grip_from_faces(((0, 1, 0), (0, 1, 0)), ((0, 2, 0), (0, 1, 0)))


class RigRiserTests(unittest.TestCase):
    def test_riser_plan(self):
        out = R.plan(nm.RISER, {'up': (0, 0, 1), 'x': (1, 0, 0), 'stud': (0, 0, 0),
                                'receivers': [(0, 0, 10)]})
        self.assertEqual(sorted(out), ['FM_ZP_96', 'FM_ZP_Center_96'])
        self.assertEqual(r(out['FM_ZP_Center_96'][0]), (0, 0, 10))


class ReceiverHoleTests(unittest.TestCase):
    UP, X = (0, 1, 0), (1, 0, 0)

    def test_four_holes_are_one_receiver(self):
        holes = [(4.8, 10, 4.8), (-4.8, 10, 4.8), (4.8, 10, -4.8), (-4.8, 10, -4.8)]
        out = R.plan(nm.PLATE, {'up': self.UP, 'x': self.X, 'mount': (0, 0, 0), 'wcs': (0, 10, 0),
                                'receivers': holes})
        recv = [k for k in out if k.startswith('FM_ZP_')]
        self.assertEqual(recv, ['FM_ZP_Center_96'])
        self.assertEqual(r(out['FM_ZP_Center_96'][0]), (0, 10, 0))

    def test_rl96a_grid_gives_three_positions(self):
        holes = [(x, 10, z) for x in (-14.4, -4.8, 4.8, 14.4) for z in (-4.8, 4.8)]
        out = R.plan(nm.PLATE, {'up': self.UP, 'x': self.X, 'mount': (0, 0, 0), 'wcs': (0, 10, 0),
                                'receivers': holes})
        self.assertEqual(r(out['FM_ZP_Left_96'][0]), (-9.6, 10, 0))
        self.assertEqual(r(out['FM_ZP_Center_96'][0]), (0, 10, 0))
        self.assertEqual(r(out['FM_ZP_Right_96'][0]), (9.6, 10, 0))
        self.assertEqual(len([k for k in out if k.startswith('FM_ZP_')]), 3)

    def test_riser_holes(self):
        holes = [(x, y, 13.0) for x in (-4.8, 4.8) for y in (-4.8, 4.8)]
        out = R.plan(nm.RISER, {'up': (0, 0, 1), 'x': (1, 0, 0), 'stud': (0, 0, 0), 'receivers': holes})
        self.assertEqual(r(out['FM_ZP_Center_96'][0]), (0, 0, 13.0))

    def test_centres_still_work(self):
        out = R.plan(nm.PLATE, {'up': self.UP, 'x': self.X, 'mount': (0, 0, 0), 'wcs': (0, 10, 0),
                                'receivers': [(-9.6, 10, 0), (9.6, 10, 0)]})
        self.assertEqual(sorted(k for k in out if k.startswith('FM_ZP_')),
                         ['FM_ZP_Left_96', 'FM_ZP_Right_96'])

    def test_52_pattern(self):
        holes = [(x, 0, z) for x in (-2.6, 2.6) for z in (-2.6, 2.6)]
        self.assertEqual(len(R.receivers_from_holes(holes, '52', (1, 0, 0), (0, 1, 0))), 1)
        self.assertIsNone(R.receivers_from_holes(holes, '96', (1, 0, 0), (0, 1, 0)))


class WaysAlignmentTests(unittest.TestCase):
    def test_side_rail_pick_stays_square_and_centred(self):
        # Jaw travel along Y; fixed jaw screws centred at X 0; the click landed on a side rail at X 4.
        out = R.plan(nm.VISE, {'up': (0, 0, 1), 'x': (0, -1, 0), 'stud': (0, 0, 0), 'center': (0, 0, 5),
                               'seat1': (0, 5, 5), 'ways': (4.0, -3, 3)})
        o, x, z = out['FM_Slide']
        self.assertEqual(r(x), (0, 1, 0))           # square to the vise, toward the fixed jaw
        self.assertEqual(r(o), (0, -3, 3))          # on the centre line, at the ways height

    def test_carriage_slide_under_its_screws(self):
        out = R.plan(nm.CARRIAGE, {'up': (0, 0, 1), 'bolt': (10, 10.2, 2), 'face_normal': (0, 1, 0),
                                   'slide': (12.5, 9.0, 0)})
        o, x, z = out['FM_Slide']
        self.assertEqual(r(o), (10, 9.0, 0))        # sideways under the bolt, bottom height kept
        self.assertEqual(r(x), (0, 1, 0))


class SeatDirectionTests(unittest.TestCase):
    def test_off_centre_vise_centre_still_square(self):
        out = R.plan(nm.VISE, {'up': (0, 0, 1), 'x': (0, 1, 0), 'stud': (0, 0, 0), 'center': (3.0, -1, 5),
                               'seat1': (0, 5, 5), 'seat2': (0, -5, 5)})
        self.assertEqual(r(out['FM_JawSeat_A1'][1]), (0, -1, 0))
        self.assertEqual(r(out['FM_JawSeat_A2'][1]), (0, 1, 0))


class CrossEdgeTests(unittest.TestCase):
    def test_x_along_picked_across_the_vise_still_works(self):
        # Jaw travel is along Y, but the edge picked for X along runs across (along X).
        out = R.plan(nm.VISE, {'up': (0, 0, 1), 'x': (1, 0, 0), 'stud': (0, 0, 0), 'center': (0.4, 0, 5),
                               'seat1': (0, 5, 5), 'ways': (4.0, -3, 3)})
        self.assertEqual(r(out['FM_JawSeat_A1'][1]), (0, -1, 0))     # toward the other jaw
        o, x, z = out['FM_Slide']
        self.assertEqual(r(x), (0, 1, 0))                            # toward the fixed jaw
        self.assertEqual(r(o), (0, -3, 3))                           # on the centre line


class SitsOnFaceTests(unittest.TestCase):
    """The KSC3 numbers (cm, Y-up files): the jaw's key is 0.42 tall but the carrier's slot is 0.46
    deep, so a key-bottom / slot-floor rig sank the jaw 0.4 mm. The face it sits on fixes that."""

    def test_jaw_mount_moved_up_to_its_bottom_face(self):
        picks = {'up': (0, 1, 0), 'x': (1, 0, 0), 'bolt': (0, -0.42, 0), 'grip': (0, 3.0, -2.496),
                 'rest': ((5.0, 0.0, 1.0), (0, -1, 0))}            # bottom face, pointing down
        out = R.plan(nm.HARD_JAW, picks)
        self.assertEqual(r(out['FM_Bolt'][0]), (0, 0, 0))
        self.assertEqual(r(out['FM_Grip'][0]), (0, 3.0, -2.496))  # the grip is left alone

    def test_carrier_mounts_moved_up_to_its_top_face(self):
        picks = {'up': (0, 1, 0), 'face_normal': (0, 0, -1), 'bolt': (0, 2.83, -0.576),
                 'bolt_b': (0, 2.83, 1.394), 'slide': (0, 0.7935, 1.0),
                 'rest': ((2.0, 3.29, -2.0), (0, 1, 0))}
        out = R.plan(nm.CARRIAGE, picks)
        self.assertEqual(r(out['FM_Bolt'][0]), (0, 3.29, -0.576))
        self.assertEqual(r(out['FM_Bolt_B'][0]), (0, 3.29, 1.394))
        self.assertEqual(r(out['FM_Slide'][0])[1], 0.7935)        # its bottom stays at the bottom

    def test_vise_seats_moved_to_the_face_and_jaw_lands_on_the_carrier(self):
        picks = {'up': (0, 1, 0), 'x': (0, 0, 1), 'stud': (0, 0, 0), 'center': (0, 4.385, 0),
                 'seat1': (0, 4.54, 3.053), 'seat2': (0, 4.54, -3.053),
                 'rest': ((5.0, 5.0, 0.0), (0, 1, 0))}             # the base's top rail
        out = R.plan(nm.VISE, picks, reversible=True)
        for name in ('FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_JawSeat_R1'):
            self.assertAlmostEqual(out[name][0][1], 5.0)
        self.assertEqual(r(out['FM_JawSeat_A1'][0])[2], 3.053)    # still on its centreline

    def test_up_from_the_face(self):
        self.assertEqual(r(R.rest_up(((0, 0, 0), (0, -1, 0)), flips=True)), (0, 1, 0))
        self.assertEqual(r(R.rest_up(((0, 0, 0), (0, 1, 0)))), (0, 1, 0))

    def test_face_must_be_level(self):
        picks = {'up': (0, 1, 0), 'x': (1, 0, 0), 'bolt': (0, -0.42, 0), 'grip': (0, 3.0, -2.5),
                 'rest': ((0, 0, 0), (1, 0, 0))}
        with self.assertRaises(R.RigError):
            R.plan(nm.HARD_JAW, picks)


def _frames(plan_out):
    """R.plan output as the 4x4 frames Fusion would read back."""
    from qs import orient as om
    from qs import xform as X
    return {n: X.frame(o, x, om.cross(z, x), z) for n, (o, x, z) in plan_out.items()}


class BothJawsOnCarriersTests(unittest.TestCase):
    """Jaws mount on > Both jaws on separate carriers: the vise seats are made on the centre line
    at the Jaws sit on height, with nothing clicked on the carriers. The KSC3 base (Y-up file, cm)
    was rigged with X along across the vise, so the travel (file Z) comes from the Jaw travel edge."""
    BASE = {'up': (0, 1, 0), 'x': (-1, 0, 0), 'stud': (0, 0, 0), 'center': (0, 4.385, 0),
            'rest': ((5.0, 5.0, 0.0), (0, 1, 0))}

    def plan(self, **extra):
        picks = dict(self.BASE, **extra)
        return R.plan(nm.VISE, picks, reversible=True)

    def test_seats_on_centre_line_at_face_height(self):
        out = self.plan(carriers=True, travel=(0, 0, -3))
        self.assertEqual(r(out['FM_JawSeat_A1'][0]), (0, 5.0, R.CARRIER_SEAT_CM))
        self.assertEqual(r(out['FM_JawSeat_A2'][0]), (0, 5.0, -R.CARRIER_SEAT_CM))
        self.assertEqual(r(out['FM_JawSeat_A1'][1]), (0, 0, -1))     # X toward the centre
        self.assertIn('FM_JawSeat_R2', out)
        self.assertNotIn(nm.SLIDE, out)

    def test_travel_edge_direction_doesnt_matter(self):
        a = self.plan(carriers=True, travel=(0, 0, 1))
        b = self.plan(carriers=True, travel=(0.1, 0, -1))
        self.assertEqual(r(a['FM_JawSeat_A1'][0]), r(b['FM_JawSeat_A1'][0]))

    def test_no_travel_edge_means_along_x(self):
        out = self.plan(carriers=True)
        self.assertEqual(r(out['FM_JawSeat_A1'][0])[2], 0.0)
        self.assertAlmostEqual(abs(out['FM_JawSeat_A1'][0][0]), R.CARRIER_SEAT_CM)

    def test_face_is_required(self):
        picks = dict(self.BASE, carriers=True)
        del picks['rest']
        with self.assertRaises(R.RigError):
            R.plan(nm.VISE, picks)

    def test_stack_lands_the_same_as_clicking_the_carrier_slots(self):
        """Laid out with the KSC3 jaw and carrier, both rigs put every part in the same place
        (the old one with its seats clicked on inserted carriers, moved to the face height)."""
        from qs import xform as X
        from tests.test_adapter import JAW, M
        jaw = {'FM_Bolt': JAW['FM_Bolt'], 'FM_Grip': JAW['FM_Grip']}
        jaw['FM_Bolt'] = M([0, -1, 0, 0, 0, 0, 1, 0.0, -1, 0, 0, 0])       # on its bottom face
        carrier = _frames(R.plan(nm.CARRIAGE, {
            'up': (0, 1, 0), 'face_normal': (0, 0, -1), 'bolt': (0, 2.83, -0.576),
            'bolt_b': (0, 2.83, 1.394), 'slide': (0, 0.7935, 1.0), 'rest': ((2, 3.29, -2), (0, 1, 0))}))
        clicked = _frames(self.plan(seat1=(0, 4.54, 3.053), seat2=(0, 4.54, -3.053)))
        auto = _frames(self.plan(carriers=True, travel=(0, 0, 1)))
        holder = {'name': 'KSC3', 'kind': nm.VISE, 'carriage': 'c'}
        jawe = {'name': 'jaw', 'kind': nm.HARD_JAW}
        stack = {'fixture': 'v', 'jaws': {'urn': 'j', 'position': 'B', 'seat': nm.SEAT_STEP},
                 'offsets': {}}
        plate = None                                   # bolted straight to the table
        for w in (2.0, 6.0):
            a = X.layout(stack, plate, holder, clicked, jawe, jaw, w, carriage_frames=carrier)
            b = X.layout(stack, plate, holder, auto, jawe, jaw, w, carriage_frames=carrier)
            for role in ('jaw1', 'jaw2', 'carriage1', 'carriage2', 'stock'):
                for i in range(3):
                    for j in range(4):
                        self.assertAlmostEqual(a['occ'][role][i][j], b['occ'][role][i][j], 6,
                                               msg='{} at {} cm'.format(role, w))


class CarrierWarningTests(unittest.TestCase):
    def test_warnings(self):
        self.assertEqual(R.carrier_warnings(R.ON_CARRIERS, True, True), [])
        self.assertEqual(len(R.carrier_warnings(R.ON_CARRIERS, False, False)), 2)
        self.assertIn('Sliding carrier', R.carrier_warnings(R.ON_CARRIERS, False, True)[0])
        self.assertIn('Both jaws move', R.carrier_warnings(R.ON_CARRIERS, True, False)[0])
        self.assertEqual(R.carrier_warnings(None, False, False), [])     # rigged before 0.37.5
        self.assertEqual(R.carrier_warnings(R.ON_VISE, False, False), [])


class ReRigTests(unittest.TestCase):
    def test_only_rigs_own_vise_origins_are_removed(self):
        for name in ('FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_JawSeat_R1', 'FM_JawSeat_R2', 'FM_Slide'):
            self.assertTrue(R.vise_origin_rig_makes(name), name)
        for name in ('FM_JawSeat_B1', 'FM_JawSeat_B2', 'FM_JawSeat_A3', 'FM_Center', 'FM_ZP_96',
                     'FM_BaseTop'):
            self.assertFalse(R.vise_origin_rig_makes(name), name)
