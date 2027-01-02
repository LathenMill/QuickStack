"""Soft Jaws keeps the pocket clear of the bolts in the jaws."""

import math
import types
import unittest
from unittest import mock

from qs import softjaw as S
from standin import FusionStandIn

SQUARE = [(0, 0), (2, 0), (2, 2), (0, 2)]
mm = lambda cm: '{:.2f} mm'.format(cm * 10)


def pocket(floor, circles=()):
    return [S.Piece(SQUARE, list(circles), floor)]


class BoltRoom(unittest.TestCase):
    def test_over_the_head_is_straight_down(self):
        d, what = S.bolt_room(pocket(3.0), [((1, 1), 0.8, 3.1)], False)
        self.assertAlmostEqual(d, 0.1)
        self.assertEqual(what, S.ROOM_POCKET)

    def test_beside_the_head_is_straight_across(self):
        self.assertAlmostEqual(S.bolt_room(pocket(5.0), [((3, 1), 0.8, 3.1)], False)[0], 0.2)

    def test_past_an_edge_is_the_slant(self):
        d, _ = S.bolt_room(pocket(3.0), [((3.1, 1), 0.8, 3.4)], False)
        self.assertAlmostEqual(d, 0.5)

    def test_into_it_is_0(self):
        self.assertEqual(S.bolt_room(pocket(3.2), [((1, 1), 0.8, 3.1)], False)[0], 0.0)

    def test_no_bolts(self):
        self.assertIsNone(S.bolt_room(pocket(3.0), [], True))

    def test_drill_point_length(self):
        self.assertAlmostEqual(S.drill_tip(0.5), 0.5 / math.tan(math.radians(59)))

    def test_drill_point_goes_past_the_floor(self):
        bolt = [((2.0, 2.0), 0.8, 3.5)]
        circle = [((2.0, 2.0), 0.3)]
        self.assertAlmostEqual(S.bolt_room(pocket(3.0, circle), bolt, False)[0], 0.5)     # an end mill leaves a flat
        d, what = S.bolt_room(pocket(3.0, circle), bolt, True)
        self.assertAlmostEqual(d, 0.5 - S.drill_tip(0.3))
        self.assertEqual(what, S.ROOM_POINT)

    def test_only_the_tip_of_the_point_is_that_deep(self):
        # The head ends short of the drill's centre: the point is not as deep there.
        d, _ = S.bolt_room([S.Piece([(9, 9), (9.1, 9), (9, 9.1)], [((0, 0), 0.5)], 3.0)], [((1.2, 0), 0.8, 3.1)], True)
        self.assertGreater(d, 0.0)
        self.assertLess(d, 0.1)

    def test_nearest_of_all(self):
        bolts = [((1, 1), 0.8, 9.0), ((1, 1), 0.8, 3.25)]
        self.assertAlmostEqual(S.bolt_room(pocket(1.0) + pocket(3.0), bolts, False)[0], 0.25)

    def test_round_shape(self):
        pts = [(2 + 0.8 * math.cos(a), 1 + 0.8 * math.sin(a), z) for a in (0, math.pi / 2, math.pi, 3 * math.pi / 2)
               for z in (3.1, 4.1)]
        mid, r, top = S.round_shape(pts, (2, 1, 3.6), (0.8, 0.8, 0.5))
        self.assertAlmostEqual(mid[0], 2.0)
        self.assertAlmostEqual(r, 0.8)
        self.assertAlmostEqual(top, 3.1)

    def test_domed_top_and_ball(self):
        # A dome's last edge is 1.5 mm below its tip; a ball has no edges at all.
        edge = [(1 + x, 1 + y, 3.2) for x, y in ((0.3, 0), (-0.3, 0), (0, 0.3), (0, -0.3))]
        for pts in (edge, []):
            pin = S.round_shape(pts, (1, 1, 3.55), (0.3, 0.3, 0.5))
            self.assertAlmostEqual(pin[1], 0.3)
            self.assertAlmostEqual(S.bolt_room(pocket(3.0), [pin], False)[0], 0.05)

    def test_bolts_but_no_outline_is_not_plenty_of_room(self):
        with self.assertRaisesRegex(ValueError, 'no outline'):
            S.bolt_room([], [((1, 1), 0.8, 3.1)], False)

    def test_problem_only_below_the_limit(self):
        self.assertIsNone(S.bolt_problem(None, 0.1, mm))
        self.assertIsNone(S.bolt_problem((0.1, S.ROOM_POCKET), 0.1, mm))
        why = S.bolt_problem((0.05, S.ROOM_POINT), 0.1, mm)
        self.assertIn('The drill point of a corner relief comes within 0.50 mm of a soft jaw bolt', why)
        self.assertIn('at least 1.00 mm', why)
        self.assertIn('runs into a soft jaw bolt', S.bolt_problem((0.0, S.ROOM_POCKET), 0.1, mm))


class StopsFirst(FusionStandIn):
    """OK with too little room changes nothing in the job."""
    def setUp(self):
        super().setUp()
        self.sj = self.load('fusion_softjaw')
        self.c = c = object.__new__(self.sj._Controller)
        c.design, c.lib, c.stack, c.held, c.inputs = mock.MagicMock(), mock.MagicMock(), {}, [], mock.MagicMock()
        c.design.unitsManager.formatInternalValue.side_effect = lambda cm, *a: mm(cm)
        c.inputs.itemById.return_value.value = 2.0
        c.lib.range_note.return_value = None
        c.bolt_clear, c._rebuild = 0.1, False
        self.put(mock.patch.object(self.sj, '_width_across', return_value=4.0))
        self.put(mock.patch.object(self.sj, '_measured_held', return_value=[]))
        self.put(mock.patch.object(self.sj.SJ, 'check_gap', return_value=(None, None)))
        self.put(mock.patch.object(self.sj.trail, 'start'))
        self.touched = self.put(mock.patch.object(self.load('fusion_move'), 'unlink',
                                                  side_effect=RuntimeError('went on')))

    def ok(self, **how):
        with mock.patch.object(self.c, 'bolt_room', create=True, **how):
            self.c.execute()

    def test_too_close_is_not_cut(self):
        self.ok(return_value=(0.05, S.ROOM_POCKET))
        self.assertFalse(self.touched.called)
        self.assertFalse(self.c.design.attributes.add.called)
        self.assertIn('nothing in the job was changed', self.boxes[0])
        self.assertIn('within 0.5 mm', self.boxes[0])

    def test_not_measured_is_not_cut(self):
        self.ok(side_effect=ValueError('no outline'))
        self.assertFalse(self.touched.called)
        self.assertIn('could not be checked (no outline)', self.boxes[0])

    def test_enough_room_or_no_bolts_goes_on(self):
        for room in ((0.1, S.ROOM_POCKET), None):
            with self.assertRaisesRegex(RuntimeError, 'went on'):
                self.ok(return_value=room)
        self.assertEqual(self.boxes, [])

    def test_jaws_placed_again_are_checked_before_the_cut(self):
        src = open(self.sj.__file__, encoding='utf-8').read()
        src = src[src.index('    def execute(self)'):]
        again = src.index('too_close, bolt_line = self.bolt_check()      # again')
        self.assertLess(src.index('self.held, self.placed = held, True'), again)
        self.assertLess(src.index('fusion_stack.place_stack('), again)
        self.assertLess(again, src.index(' = cut_jaws('))

    def test_jaws_left_uncut_are_recorded_that_way(self):
        import json
        job = {'softjaw': {'opening_cm': 3.0}, 'stack_op2': 's'}
        setup, fs = mock.MagicMock(), self.load('fusion_setup')
        setup.allOperations.count = 2
        self.c.rebuilt = True
        with mock.patch.object(fs, '_cam'), mock.patch.object(fs, 'find_setup', return_value=setup), \
                mock.patch.object(fs, 'softjaw_setup_after_build') as follows, mock.patch.object(self.c, '_zero'), \
                mock.patch.object(self.sj, '_job', return_value=job), \
                mock.patch.object(self.sj, '_widths', return_value={'prep': 1.0}), \
                mock.patch.object(fs, 'has_setups', return_value=True), \
                mock.patch.object(fs, 'queue_fixtures') as queued:
            said = self.c._left_uncut(3.7)
        self.assertTrue(follows.called)
        self.assertIn('don\'t use them', said)
        self.assertTrue(queued.called)
        wrote = {a.args[1]: json.loads(a.args[2]) for a in self.c.design.attributes.add.call_args_list}
        self.assertEqual(wrote['job'], {'stack_op2': 's', 'op2_gap': 3.7, 'op2_gap_set': True})
        self.assertEqual(wrote['extra_widths'], {'prep': 1.0, 'op2': 3.7})

    def test_jaws_only_moved_keep_their_record(self):
        import json
        self.c.rebuilt = False
        with mock.patch.object(self.sj, '_job', return_value={'softjaw': {'opening_cm': 3.0}}), \
                mock.patch.object(self.sj, '_widths', return_value={}):
            self.assertIn('moved, but not cut', self.c._left_uncut(3.7))
        wrote = {a.args[1]: json.loads(a.args[2]) for a in self.c.design.attributes.add.call_args_list}
        self.assertEqual((wrote['job']['softjaw'], wrote['job']['op2_gap']), ({'opening_cm': 3.0}, 3.7))

    def test_jaws_about_to_be_replaced_are_not_measured(self):
        self.c._rebuild = True
        with mock.patch.object(self.c, 'bolt_room', side_effect=AssertionError('measured the old ones')):
            why, line = self.c.bolt_check()
        self.assertIsNone(why)
        self.assertIn('checked after that', line)
        self.c.placed = True
        with mock.patch.object(self.c, 'bolt_room', return_value=(0.05, S.ROOM_POCKET)):
            self.assertTrue(self.c.bolt_check()[0])

    def test_an_outline_that_is_not_all_read_is_an_error(self):
        line = lambda a, b: (a, b, (1, 0), (1, 0), [a, b])
        box = [line(a, b) for a, b in zip(SQUARE, SQUARE[1:] + SQUARE[:1])]
        stray = line((5, 5), (6, 5))
        for curves, segs in ((4, box), (4, box[:3]), (5, box), (5, box + [stray]), (0, [])):
            with mock.patch.object(self.sj, '_segments', return_value=segs):
                if (curves, segs) == (4, box):
                    self.assertEqual(len(self.sj._all_loops(range(4), 1.0)), 1)
                else:
                    with self.assertRaisesRegex(ValueError, 'could not be read'):
                        self.sj._all_loops(range(curves), 1.0)

    def test_bolts_are_measured_where_the_jaws_will_be(self):
        """The part's middle moved 3 mm since the last Build, and the gap opens: the bolts go with their jaws."""
        from qs import xform
        P = lambda *v: types.SimpleNamespace(x=v[0], y=v[1], z=v[2])
        body = lambda lo, hi: types.SimpleNamespace(pts=[lo, hi], preciseBoundingBox=types.SimpleNamespace(
            minPoint=P(*lo), maxPoint=P(*hi)))
        jaws = {'jaw1': (body((-4, -6, 1), (4, -2, 6)), body((-1, -5, 4), (1, -3, 9))),
                'jaw2': (body((-4, 2, 1), (4, 6, 6)), body((-1, 3, 4), (1, 5, 9)))}
        to = {'jaw1': (0.3, -0.5, 1.0), 'jaw2': (0.3, 0.5, 1.0)}
        px = {r: types.SimpleNamespace(role=r, transform2=None) for r in jaws}
        want = {r: [row[:3] + [d] for row, d in zip(xform.ident(), to[r])] + [[0, 0, 0, 1]] for r in to}
        st = self.load('fusion_stack')
        self.c.held = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
        with mock.patch.object(st, '_layout_placed', return_value=({'occ': want}, {}, px)), \
                mock.patch.object(st, '_m4', return_value=xform.ident()), \
                mock.patch.object(st, 'split_jaw', side_effect=lambda b: ([b[0]], [b[1]])), \
                mock.patch.object(self.load('fusion_setup'), '_bodies', side_effect=lambda o: jaws[o.role]), \
                mock.patch.object(self.sj, '_edge_points', side_effect=lambda b: b.pts):
            top, tall, gap, bolts = self.c._jaws_look(2.0, 5.0)
        self.assertEqual((top, tall, gap), (2.0, 5.0, (-2.5, 2.5)))
        self.assertEqual([b[0] for b in bolts], [(0.3, -4.5), (0.3, 4.5)])
        self.assertAlmostEqual(bolts[0][2], 3.0)

    def test_0_is_not_checked(self):
        self.c.bolt_clear = 0.0
        with self.assertRaisesRegex(RuntimeError, 'went on'):
            self.ok(side_effect=AssertionError('measured'))


if __name__ == '__main__':
    unittest.main()
