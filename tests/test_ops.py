import unittest

from qs import names as nm
from qs import ops
from qs import xform as X
from tests.test_xform import PLATE, VISE, JAW, stack, r

PART = ((-2.0, -1.5, 0.3), (2.0, 1.5, 2.3))        # part box in OP 1 stock coordinates: 4 x 3 x 2


def dot(a, b):
    return sum(p * q for p, q in zip(a, b))


class CountTests(unittest.TestCase):
    def test_new_job_starts_with_op1_only(self):
        self.assertEqual(ops.start_count({}, built=False), 1)

    def test_old_jobs_keep_op2(self):
        # Oriented before the count was saved: they always had OP 2.
        self.assertEqual(ops.start_count({'stack_op2': None}, built=True), 2)
        self.assertEqual(ops.start_count({'stack_op2': 'abc'}, built=False), 2)   # New From Job parent
        self.assertEqual(ops.start_count({'stack_op2': None}, built=False), 2)    # ... with no OP 2 stack
        self.assertEqual(ops.start_count({'machine': 'm'}, built=False), 1)

    def test_saved_count_wins_and_is_clamped(self):
        self.assertEqual(ops.start_count({'op_count': 1, 'stack_op2': 'abc'}, built=True), 1)
        self.assertEqual(ops.start_count({'op_count': 4}, built=True), 4)
        self.assertEqual(ops.start_count({'op_count': 40}, built=True), ops.MAX_OPS)
        self.assertEqual(ops.start_count({'op_count': 'x'}, built=False), 1)

    def test_keys_names_offsets(self):
        self.assertEqual(ops.later_keys(1), [])
        self.assertEqual(ops.later_keys(3), ['op2', 'op3'])
        self.assertEqual(ops.all_later_keys(), ['op2', 'op3', 'op4', 'op5', 'op6'])
        self.assertEqual(ops.name(3), 'OP 3')
        self.assertEqual(ops.number('op4'), 4)
        self.assertIsNone(ops.number('prep'))
        self.assertIsNone(ops.number('op9'))
        self.assertEqual([ops.default_offset(n) for n in range(2, 7)], [2, 3, 4, 5, 6])   # G55..G59

    def test_pose_labels_round_trip(self):
        for k, label in ops.POSES:
            self.assertEqual(ops.pose_from_label(label), k)
        self.assertEqual(ops.pose('nonsense'), ops.POSE_TOP)


class PoseTests(unittest.TestCase):
    def test_flip_is_the_classic_op2_frame(self):
        S = X.mul(X.trans((1.0, 2.0, 3.0)), X.rotz(90))
        point, x, y, z, width = ops.held_pose(*PART)
        self.assertEqual(point, (0.0, 0.0, 2.3))
        self.assertEqual(width, 3.0)
        self.assertTrue(X.close(X.held_frame(S, point, x, y, z), X.flipped_frame(S, point)))

    def test_every_pose_is_right_handed_and_sits_on_its_side(self):
        lo, hi = PART
        for k, _ in ops.POSES:
            if k == ops.POSE_FACE:
                continue
            for turn in (False, True):
                point, x, y, z, width = ops.held_pose(lo, hi, k, turn)
                self.assertEqual(ops._cross(x, y), z, (k, turn))
                # z points from the side that sits down into the part: the part is all above point.
                for c in [(a, b, d) for a in (lo[0], hi[0]) for b in (lo[1], hi[1]) for d in (lo[2], hi[2])]:
                    self.assertGreaterEqual(dot([c[i] - point[i] for i in range(3)], z), -1e-9, (k, turn))
                self.assertAlmostEqual(width, sum(abs(y[i]) * (hi[i] - lo[i]) for i in range(3)))

    def test_widths(self):
        lo, hi = PART
        w = {(k, t): round(ops.held_pose(lo, hi, k, t)[4], 9) for k, _ in ops.POSES for t in (False, True)
             if k != ops.POSE_FACE}
        self.assertEqual(w[('top', False)], 3.0)     # across Y
        self.assertEqual(w[('top', True)], 4.0)      # turned: across X
        self.assertEqual(w[('bottom', False)], 3.0)
        self.assertEqual(w[('front', False)], 2.0)   # on its side: across the part's height
        self.assertEqual(w[('front', True)], 4.0)
        self.assertEqual(w[('left', False)], 3.0)    # on its end
        self.assertEqual(w[('left', True)], 2.0)

    def test_side_points(self):
        lo, hi = PART
        self.assertEqual(r(ops.held_pose(lo, hi, 'front')[0]), r((0.0, -1.5, 1.3)))
        self.assertEqual(r(ops.held_pose(lo, hi, 'right')[0]), r((2.0, 0.0, 1.3)))
        self.assertEqual(r(ops.held_pose(lo, hi, 'bottom')[0]), r((0.0, 0.0, 0.3)))


def corners(lo, hi):
    return [(a, b, c) for a in (lo[0], hi[0]) for b in (lo[1], hi[1]) for c in (lo[2], hi[2])]


def extents_along(points, axes):
    """What Fusion's oriented bounding box gives: the points' tight extents along each axis."""
    proj = [[dot(p, a) for p in points] for a in axes]
    return tuple(min(v) for v in proj), tuple(max(v) for v in proj)


class PickedFaceTests(unittest.TestCase):
    def test_a_picked_box_side_matches_its_named_pose(self):
        lo, hi = PART
        for k, _ in ops.POSES:
            if k == ops.POSE_FACE:
                continue
            for turn in (False, True):
                point, x, y, z, width = ops.held_pose(lo, hi, k, turn)
                fx, fy, fz = ops.face_axes(ops._DOWN[k], turn)
                self.assertEqual(r(fx) + r(fy) + r(fz), r(x) + r(y) + r(z), (k, turn))
                fp, fw = ops.held_point(fx, fy, fz, *extents_along(corners(lo, hi), (fx, fy, fz)))
                self.assertEqual(r(fp), r(point), (k, turn))
                self.assertAlmostEqual(fw, width)

    def test_angled_face(self):
        # A 45 degree chamfer between the front and the top: the part sits on it tilted.
        a = 0.5 ** 0.5
        x, y, z = ops.face_axes((0.0, -a, a))
        self.assertEqual(r(z), r((0.0, a, -a)))                   # into the part
        self.assertEqual(r(y), r((0.0, a, a)))                    # across the jaws: up the chamfer
        self.assertEqual(r(x), (-1.0, 0.0, 0.0))
        self.assertEqual(r(ops._cross(x, y)), r(z))
        # A 4 x 3 x 2 block cut by that chamfer (1 unit back on each face) sits on the chamfer face.
        pts = [(sx, py, pz) for sx in (-2.0, 2.0) for py, pz in
               ((-1.5, 0.3), (1.5, 0.3), (1.5, 2.3), (-0.5, 2.3), (-1.5, 1.3))]
        point, width = ops.held_point(x, y, z, *extents_along(pts, (x, y, z)))
        self.assertAlmostEqual(dot(point, z), dot((0.0, -1.5, 1.3), z))   # on the chamfer plane
        for p in pts:
            self.assertGreaterEqual(dot(p, z) - dot(point, z), -1e-9)     # whole part on top of it
        self.assertAlmostEqual(dot(point, x), 0.0)                        # centred along the jaws

    def test_face_pose_is_a_valid_choice(self):
        self.assertEqual(ops.pose('face'), ops.POSE_FACE)
        self.assertEqual(ops.pose_from_label('Face I pick'), ops.POSE_FACE)
        with self.assertRaises(ValueError):
            ops.held_pose(PART[0], PART[1], ops.POSE_FACE)


class TurnAndXAlongTests(unittest.TestCase):
    def test_saved_turns(self):
        self.assertEqual([ops.quarter_turns(v) for v in (None, False, True, 0, 90, 180, 270, 360, '90', 'x')],
                         [0, 0, 1, 0, 1, 2, 3, 0, 1, 0])
        self.assertEqual([ops.turn_label(q) for q in range(4)], ['0°', '90°', '180°', '270°'])
        self.assertEqual(ops.turn_from_label('180°'), 2)

    def test_turns_spin_about_z(self):
        lo, hi = PART
        _, x0, y0, z0, w0 = ops.held_pose(lo, hi, 'top', 0)
        _, x2, y2, z2, w2 = ops.held_pose(lo, hi, 'top', 180)
        self.assertEqual(r(x2) + r(y2), r(tuple(-c for c in x0)) + r(tuple(-c for c in y0)))
        self.assertEqual(z2, z0)
        self.assertEqual(w2, w0)
        _, x3, y3, _, w3 = ops.held_pose(lo, hi, 'top', 270)
        _, x1, y1, _, w1 = ops.held_pose(lo, hi, 'top', 90)
        self.assertEqual(r(x3), r(tuple(-c for c in x1)))
        self.assertEqual(round(w3, 9), round(w1, 9))
        self.assertEqual(ops.held_pose(lo, hi, 'top', True)[1:4], ops.held_pose(lo, hi, 'top', 90)[1:4])

    def test_x_along_sets_x_on_the_jaws(self):
        # Flipped (OP 1 top down), X along a 45 degree edge on the top face.
        a = 0.5 ** 0.5
        x, y, z = ops.face_axes((0, 0, 1), x_along=(a, a, 0.0))
        self.assertEqual(r(z), (0.0, 0.0, -1.0))
        self.assertEqual(r(x), r((a, a, 0.0)))
        self.assertEqual(r(ops._cross(x, y)), r(z))
        # An edge that isn't flat on the face is laid flat; the other way round is a half turn.
        x, y, z = ops.face_axes((0, 0, 1), x_along=(1.0, 0.0, 0.5))
        self.assertEqual(r(x), (1.0, 0.0, 0.0))
        xr = ops.face_axes((0, 0, 1), x_along=(-1.0, 0.0, 0.0))[0]
        self.assertEqual(r(ops.face_axes((0, 0, 1), turn=180, x_along=(1.0, 0.0, 0.0))[0]), r(xr))

    def test_x_along_straight_up_is_refused(self):
        with self.assertRaises(ValueError):
            ops.face_axes((0, 0, 1), x_along=(0.0, 0.01, 1.0))

    def test_x_along_measured_on_the_part(self):
        # 45 degrees on a flipped 4 x 3 x 2 block: the jaws close across its diagonal extent.
        lo, hi = PART
        a = 0.5 ** 0.5
        x, y, z = ops.face_axes((0, 0, 1), x_along=(a, a, 0.0))
        point, width = ops.held_point(x, y, z, *extents_along(corners(lo, hi), (x, y, z)))
        self.assertAlmostEqual(width, 7.0 * a)                 # (4 + 3) / sqrt 2
        self.assertEqual(r(point), r((0.0, 0.0, 2.3)))         # centre of the top face


class PoseChangeTests(unittest.TestCase):
    def test_same_pose_compares_equal(self):
        rec = {'op2_pose': 'face', 'op2_turn': 90, 'op2_face_n': [0.57735026, -0.5773502, 0.5773503],
               'op2_x_dir': [1.0, 0.0, 0.0]}
        now = ops.pose_signature('face', 1, (0.5773503, -0.5773503, 0.5773503), (1.0, 1e-9, 0.0))
        self.assertEqual(ops.saved_signature(rec, 'op2'), now)

    def test_turn_side_face_or_edge_change_it(self):
        rec = {'op2_pose': 'top', 'op2_turn': 0}
        base = ops.saved_signature(rec, 'op2')
        self.assertEqual(base, ops.pose_signature('top', 0))
        self.assertNotEqual(base, ops.pose_signature('top', 1))
        self.assertNotEqual(base, ops.pose_signature('front', 0))
        self.assertNotEqual(base, ops.pose_signature('top', 0, x_dir=(0.0, 1.0, 0.0)))

    def test_old_jobs_were_the_plain_flip(self):
        self.assertEqual(ops.saved_signature({}, 'op2'), ops.pose_signature('top', 0))
        self.assertEqual(ops.saved_signature({'op2_turn': True}, 'op2'), ops.pose_signature('top', 1))
        self.assertEqual(ops.saved_signature({'op2_turn': 270}, 'op2'), ops.pose_signature('top', 3))

    def test_a_face_only_counts_on_face_i_pick(self):
        self.assertEqual(ops.pose_signature('top', 0, face_n=(0, 0, 1)), ops.pose_signature('top', 0))


class SideOpStackTests(unittest.TestCase):
    def test_op3_stack_holds_the_part_on_its_front_side(self):
        V, J = {'name': 'MG', 'kind': nm.VISE}, {'name': 'MG jaw', 'kind': nm.HARD_JAW}
        op1 = X.layout(stack(), PLATE, V, VISE, J, JAW, 5.0)
        S = op1['occ']['stock']
        point, x, y, z, width = ops.held_pose(PART[0], PART[1], ops.POSE_FRONT)
        held = X.held_frame(S, point, x, y, z)
        op3 = X.place_held(X.layout(stack(), PLATE, V, VISE, J, JAW, width), held)
        g1 = X.apply(op3['occ']['jaw1'], X.origin(JAW['FM_Grip']))
        g2 = X.apply(op3['occ']['jaw2'], X.origin(JAW['FM_Grip']))
        front = X.apply(S, point)
        sy = X.axis(S, 1)
        sz = X.axis(S, 2)
        # The grip ledges sit in the plane of the part's front face (OP 1 -Y) ...
        self.assertAlmostEqual(dot(g1, sy), dot(front, sy))
        self.assertAlmostEqual(dot(g2, sy), dot(front, sy))
        # ... and the jaws close on the part's top and bottom (its 2.0 height), centred on it.
        self.assertAlmostEqual(abs(dot(g1, sz) - dot(g2, sz)), 2.0)
        self.assertAlmostEqual((dot(g1, sz) + dot(g2, sz)) / 2, dot(front, sz))
        # The plate sits in front of the part (OP 1 -Y side), its Z pointing back at the part.
        plate_z = [a - b for a, b in zip(X.apply(op3['occ']['plate'], (0, 1, 0)),
                                         X.apply(op3['occ']['plate'], (0, 0, 0)))]   # Y-up file
        self.assertEqual(r(plate_z), r(sy))
        self.assertLess(dot(X.origin(op3['occ']['plate']), sy), dot(front, sy))


if __name__ == '__main__':
    unittest.main()
