"""Adjust position as parameters: the formulas, and catching the job up after one was changed."""

import json
import math
import re
import unittest
from unittest import mock

from qs import moves
from qs import names as nm
from qs import xform as X
from qs.library import saved_shift
from standin import FusionStandIn


def turn(rx, rz):
    a, b = math.radians(rx), math.radians(rz)
    flip = [[1, 0, 0, 0], [0, math.cos(a), -math.sin(a), 0], [0, math.sin(a), math.cos(a), 0], [0, 0, 0, 1]]
    spin = [[math.cos(b), -math.sin(b), 0, 0], [math.sin(b), math.cos(b), 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    return X.mul(spin, flip)


class Formulas(unittest.TestCase):
    def test_names(self):
        self.assertEqual(moves.param_names('op1'), ('OP1_X', 'OP1_Y', 'OP1_Z'))
        self.assertEqual(moves.param_names('op6')[2], 'OP6_Z')
        self.assertEqual(moves.param_names('prep')[0], 'Prep_X')

    def test_text(self):
        self.assertEqual(moves.formula([(1.0, 'OP1_X'), (-1.0, 'OP2_X'), (1e-12, 'OP2_Y')]), 'OP1_X - OP2_X')
        self.assertEqual(moves.formula([(-1.0, 'OP2_Z')]), '-1 * OP2_Z')
        self.assertEqual(moves.formula([(0.5, 'OP2_X'), (-0.8660254, 'OP2_Y')]), '0.5 * OP2_X - 0.8660254 * OP2_Y')
        self.assertEqual(moves.formula([(0.0, 'OP2_X')]), '0 mm')

    def test_same_as_adjust_position(self):
        """A later stack moved by its parameters ends up where Build would lay it out with that shift."""
        shift = (0.3, -0.7, 0.2)
        for rx, rz in ((0, 0), (180, 0), (90, 0), (180, 90), (35, 20)):
            held = X.mul(X.trans((1.0, 2.0, 3.0)), turn(rx, rz))
            res = {'occ': {'stock': X.trans((0, 0, 5)), 'holder': X.trans((1, 0, 2))},
                   'targets': {'stock': ('FM_Stock', X.trans((0, 0, 5)))}}
            plain = X.place_held(res, held)
            moved = X.place_held(X.shift_held(res, shift), held)
            terms = moves.stack_terms('op2', [r[:3] for r in plain['base'][:3]], False)
            vals = moves.values({'op2': shift})
            for i in range(3):
                self.assertAlmostEqual(moved['occ']['holder'][i][3] - plain['occ']['holder'][i][3],
                                       moves.value(terms[i], vals), places=6)

    def test_along_a_turned_joint(self):
        terms, vals = moves.stock_terms(), moves.values({'op1': (1.0, 2.0, 3.0)})
        rot = [r[:3] for r in turn(90, 30)[:3]]
        off = [moves.value(t, vals) for t in moves.along(terms, rot)]
        for r, want in enumerate((1.0, 2.0, 3.0)):
            self.assertAlmostEqual(sum(rot[r][i] * off[i] for i in range(3)), want, places=6)

    def test_text_means_the_value(self):
        vals = moves.values({'op1': (0.3, 0.1, 0.0), 'op2': (0.5, -0.2, 0.7)})
        for t in moves.along(moves.stack_terms('op2', [r[:3] for r in turn(180, 30)[:3]], True),
                             [r[:3] for r in turn(90, 45)[:3]]):
            text = re.sub(r'\b0 mm\b', '0', moves.formula(t))
            self.assertAlmostEqual(eval(text, {}, vals), moves.value(t, vals), places=6)


class CaughtUp(unittest.TestCase):
    HELD = {'op2': X.trans((1.0, 0.0, 9.0)), 'op3': None}

    def test_nothing_changed(self):
        job = {'op2_shift': [1.0, 0.0, 0.0]}
        got = moves.caught_up(job, self.HELD, {'op2': '{}'}, {'op1': (0, 0, 0), 'op2': (1.0, 0, 0)}, saved_shift)
        self.assertEqual(got, (job, self.HELD, {'op2': '{}'}))

    def test_a_later_op(self):
        job, held, sigs = moves.caught_up({'op2_raise': 0.5}, self.HELD, {'op2': '{"a": 1}'},
                                          {'op2': (0.0, 0.0, 0.2)}, saved_shift)
        self.assertEqual(saved_shift(job, 'op2'), (0.0, 0.0, 0.2))
        self.assertEqual(json.loads(sigs['op2']), {'a': 1, 'shift': [0.0, 0.0, 0.2]})
        self.assertEqual(held, self.HELD)

    def test_back_to_zero(self):
        job, _, sigs = moves.caught_up({'op2_shift': [1, 0, 0]}, {}, {'op2': '{"a": 1, "shift": [1, 0, 0]}'},
                                       {'op2': (0.0, 0.0, 0.0)}, saved_shift)
        self.assertIsNone(saved_shift(job, 'op2'))
        self.assertEqual(json.loads(sigs['op2']), {'a': 1})

    def test_op1_takes_the_later_ops_along(self):
        start = {'op1_shift': [0.5, 0, 0]}
        job, held, _ = moves.caught_up(start, self.HELD, {}, {'op1': (0.8, 0.0, 0.1)}, saved_shift)
        self.assertAlmostEqual(held['op2'][0][3], 1.3)
        self.assertAlmostEqual(held['op2'][2][3], 9.1)
        self.assertEqual((start, self.HELD['op2'][0][3]), ({'op1_shift': [0.5, 0, 0]}, 1.0))

    def test_recut(self):
        self.assertFalse(moves.recut(None, (1, 0, 0)))
        self.assertFalse(moves.recut({'depth_cm': 1}, (1, 0, 0)))          # cut before 0.52.0
        self.assertFalse(moves.recut({'cut_shift': [0, 0, 0]}, None))
        self.assertTrue(moves.recut({'cut_shift': [0, 0, 0]}, (0, 0, 0.1)))


class Parameters(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.fm = self.load('fusion_move')

    def design(self, **params):
        d = mock.MagicMock()
        d.userParameters.itemByName.side_effect = params.get
        return d

    def test_never_takes_over_a_parameter_of_the_users(self):
        own = mock.MagicMock(comment='my own', value=3.0)
        with self.assertRaisesRegex(RuntimeError, 'OP2_X'):
            self.fm._set_params(self.design(OP2_X=own), 'op2', (1, 0, 0))
        self.fm._drop_params(self.design(OP2_X=own), 'op2')
        self.assertEqual(own.value, 3.0)
        self.assertFalse(own.deleteMe.called)

    def test_one_that_fails_does_not_stop_the_others(self):
        done = []

        def stack(design, key, *rest):
            if key == 'op2':
                raise RuntimeError('no')
            done.append((key, rest[1]))
            return []
        with mock.patch.object(self.fm, '_set_params'), \
                mock.patch.object(self.fm, '_ground_pieces') as ground, mock.patch.object(self.fm, '_drop_params') as drop, \
                mock.patch.object(self.fm, '_link_stack', side_effect=stack):
            notes = self.fm.link(self.design(), {'op2': None, 'op3': None}, {'op2': 0, 'op3': 0}, op1=True)
        self.assertEqual((len(notes), done), (1, [('op3', 'XYZ')]))
        self.assertEqual(ground.call_args[0][1], 'op2')
        self.assertNotIn('op3', [c[0][1] for c in drop.call_args_list])


class Reminder(FusionStandIn):
    def test_moved_since_the_jaws_were_cut(self):
        fj, fm = self.load('fusion_job'), self.load('fusion_move')
        job = {'softjaw': {'cut_shift': [0, 0, 0]}, 'op2_shift': None}
        with mock.patch.object(fm, 'records', side_effect=lambda d: (job, {}, {})):
            self.assertFalse(fj._moved_since_cut(mock.MagicMock()))
            job['op2_shift'] = [0.0, 0.0, 0.1]
            self.assertTrue(fj._moved_since_cut(mock.MagicMock()))
        self.assertFalse(fj._moved_since_cut(None))            # no design open
        self.adsk.core.MessageBoxButtonTypes.OKButtonType = self.adsk.core.MessageBoxIconTypes.WarningIconType = 0
        fj._warn_recut('Run Soft Jaws again.')
        self.assertIn('Run Soft Jaws again.', self.boxes[0])

    def test_orient_still_opens_after_the_message(self):
        fj, args = self.load('fusion_job'), mock.MagicMock()
        self.adsk.core.MessageBoxButtonTypes.OKButtonType = self.adsk.core.MessageBoxIconTypes.WarningIconType = 0
        with mock.patch.object(fj, '_moved_since_cut', return_value=True), mock.patch.object(fj, '_design'), \
                mock.patch.object(fj, 'OrientController') as ctl:
            ctl.return_value.build.return_value = False
            fj._OrientCreated().notify(args)
        self.assertTrue(ctl.return_value.build.called, self.boxes)
        self.assertEqual(len(self.boxes), 1)
        self.assertIn('OP 2 or its jaws have moved', self.boxes[0])


class EveryOp(FusionStandIn):
    def controller(self, grip):
        fj, c = self.load('fusion_job'), None
        c = fj.OrientController.__new__(fj.OrientController)
        c.built, c.last_rec, c.extra_placed, c.widths, c.held_frames, c.lib = False, {}, {}, {}, {}, mock.MagicMock()
        c._grip, c._op_shift = (lambda: {'type': grip}), (lambda key: None)
        return fj, c

    def test_op1_gets_parameters_without_a_shift(self):
        for grip, block, links in ((nm.GRIP_FLAT, False, 1), (nm.GRIP_FIXTURE, True, 0), (nm.GRIP_FIXTURE, False, 0)):
            fj, c = self.controller(grip)                          # the last: a block that can't move
            c._block_linked = c._op1_linked = block
            fm = self.load('fusion_move')
            with mock.patch.object(fm, 'link_op1', return_value=[]) as link, \
                    mock.patch.object(fm, 'link_jaws', return_value=[]) as jaws, \
                    mock.patch.object(self.load('fusion_stack'), 'jaw_slides', return_value=None):
                self.assertEqual(c._link_op1(mock.MagicMock(), {}, 3.0), '')
            self.assertEqual((link.call_count, jaws.call_count), (links, 1), grip)
            self.assertEqual(c._op1_linked, grip == nm.GRIP_FLAT or block)

    def test_op1_is_left_alone_only_when_nothing_about_it_changed(self):
        fj, c = self.controller(nm.GRIP_FLAT)
        fm, fs = self.load('fusion_move'), self.load('fusion_stack')
        at, res = X.trans((0, 0, 5)), {'occ': {'holder': X.trans((0, 0, 5)), 'stock': X.trans((0, 0, 5))}}

        def same(linked=(0, 0, 0), there=at, jaws=True, grip=nm.GRIP_FLAT):
            c._grip = lambda: {'type': grip}
            with mock.patch.object(fm, 'now', return_value={'op1': linked} if linked else {}), \
                    mock.patch.object(fs, '_layout_placed', return_value=(res, {}, {'holder': mock.MagicMock()})), \
                    mock.patch.object(fs, '_m4', return_value=there), mock.patch.object(fj, '_top_occ'), \
                    mock.patch.object(fs, 'jaw_slides'), mock.patch.object(fm, 'jaws_right', return_value=jaws):
                return c._op1_same(mock.MagicMock(), {'id': 's'}, 3.0)
        self.assertIs(same(), res)
        for changed in ({'linked': None}, {'linked': (0.1, 0, 0)}, {'there': X.trans((0, 0, 5.1))}, {'jaws': False},
                        {'grip': nm.GRIP_FIXTURE}):
            self.assertIsNone(same(**changed), changed)

    def test_only_a_build_that_just_moves_things_waits_to_save(self):
        fj, c = self.controller(nm.GRIP_FLAT)
        for built, only_moved, saved, waits in ((True, True, True, True), (False, True, True, False),
                                                (True, False, True, False), (True, True, False, False)):
            c.built, c.qs_cfg = built, {}
            with mock.patch.object(fj, 'is_saved', return_value=saved), \
                    mock.patch.object(fj, '_save', return_value='Saved.') as save:
                got = c._save_so_far(mock.MagicMock(), 'note', only_moved)
            self.assertEqual((save.called, got == fj.NOT_SAVED_YET), (not waits, waits), (built, only_moved, saved))
        with mock.patch.object(fj.ready, 'on', return_value=True), mock.patch.object(fj, '_save') as save:
            self.assertEqual(c._save_so_far(mock.MagicMock(), 'note', False), fj.NOT_SAVED_YET)
        save.assert_not_called()                        # ready-made stacks: one save, at the end

    def test_a_build_saves_once_for_every_stack_before_the_setups(self):
        """Not after each stack, and never after a stack that failed: Undo has to get the job back."""
        fj, _ = self.controller(nm.GRIP_FLAT)
        with open(fj.__file__, encoding='utf-8') as f:
            src = f.read()
        self.assertEqual(src.count('self._save_so_far('), 1)
        at = src.index('self._save_so_far(')
        failed = src.index('but the stack failed:')
        self.assertLess(failed, at)
        self.assertIn('NOT_SAVED_YET', src[failed:failed + 200])
        self.assertLess(src.index('extra_note += self._link_parameters('), at)
        self.assertLess(at, src.index('fusion_setup.build_setups('))

    def test_soft_jaws_leaves_the_stack_on_its_joints(self):
        """Taking it off and hanging it up again was half the time. Where the jaws can't be cut, it does come off
        before its parameters go."""
        with open(self.load('fusion_softjaw').__file__, encoding='utf-8') as f:
            src = f.read()
        self.assertEqual(src.count('fusion_move.unlink('), 1)
        self.assertIn("fusion_move.unlink(self.design, ('op2',), keep=True)", src)
        lines = [q.strip() for q in src.splitlines()]
        gone = [k for k, q in enumerate(lines) if q == "fusion_move.forget(self.design, 'op2')"]
        self.assertEqual(len(gone), 4)
        for k in gone:
            self.assertEqual(lines[k - 1], "fusion_move.release(self.design, 'op2')")

    def test_adjust_position_has_no_z_on_a_dovetail_fixture(self):
        for grip, shown in ((nm.GRIP_FLAT, True), (nm.GRIP_FIXTURE, False)):
            fj, c = self.controller(grip)
            rows = {}
            c.inputs = mock.MagicMock()
            c.inputs.itemById.side_effect = lambda k: rows.setdefault(k, mock.MagicMock())
            c._later, c._jaw_rows, c._stack = (lambda: []), (lambda *a: None), (lambda: {'fixture': 'f'})
            c._extra_stack = lambda k: None
            c._shift_visibility()
            self.assertTrue(rows['op1_adj'].isVisible)
            self.assertTrue(rows['op1_sx'].isVisible)
            self.assertEqual(bool(rows['op1_sz'].isVisible), shown, grip)


class BlockOnADovetailFixture(unittest.TestCase):
    def at(self, tag, shift, degrees):
        """What the formula says, in cm, for a 10 x 6 cm block."""
        c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
        along = moves.along(moves.stock_terms()[:2] + [[]], [[c, -s, 0], [s, c, 0], [0, 0, 1]])
        text = moves.block_formula(tag, along).replace('3 mm', '0.3').replace('0 mm', '0')
        return eval(text, {'StockX': 10.0, 'StockY': 6.0, 'OP1_X': shift[0], 'OP1_Y': shift[1]})

    def test_the_block_moves_and_the_dovetail_does_not(self):
        self.assertAlmostEqual(self.at('x+', (0.5, 0.2), 0), 5.5)
        self.assertAlmostEqual(self.at('y+', (0.5, 0.2), 0), 3.2)
        self.assertAlmostEqual(self.at('line x+', (0.5, 0.2), 0), 5.8)     # still 3 mm past both ends
        self.assertAlmostEqual(self.at('line x-', (0.5, 0.2), 0), 4.8)
        self.assertEqual(moves.block_formula('x+'), 'StockX / 2 + (0 mm)')
        self.assertEqual(moves.block_formula('line x-', None, 0.635), 'StockX / 2 + 6.35 mm - (0 mm)')
        self.assertEqual(moves.block_formula('line x+'), 'StockX / 2 + 3 mm + (0 mm)')     # as before

    def test_a_turned_fixture_shifts_along_the_machine(self):
        for deg in (90, 180, 270, 30):
            dx, dy = moves.turned_back((0.5, 0.2), deg)
            self.assertAlmostEqual(self.at('x+', (0.5, 0.2), deg), 5.0 + dx, places=5)
            self.assertAlmostEqual(self.at('y+', (0.5, 0.2), deg), 3.0 + dy, places=5)
        self.assertAlmostEqual(moves.turned_back((0.5, 0.0), 90)[1], -0.5)

    def test_later_stacks_follow_only_the_axes_op1_has(self):
        ident = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        names = [n for t in moves.stack_terms('prep', ident, 'XY') for _, n in t]
        self.assertIn('OP1_Y', names)
        self.assertNotIn('OP1_Z', names)
        self.assertIn('OP1_Z', [n for t in moves.stack_terms('prep', ident, True) for _, n in t])


class Jaws(unittest.TestCase):
    def test_soft_gap_is_known_in_jobs_built_before_the_rename(self):
        for name in ('Orient Part', 'Build Job'):
            self.assertTrue(moves.is_soft_gap('QuickStack: OP 2\'s soft jaw gap ({})'.format(name), 'op2'))
            self.assertFalse(moves.is_soft_gap('QuickStack: what OP 2\'s jaws close on ({})'.format(name), 'op2'))
            self.assertFalse(moves.is_soft_gap('QuickStack: OP 3\'s soft jaw gap ({})'.format(name), 'op2'))
        self.assertTrue(moves.is_soft_gap(moves.jaws_comment('op2', True), 'op2'))
        self.assertFalse(moves.is_soft_gap(None, 'op2'))

    def at(self, deg, r):
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        return [[c, -s, 0, r * c], [s, c, 0, r * s], [0, 0, 1, 2.0], [0, 0, 0, 1]]

    def test_each_chuck_jaw_opens_along_its_own_line(self):
        for deg in (0, 60, 120, 180, -60):
            start, per, turn = moves.slide(self.at(deg, 5.0), self.at(deg, 5.5), 7.5)
            self.assertAlmostEqual(math.cos(math.radians(turn - deg)), 1.0)
            for r in range(3):                                     # 4 cm more open: 2 cm further out
                text = moves.slide_formula(start[r], per[r], 'J').replace('cm', '').replace('0 mm', '0')
                self.assertAlmostEqual(eval(text, {'J': 11.5}), self.at(deg, 7.0)[r][3], places=5)

    def test_a_jaw_that_turns_as_it_opens_is_refused(self):
        with self.assertRaises(ValueError):
            moves.slide(self.at(0, 5.0), self.at(5, 5.5), 7.5)

    def test_formula_with_a_fixed_distance(self):
        self.assertEqual(moves.plus(0.0, []), '0 mm')
        self.assertEqual(moves.plus(1.5, []), '1.5000000 cm')
        self.assertEqual(moves.plus(1.5, [(-1.0, 'OP2_X')]), '1.5000000 cm + (-1 * OP2_X)')

    def test_openings_changed_in_fusion_are_read_back(self):
        job, widths = moves.jaws_caught_up({}, {'op1': 5.0, 'op2': 2.0, 'op3': 3.0},
                                           {'op1': (6.0, False), 'op2': (2.5, True), 'op3': (3.5, False)})
        self.assertEqual(job, {'op2_gap': 2.5, 'op2_gap_set': True, 'op3_grip': 3.5})
        self.assertEqual(widths, {'op1': 5.0, 'op2': 2.5, 'op3': 3.5})       # OP 1 closes on the stock
        self.assertEqual(moves.jaws_caught_up({}, {'op2': 2.0}, {'op2': (2.0, True)})[0], {})

    def test_recut_when_the_gap_changed(self):
        cut = {'cut_shift': [0, 0, 0], 'opening_cm': 2.0}
        self.assertTrue(moves.recut(cut, None, 2.5))
        self.assertFalse(moves.recut(cut, None, 2.0))
        self.assertFalse(moves.recut(cut, None))


if __name__ == '__main__':
    unittest.main()
