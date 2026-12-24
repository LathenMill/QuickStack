"""Settings > Defaults: what New Job and Orient Part start with."""
import unittest

from qs import defaults as D
from qs import library as L
from qs import orient as om


class Defaults(unittest.TestCase):
    def test_no_settings_gives_built_in(self):
        self.assertEqual(D.get({}), D.BUILT_IN)
        self.assertEqual(D.get(None), D.BUILT_IN)
        self.assertEqual(D.get({'defaults': 'junk'}), D.BUILT_IN)
        self.assertEqual(D.BUILT_IN['op2_wcs'], L.WCS_PALLET)
        self.assertEqual(D.BUILT_IN['op2_offset'], 2)                 # G55
        self.assertEqual(D.BUILT_IN['stock_mode'], om.MODE_REL_BOX)

    def test_saved_choices_read_back(self):
        cfg = {'defaults': {'part_from': 'here', 'newfrom_part_from': 'panel', 'face_is': 'up',
                            'op2_wcs': L.WCS_MODEL_BOTTOM,
                            'op2_offset': 4, 'stock_mode': om.MODE_FIX_CYL, 'generate': 'yes',
                            'milling_buttons': ['QuickStack_SoftJaws']}}
        self.assertEqual(D.get(cfg), cfg['defaults'])

    def test_new_from_job_part_from(self):
        self.assertEqual(D.get({})['newfrom_part_from'], 'file')
        self.assertEqual(D.get({'defaults': {'newfrom_part_from': 'panel'}})['newfrom_part_from'], 'panel')
        # New From Job always copies: "work in it" isn't one of its choices.
        self.assertEqual(D.get({'defaults': {'newfrom_part_from': 'here'}})['newfrom_part_from'], 'file')
        # Separate from New Job's.
        got = D.get({'defaults': {'part_from': 'here', 'newfrom_part_from': 'open'}})
        self.assertEqual((got['part_from'], got['newfrom_part_from']), ('here', 'open'))

    def test_unknown_values_fall_back_one_by_one(self):
        cfg = {'defaults': {'part_from': 'zip', 'face_is': 'up', 'op2_wcs': L.WCS_STOCK_TOP,  # OP 1 only
                            'op2_offset': 1, 'stock_mode': 'sphere'}}                       # G54 is OP 1's
        got = D.get(cfg)
        self.assertEqual(got['face_is'], 'up')
        self.assertEqual(got['part_from'], D.BUILT_IN['part_from'])
        self.assertEqual(got['op2_wcs'], L.WCS_PALLET)
        self.assertEqual(got['op2_offset'], 2)
        self.assertEqual(got['stock_mode'], om.MODE_REL_BOX)

    def test_generate_toolpaths(self):
        # Off unless chosen: generating from QuickStack has crashed Fusion before.
        self.assertEqual(D.BUILT_IN['generate'], D.GEN_NO)
        self.assertFalse(D.generate({}))
        self.assertFalse(D.generate({'prep_generate': True}))         # the old Prep tick box isn't it
        self.assertTrue(D.generate({'defaults': {'generate': 'yes'}}))
        self.assertFalse(D.generate({'defaults': {'generate': 'no'}}))
        self.assertFalse(D.generate({'defaults': {'generate': True}}))   # unknown: built-in
        self.assertEqual([k for k, _ in D.GENERATE_LABELS], list(D.GENERATE))

    def test_milling_buttons(self):
        def got(v):
            return D.get({'defaults': {'milling_buttons': v}})['milling_buttons']
        self.assertEqual(D.get({})['milling_buttons'],
                         ['QuickStack_NewJob', 'QuickStack_Orient', 'QuickStack_AdjustStock'])
        self.assertEqual(got([]), [])                                 # none ticked is a choice
        self.assertEqual(got(['QuickStack_SoftJaws', 'gone', 'QuickStack_NewJob']),
                         ['QuickStack_NewJob', 'QuickStack_SoftJaws'])   # toolbar order
        self.assertEqual(got('junk'), D.MILLING_BUILT_IN)

    def test_orient_start_values(self):
        cfg = {'defaults': {'op2_wcs': L.WCS_MODEL_BOTTOM, 'op2_offset': 5, 'stock_mode': om.MODE_FIX_BOX}}
        # A new job starts from Settings.
        self.assertEqual(D.start_value('op2_wcs', {}, False, cfg), L.WCS_MODEL_BOTTOM)
        self.assertEqual(D.start_value('op2_offset', None, False, cfg), 5)
        self.assertEqual(D.start_value('stock_mode', None, False, cfg), om.MODE_FIX_BOX)
        # A job's own saved choice wins (built job, or a New From Job parent's).
        rec = {'op2_wcs': L.WCS_PALLET, 'op2_offset': 3}
        self.assertEqual(D.start_value('op2_wcs', rec, True, cfg), L.WCS_PALLET)
        self.assertEqual(D.start_value('op2_offset', rec, False, cfg), 3)
        # A job built before these were saved keeps what it was built with, not today's Settings.
        self.assertEqual(D.start_value('op2_wcs', {'machine': 'm'}, True, cfg), L.WCS_PALLET)
        self.assertEqual(D.start_value('op2_offset', {'machine': 'm'}, True, cfg), 2)
        self.assertEqual(D.start_value('stock_mode', None, True, cfg), om.MODE_REL_BOX)



class LaterOpStarts(unittest.TestCase):
    CFG = {'defaults': {'op2_wcs': L.WCS_MODEL_BOTTOM, 'op2_offset': 5}}

    def test_op2_is_start_value(self):
        self.assertEqual(D.op_start(2, 'wcs', {}, False, self.CFG), L.WCS_MODEL_BOTTOM)
        self.assertEqual(D.op_start(2, 'offset', {}, False, self.CFG), 5)

    def test_later_ops_use_their_own_offset_and_the_settings_wcs(self):
        self.assertEqual(D.op_start(3, 'offset', {}, True, self.CFG), 3)          # G56
        self.assertEqual(D.op_start(6, 'offset', {}, False, self.CFG), 6)         # G59
        self.assertEqual(D.op_start(4, 'wcs', {}, True, self.CFG), L.WCS_MODEL_BOTTOM)

    def test_saved_choice_wins(self):
        rec = {'op3_offset': 4, 'op3_wcs': L.WCS_PALLET}
        self.assertEqual(D.op_start(3, 'offset', rec, True, self.CFG), 4)
        self.assertEqual(D.op_start(3, 'wcs', rec, True, self.CFG), L.WCS_PALLET)
        self.assertEqual(D.op_start(3, 'offset', {'op3_offset': 1}, True, self.CFG), 2)   # G54 is OP 1's

if __name__ == '__main__':
    unittest.main()
