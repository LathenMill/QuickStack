"""Machine WCS setting (Part top center / Pallet top center) and finding where a stack sits."""
import json
import os
import tempfile
import unittest
from unittest import mock

from standin import FusionStandIn
from qs import defaults as D
from qs import names as nm
from qs import library as L
from qs.library import Library


class MachineWcs(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), 'lib.json')
        self.lib = Library(self.path)

    def test_default_is_stock_top_center(self):
        m = self.lib.save_machine('HMC')
        self.assertEqual(m['wcs'], {'op1': L.WCS_STOCK_TOP})
        self.assertEqual(L.machine_wcs(m), L.WCS_STOCK_TOP)

    def test_old_machines_read_as_stock_top(self):
        old = {'id': 'mam', 'name': 'MAM', 'plates': [], 'stock': {}, 'fusion_machine': '', 'notes': ''}
        self.assertEqual(L.machine_wcs(old), L.WCS_STOCK_TOP)
        self.assertEqual(L.machine_wcs(None), L.WCS_STOCK_TOP)
        v040 = dict(old, wcs={'op1': 'part', 'op2': 'pallet'})           # saved by 0.40
        self.assertEqual(L.machine_wcs(v040), L.WCS_STOCK_TOP)
        self.assertEqual(L.clean_wcs(v040['wcs']), {'op1': L.WCS_STOCK_TOP})
        self.assertEqual(L.machine_wcs(dict(old, wcs={'op1': 'pallet', 'op2': 'part'})), L.WCS_PALLET)

    def test_op1_choices_and_labels(self):
        self.assertEqual([L.WCS_LABELS[k] for k in L.OP1_WCS],
                         ['Stock Top Center', 'Stock Bottom Center', 'Model Top Center', 'Pallet Top Center'])
        self.assertEqual([L.WCS_LABELS[k] for k in L.OP2_WCS], 
                         ['Pallet Top Center', 'Model Top Center', 'Model Bottom Center'])

    def test_saved_and_reloaded(self):
        self.lib.save_machine('MAM 42V', wcs={'op1': L.WCS_STOCK_BOTTOM})
        self.lib.save()
        again = Library(self.path)
        again.load()
        self.assertEqual(L.machine_wcs(again.machines['mam-42v']), L.WCS_STOCK_BOTTOM)
        with open(self.path) as f:
            self.assertEqual(json.load(f)['machines']['mam-42v']['wcs'], {'op1': 'stock_bottom'})

    def test_unknown_or_op2_only_choice_falls_back(self):
        for bad in ('somewhere', L.WCS_MODEL_BOTTOM):         # Model Bottom Center is OP 2 only
            self.assertEqual(self.lib.save_machine('X' + bad, wcs={'op1': bad})['wcs'],
                             {'op1': L.WCS_STOCK_TOP})

    def test_rename_keeps_wcs(self):
        self.lib.save_machine('MAM', wcs={'op1': L.WCS_PALLET})
        self.assertEqual(self.lib.rename_machine('mam', 'MAM 42V')['wcs'], {'op1': L.WCS_PALLET})


class Op1WcsSetting(unittest.TestCase):
    def test_settings_choice_or_the_machines_own(self):
        m = {'wcs': {'op1': L.WCS_PALLET}}
        self.assertEqual(D.op1_wcs(m, {}), L.WCS_PALLET)                  # nothing set in Settings: as before
        self.assertEqual(D.op1_wcs(None, {}), L.WCS_STOCK_TOP)
        for k in L.OP1_WCS:
            self.assertEqual(D.op1_wcs(m, {'defaults': {'op1_wcs': k}}), k)
        self.assertEqual(D.op1_wcs(m, {'defaults': {'op1_wcs': L.WCS_MODEL_BOTTOM}}), L.WCS_PALLET)   # OP 2 only


class BoxPoint(FusionStandIn):
    """Which box point each choice puts zero on, with no stack (checked in Fusion: OP 2's 'top' is the
    side toward the spindle)."""
    def test_each_choice(self):
        fs = self.load('fusion_setup')
        got = []
        self.put(mock.patch.object(fs, '_origin_box', lambda s, origin, side, notes: got.append((origin, side))))
        for name in ('_wcs', '_remember_pallet'):
            self.put(mock.patch.object(fs, name))
        for flip, choices in ((False, L.OP1_WCS), (True, L.OP2_WCS)):
            for k in choices:
                fs._place_wcs(mock.MagicMock(), k, None, flip, [], None)
        self.assertEqual(got, [('stock', 'top'), ('stock', 'bottom'), ('model', 'top'), ('stock', 'top'),
                               ('model', 'bottom'), ('model', 'top'), ('model', 'bottom')])


class JobOp2Wcs(unittest.TestCase):
    def test_default_is_pallet(self):
        self.assertEqual(L.op2_wcs(None), L.WCS_PALLET)
        self.assertEqual(L.op2_wcs('part'), L.WCS_PALLET)
        self.assertEqual(L.op2_wcs(L.WCS_STOCK_TOP), L.WCS_PALLET)     # OP 1 only

    def test_kept(self):
        self.assertEqual(L.op2_wcs(L.WCS_MODEL_BOTTOM), L.WCS_MODEL_BOTTOM)
        self.assertEqual(L.op2_wcs(L.WCS_PALLET), L.WCS_PALLET)
        self.assertEqual(L.op2_wcs(L.WCS_MODEL_TOP), L.WCS_MODEL_TOP)

    def test_new_from_job_carries_it(self):
        from qs import newfrom as N
        self.assertIn('op2_wcs', N.CARRY)


class WorkOffsets(unittest.TestCase):
    def test_labels(self):
        self.assertEqual([lab for _, lab in L.WORK_OFFSETS], ['G54', 'G55', 'G56', 'G57', 'G58', 'G59'])
        self.assertEqual(L.offset_label(1), 'G54')
        self.assertEqual(L.offset_label(2), 'G55')

    def test_op1_is_g54_and_op2_defaults_to_g55(self):
        self.assertEqual(L.OP1_OFFSET, 1)
        self.assertEqual(L.op2_offset(None), 2)
        self.assertEqual(L.op2_offset(''), 2)

    def test_op2_has_no_g54(self):
        self.assertEqual([lab for _, lab in L.OP2_OFFSETS], ['G55', 'G56', 'G57', 'G58', 'G59'])
        self.assertEqual(L.op2_offset(1), 2)                 # G54 saved by 0.41 dev: G55

    def test_op2_kept_or_cleaned(self):
        self.assertEqual(L.op2_offset('6'), 6)
        self.assertEqual(L.op2_offset(0), 2)
        self.assertEqual(L.op2_offset(7), 2)
        self.assertEqual(L.op2_offset('G55'), 2)

    def test_new_from_job_carries_it(self):
        from qs import newfrom as N
        self.assertIn('op2_offset', N.CARRY)


class SetupNames(unittest.TestCase):
    def test_old_and_new_names_match(self):
        from qs.newfrom import key_for
        for n in ('OP 1', 'Op 1', 'OP1', 'op 1'):
            self.assertEqual(key_for(n), 'op1', n)
        for n in ('OP 2', 'Op 2', 'OP2'):
            self.assertEqual(key_for(n), 'op2', n)
        self.assertEqual(key_for('OP2 Softjaws'), 'softjaw')
        self.assertIsNone(key_for('OP1 Incorrect'))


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

    def test_square_axis(self):
        self.assertEqual(nm.square_axis((1, 0, 0)), (0, 1))
        self.assertEqual(nm.square_axis((-1.0, -0.0, 0.0)), (0, -1))      # OP 2 plate X (turned over)
        self.assertEqual(nm.square_axis((0, 0, -1)), (2, -1))
        self.assertEqual(nm.square_axis((0, 0.9999999, 1e-7)), (1, 1))
        self.assertEqual(nm.square_axis((0.7071, 0.7071, 0)), (None, None))

    def test_nothing_to_sit_on(self):
        self.assertIsNone(nm.stack_base({'holder': ['FM_Center']}))
        self.assertIsNone(nm.stack_base({'plate': ['FM_WCS']}))
        self.assertIsNone(nm.stack_base({}))


if __name__ == '__main__':
    unittest.main()
