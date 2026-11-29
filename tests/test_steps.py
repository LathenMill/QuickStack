import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from qs import steps as S  # noqa: E402


class StepsTest(unittest.TestCase):
    def test_orient_and_adjust_steps(self):
        self.assertEqual(S.steps_for(False), [S.ORIENT, S.HOLD, S.STOCK, S.REVIEW])
        self.assertEqual(S.steps_for(True), [S.HOLD, S.STOCK, S.REVIEW])

    def test_one_group_at_a_time(self):
        st = S.steps_for(False)
        for i, s in enumerate(st):
            vis = S.visible_groups(st, i, False)
            self.assertEqual([g for g, v in vis.items() if v], [S.GROUPS[s]])

    def test_show_all_is_the_old_dialog(self):
        st = S.steps_for(False)
        vis = S.visible_groups(st, 0, True)
        self.assertTrue(vis['g_orient'] and vis['g_hold'] and vis['g_stock'])
        self.assertFalse(vis['g_review'])

    def test_adjust_never_shows_orient(self):
        st = S.steps_for(True)
        for i in range(len(st)):
            self.assertNotIn('g_orient', S.visible_groups(st, i, False))

    def test_clamp(self):
        st = S.steps_for(False)
        self.assertEqual(S.clamp(-3, st), 0)
        self.assertEqual(S.clamp(99, st), 3)
        self.assertEqual(S.header(st, 99), 'Step 4 of 4: Check and build')

    def test_gate(self):
        self.assertTrue(S.can_go_next(S.ORIENT, None, None))
        self.assertTrue(S.can_go_next(S.HOLD, None, 'too wide'))     # fixed on the stock step
        self.assertFalse(S.can_go_next(S.STOCK, None, 'too wide'))
        self.assertFalse(S.can_go_next(S.STOCK, 'Pick the stock body.', None))
        self.assertTrue(S.can_go_next(S.STOCK, None, None))
        self.assertFalse(S.can_go_next(S.REVIEW, None, None))

    def test_blocked_text(self):
        self.assertEqual(S.blocked_text(None, None), '')
        self.assertIn('too wide', S.blocked_text(None, 'too wide'))


if __name__ == '__main__':
    unittest.main()
