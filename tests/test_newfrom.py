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

    def test_every_ops_settings_carry(self):
        parent = dict(PARENT, op_count=3, stack_op3='s3', op3_pose='front', op3_turn=True,
                      op3_wcs='model_bottom', op3_offset=4)
        s = N.build_seed(parent, 'P', True, {})
        for k in ('op_count', 'stack_op3', 'op3_pose', 'op3_turn', 'op3_wcs', 'op3_offset'):
            self.assertEqual(s[k], parent[k])

    def test_later_setups_have_slots(self):
        self.assertEqual(N.key_for('OP 3'), 'op3')
        self.assertEqual(N.key_for('op6'), 'op6')
        self.assertEqual(N.key_for('OP2 Softjaws'), 'softjaw')
        self.assertIsNone(N.key_for('OP 7'))

    def test_parent_ops_are_never_generated(self):
        s = N.build_seed(PARENT, 'P', True, {}, ops={'op1': 5, 'op2': 0})
        self.assertTrue(N.has_parent_ops(s, 'op1'))
        self.assertFalse(N.has_parent_ops(s, 'op2'))         # nothing came over: a template's ops
        self.assertFalse(N.has_parent_ops(s, 'softjaw'))
        self.assertFalse(N.has_parent_ops(None, 'op1'))      # not a New From Job job
        self.assertTrue(N.has_parent_ops({'id': 'old'}, 'op1'))   # older seed, count not saved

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
        self.assertEqual(N.check(PARENT, {'Op 1': 0, 'Op 2': 0}, None, lambda p: True), [])
        self.assertEqual(N.check(PARENT, {}, None, lambda p: True), [])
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


class SoftJawSettings(unittest.TestCase):
    PARENT = {'softjaw': {'opening_cm': 6.0, 'depth_cm': 0.5, 'tool_cm': 0.3}}

    def test_the_parents_gap_stays_behind(self):
        from qs import newfrom as NF
        got = NF.soft_jaw_settings(NF.build_seed(self.PARENT, 'P', True, {}, 'id1'))
        self.assertEqual(got, {'depth_cm': 0.5, 'tool_cm': 0.3})
        self.assertEqual(NF.soft_jaw_settings({}), {})
        self.assertEqual(NF.soft_jaw_settings(None), {})

    def test_op2_added_later_starts_with_its_own_gap(self):
        """Built with OP 1 only, so no op2_gap is saved; then Setups goes to 2."""
        from qs import newfrom as NF, softjaw as S
        job = {'op_count': 1, 'softjaw': NF.soft_jaw_settings(NF.build_seed(self.PARENT, 'P', True, {}, 'id1'))}
        self.assertIsNone(S.start_gap(job, 'op2', built=True))


class RenamedSetups(unittest.TestCase):
    def test_case_and_spaces(self):
        from qs.newfrom import key_for
        for n, k in (('OP1', 'op1'), ('op 1', 'op1'), ('Op-2', 'op2'), ('PREP', 'prep'),
                     ('OP2 SOFTJAWS', 'softjaw'), ('Op2Softjaws', 'softjaw')):
            self.assertEqual(key_for(n), k)
        self.assertEqual(key_for('OP3'), 'op3')         # OP 3 .. OP 6 are QuickStack setups too
        self.assertIsNone(key_for('OP7'))
        self.assertIsNone(key_for('Setup1'))
