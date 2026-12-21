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
                            'op2_offset': 4, 'stock_mode': om.MODE_FIX_CYL}}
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


if __name__ == '__main__':
    unittest.main()
