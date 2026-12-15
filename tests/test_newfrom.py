import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from qs import newfrom as N  # noqa: E402

PARENT = {'machine': 'dvf1', 'machine_name': 'DVF1', 'stack': 's1', 'stack_name': 'V562X Single',
          'stack_prep': 'p1', 'stack_op2': None, 'stock_spec': {'mode': 'rel_box', 'xy_cm': 0.127},
          'op1_grip': 'dovetail', 'orientation': [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
          'stock_cm': [7.3, 3.8, 2.2], 'dovetail': {'width_cm': 2.5}}


class SeedTests(unittest.TestCase):
    def test_settings_carry_but_not_the_build_record(self):
        s = N.build_seed(PARENT, 'Part-100', True, {}, 'abc')
        for k in ('machine', 'machine_name', 'stack', 'stack_prep', 'stock_spec', 'op1_grip'):
            self.assertEqual(s[k], PARENT[k])
        # Sizes from the parent's build would be wrong for the new part: never copied.
        self.assertNotIn('stock_cm', s)
        self.assertNotIn('dovetail', s)
        self.assertEqual(s['parent'], 'Part-100')
        self.assertEqual(s['id'], 'abc')

    def test_orientation_only_when_kept(self):
        self.assertIn('orientation', N.build_seed(PARENT, 'P', True, {}))
        self.assertNotIn('orientation', N.build_seed(PARENT, 'P', False, {}))

    def test_repick_notes(self):
        s = N.build_seed(PARENT, 'Part-100', True, {'op1': ['2D Contour1: Geometry'], 'op2': []})
        self.assertEqual(N.repick_notes(s, 'op2'), [])
        notes = N.repick_notes(s, 'op1')
        self.assertEqual(len(notes), 1)
        self.assertIn('2D Contour1: Geometry', notes[0])
        self.assertIn('Part-100', notes[0])
        self.assertEqual(N.repick_notes(None, 'op1'), [])

    def test_setup_keys(self):
        self.assertEqual(N.key_for('Op 1'), 'op1')
        self.assertEqual(N.key_for('OP2 Softjaws'), 'softjaw')
        self.assertIsNone(N.key_for('Something else'))

    def test_checks_before_anything_is_made(self):
        ok = N.check(PARENT, {'Op 1': 5}, '/x.step', lambda p: True)
        self.assertEqual(ok, [])
        self.assertTrue(N.check(None, {'Op 1': 5}, None, lambda p: True))
        self.assertTrue(N.check(PARENT, {'Op 1': 0, 'Op 2': 0}, None, lambda p: True))
        self.assertTrue(N.check(PARENT, {'Op 1': 2}, '/missing.step', lambda p: False))
        self.assertTrue(N.check({'stack': 's1'}, {'Op 1': 2}, None, lambda p: True))


if __name__ == '__main__':
    unittest.main()


class SeedExtras(unittest.TestCase):
    def test_ops_and_dv_pct(self):
        from qs import newfrom as NF
        job = {'machine': 'm1', 'dovetail': {'width_cm': 7.5}, 'stock_cm': [12.0, 10.0, 3.0]}
        s = NF.build_seed(job, 'P', True, {}, 'id1', ops={'op1': 4, 'op2': 0})
        self.assertEqual(s['ops'], {'op1': 4})
        self.assertEqual(s['dv_pct'], 75)
        s = NF.build_seed(dict(job, dv_pct=80), 'P', True, {}, 'id1')
        self.assertEqual(s['dv_pct'], 80)
        self.assertNotIn('dv_pct', NF.build_seed({'machine': 'm1'}, 'P', True, {}, 'id1'))


class Slots(unittest.TestCase):
    def test_slots(self):
        from qs.newfrom import slots_for, check
        self.assertEqual(slots_for(['Prep', 'Op 1', 'Op 2', 'OP2 Softjaws']),
                         {'Prep': 'prep', 'Op 1': 'op1', 'Op 2': 'op2', 'OP2 Softjaws': 'softjaw'})
        self.assertEqual(slots_for(['Setup1', 'Setup2']), {'Setup1': 'op1', 'Setup2': 'op2'})
        self.assertEqual(slots_for(['OP10', 'OP20 soft jaws', 'Probe']),
                         {'OP10': 'op1', 'OP20 soft jaws': 'softjaw', 'Probe': 'op2'})
        self.assertEqual(slots_for(['A', 'B', 'C']), {'A': 'op1', 'B': 'op2'})
        self.assertEqual(check({}, {'A': 3}, None, lambda p: True, plain=True), [])
