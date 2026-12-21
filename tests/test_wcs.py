"""Machine WCS setting (Part top center / Pallet top center) and finding where a stack sits."""
import json
import os
import tempfile
import unittest

from qs import names as nm
from qs import library as L
from qs.library import Library


class MachineWcs(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), 'lib.json')
        self.lib = Library(self.path)

    def test_default_is_part_top_center(self):
        m = self.lib.save_machine('HMC')
        self.assertEqual(m['wcs'], {'op1': L.WCS_PART, 'op2': L.WCS_PART})
        self.assertEqual(L.machine_wcs(m, 'op1'), L.WCS_PART)

    def test_old_machine_without_wcs_reads_as_part(self):
        old = {'id': 'mam', 'name': 'MAM', 'plates': [], 'stock': {}, 'fusion_machine': '', 'notes': ''}
        self.assertEqual(L.machine_wcs(old, 'op1'), L.WCS_PART)
        self.assertEqual(L.machine_wcs(old, 'op2'), L.WCS_PART)
        self.assertEqual(L.machine_wcs(None, 'op1'), L.WCS_PART)

    def test_saved_and_reloaded(self):
        self.lib.save_machine('MAM 42V', wcs={'op1': L.WCS_PALLET, 'op2': L.WCS_PART})
        self.lib.save()
        again = Library(self.path)
        again.load()
        m = again.machines['mam-42v']
        self.assertEqual(L.machine_wcs(m, 'op1'), L.WCS_PALLET)
        self.assertEqual(L.machine_wcs(m, 'op2'), L.WCS_PART)
        with open(self.path) as f:
            self.assertEqual(json.load(f)['machines']['mam-42v']['wcs']['op1'], 'pallet')

    def test_unknown_choice_falls_back(self):
        m = self.lib.save_machine('X', wcs={'op1': 'somewhere', 'prep': L.WCS_PALLET})
        self.assertEqual(m['wcs'], {'op1': L.WCS_PART, 'op2': L.WCS_PART})
        self.assertEqual(L.machine_wcs(m, 'prep'), L.WCS_PART)

    def test_rename_keeps_wcs(self):
        self.lib.save_machine('MAM', wcs={'op1': L.WCS_PALLET, 'op2': L.WCS_PALLET})
        m = self.lib.rename_machine('mam', 'MAM 42V')
        self.assertEqual(m['wcs'], {'op1': L.WCS_PALLET, 'op2': L.WCS_PALLET})


class StackBase(unittest.TestCase):
    ADAPTER = ['FM_PlateMount', 'FM_WCS', 'FM_AP_Center']
    PLATE = ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96']
    KSC3 = ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_ZP_96']

    def test_adapter_is_the_bottom(self):
        # MAM: adapter plate on the pallet, KSC3 on it (the user's FM_PlateMount)
        got = nm.stack_base({'adapter': self.ADAPTER, 'holder': self.KSC3, 'jaw1': ['FM_Bolt']})
        self.assertEqual(got, ('adapter', 'FM_PlateMount'))

    def test_adapter_under_a_zero_point_plate(self):
        got = nm.stack_base({'adapter': self.ADAPTER, 'plate': self.PLATE, 'holder': self.KSC3})
        self.assertEqual(got, ('adapter', 'FM_PlateMount'))

    def test_zero_point_plate(self):
        self.assertEqual(nm.stack_base({'plate': self.PLATE, 'riser': ['FM_PlateMount'], 'holder': self.KSC3}),
                         ('plate', 'FM_PlateMount'))

    def test_any_capitalisation(self):
        self.assertEqual(nm.stack_base({'plate': ['fm_platemount']}), ('plate', 'fm_platemount'))

    def test_vise_bolted_to_the_table(self):
        self.assertEqual(nm.stack_base({'holder': ['FM_Center', 'FM_Bottom', 'FM_ZP_96']}),
                         ('holder', 'FM_Bottom'))
        self.assertEqual(nm.stack_base({'holder': self.KSC3}), ('holder', 'FM_ZP_96'))

    def test_is_base_point(self):
        for n in ('FM_PlateMount', 'fm_platemount', 'FM_Bottom', 'FM_ZP_96', 'Plate:FM_PlateMount'):
            self.assertTrue(nm.is_base_point(n), n)
        for n in ('FM_WCS', 'FM_ZP_Center_96', 'FM_Center', 'FM_AP_Center', 'Joint Origin1'):
            self.assertFalse(nm.is_base_point(n), n)

    def test_nothing_to_sit_on(self):
        self.assertIsNone(nm.stack_base({'holder': ['FM_Center']}))
        self.assertIsNone(nm.stack_base({'plate': ['FM_WCS']}))
        self.assertIsNone(nm.stack_base({}))


if __name__ == '__main__':
    unittest.main()
