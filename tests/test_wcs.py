"""Machine WCS setting (Settings default or its own) and finding where a stack sits."""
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

    def test_the_choices(self):
        every_op = ['Table Top Center', 'Zero Point Top Center', 'Model Top Center', 'Model Bottom Center']
        self.assertEqual([L.WCS_LABELS[k] for k in L.WCS_CHOICES], every_op)
        self.assertEqual([L.WCS_LABELS[k] for k in L.OP1_WCS], every_op + ['Stock Top Center', 'Stock Bottom Center'])

    def test_new_machine_has_none_of_its_own(self):
        self.assertEqual(self.lib.save_machine('HMC')['wcs'], {'op1': None, 'op2': None})

    def test_older_machines(self):
        old = {'id': 'mam', 'name': 'MAM', 'plates': [], 'stock': {}, 'fusion_machine': '', 'notes': ''}
        self.assertIsNone(L.machine_wcs(old))
        self.assertIsNone(L.machine_wcs(dict(old, wcs={'op1': 'part', 'op2': 'pallet'})))    # saved by 0.40
        self.assertEqual(L.machine_wcs(dict(old, wcs={'op1': 'pallet', 'op2': 'part'})), L.WCS_PALLET)

    def test_low_seat_range_and_shifted_grip(self):
        jaw = {'urn': 'j', 'kind': nm.HARD_JAW, 'low_inset_cm': 0.3, 'name': 'Serrated', 'reach_cm':
               {'grips': {'FM_Grip': 2.0}, 'front': 2.3, 'back': 2.0, 'heights': {'FM_Grip': 0.3}}}
        for ref in (None, 'j'):                          # entered as is, or for this very jaw
            self.lib.workholding = {'v': {'urn': 'v', 'kind': nm.VISE, 'name': 'V', 'ranges_cm': {'A': [0.8, 7.8]},
                                          'range_jaw': ref}, 'j': jaw}
            st = {'fixture': 'v', 'jaws': {'urn': 'j', 'position': 'A', 'seat': 'step'}}
            self.assertEqual(self.lib.clamp_range(st), (0.8, 7.8))
            st['jaws']['seat'] = 'base_top'
            lo, hi = self.lib.clamp_range(st)
            self.assertAlmostEqual(lo, 0.2)
            self.assertAlmostEqual(hi, 7.2)
        st['jaws']['seat'] = 'step'
        self.assertAlmostEqual(self.lib.clamp_stock(L.with_shift(st, (0, 0, 0.1)))[0], 0.2)     # held 1 mm up
        self.assertEqual(self.lib.clamp_stock(st)[0], 0.3)

    def test_program_comment_leaves_the_job_ending_out(self):
        self.assertEqual(nm.without_ending('Bracket Machining', 'Machining'), 'Bracket')
        self.assertEqual(nm.without_ending('Machining', 'Machining'), 'Machining')
        self.assertEqual(nm.without_ending('Bracket', ''), 'Bracket')

    def test_plate_zero_offset_and_soft_jaws_stay_on_the_machine(self):
        own = {'op1': 'plate_top', 'op2': 'plate_top', 'op1_offset': 4, 'softjaw': 'op1'}
        self.assertEqual(L.clean_wcs(own), own)
        self.assertEqual(L.op2_wcs('plate_top'), 'plate_top')              # a job's own choice
        # Machines from before 0.49 had no OP 2 choice: what Settings had then still counts.
        cfg = {'defaults': {'op1_wcs': 'plate_top', 'op2_wcs': 'plate_top'}}
        self.assertEqual((D.op1_wcs({'wcs': {'op1': None, 'op1_offset': 2}}, cfg), D.later_wcs({}, cfg)),
                         ('plate_top', 'plate_top'))

    def test_saved_and_reloaded(self):
        for op1 in L.OP1_WCS:
            self.lib.save_machine('MAM 42V', machine_id='mam-42v', wcs={'op1': op1})
            self.lib.save()
            again = Library(self.path)
            again.load()
            self.assertEqual(L.machine_wcs(again.machines['mam-42v']), op1)
            with open(self.path) as f:
                self.assertEqual(json.load(f)['machines']['mam-42v']['wcs'], {'op1': op1, 'op2': None})

    def test_unknown_or_op1_only_choice_falls_back(self):
        self.assertEqual(self.lib.save_machine('X', wcs={'op1': 'somewhere', 'op2': L.WCS_STOCK_TOP})['wcs'],
                         {'op1': None, 'op2': None})

    def test_rename_keeps_wcs(self):
        self.lib.save_machine('MAM', wcs={'op1': L.WCS_PALLET})
        self.assertEqual(self.lib.rename_machine('mam', 'MAM 42V')['wcs'], {'op1': L.WCS_PALLET, 'op2': None})


class MachineDecides(unittest.TestCase):
    def test_the_machine_wins(self):
        for k in L.WCS_CHOICES:
            for old in L.WCS_CHOICES:
                m, cfg = {'wcs': {'op1': k, 'op2': k}}, {'defaults': {'op1_wcs': old, 'op2_wcs': old}}
                self.assertEqual((D.op1_wcs(m, cfg), D.later_wcs(m, cfg)), (k, k))
        for k in L.OP1_WCS:
            self.assertEqual(D.op1_wcs({'wcs': {'op1': k}}, {'defaults': {'op1_wcs': L.WCS_PALLET}}), k)

    def test_machine_without_one(self):
        self.assertEqual((D.op1_wcs(None, {}), D.later_wcs(None, {})), (L.WCS_MODEL_TOP, L.WCS_PALLET))
        cfg = {'defaults': {'op1_wcs': L.WCS_PALLET, 'op2_wcs': L.WCS_MODEL_BOTTOM}}           # Settings before 0.45
        self.assertEqual((D.op1_wcs({}, cfg), D.later_wcs({}, cfg)), (L.WCS_PALLET, L.WCS_MODEL_BOTTOM))
        for bad in ('junk', {'defaults': 'junk'}, {'defaults': {'op1_wcs': ''}}, {'defaults': {'op1_wcs': 'x'}}):
            self.assertEqual(D.op1_wcs({}, bad if isinstance(bad, dict) else None), L.WCS_MODEL_TOP)


class BoxPoint(FusionStandIn):
    """Which box point each choice puts zero on, with no stack (checked in Fusion: OP 2's 'top' is the
    side toward the spindle)."""
    def test_each_choice(self):
        fs = self.load('fusion_setup')
        got = []
        self.put(mock.patch.object(fs, '_origin_box', lambda s, origin, side, notes: got.append((origin, side))))
        for name in ('_wcs', '_remember_pallet'):
            self.put(mock.patch.object(fs, name))
        for flip, choices in ((False, L.OP1_WCS), (True, L.WCS_CHOICES)):
            for k in choices:
                fs._place_wcs(mock.MagicMock(), k, None, flip, [], None)
        self.assertEqual(got, [('model', 'top')] * 3 + [('model', 'bottom'), ('stock', 'top'), ('stock', 'bottom')] +
                         [('model', 'top')] * 3 + [('model', 'bottom')])


class Op1OffsetAndSoftjawZero(unittest.TestCase):
    """VF-2SS: G55 fixed on top of the plate for OP 1 and cutting the soft jaws, OP 2 on G56."""
    VF2 = {'id': 'vf2', 'wcs': {'op1': 'plate_top', 'op1_offset': 2, 'softjaw': 'op1'}}

    def test_machines_without_them_are_as_before(self):
        for m in (None, {}, {'id': 'x', 'wcs': {'op1': 'pallet'}}):
            self.assertEqual(L.machine_op1_offset(m), 1)
        for softjaw in ('jaws', 'op2'):                               # 'jaws': their top center, before 0.59.3
            self.assertEqual(L.clean_wcs({'op1': 'pallet', 'op1_offset': 1, 'softjaw': softjaw}),
                             {'op1': 'pallet', 'op2': None})

    def test_softjaw_uses_op2s_zero(self):
        for m in (None, {}, {'id': 'x', 'wcs': {'op1': 'pallet', 'softjaw': 'jaws'}}):
            self.assertEqual(L.softjaw_zero({'op2_wcs': 'pallet', 'op2_offset': 2}, m, 1), (L.WCS_PALLET, 2))
            self.assertEqual(L.softjaw_zero({'op2_wcs': 'plate_top', 'op2_offset': 3}, m, 1), (L.WCS_PLATE_TOP, 3))
            self.assertEqual(L.softjaw_zero({'op2_wcs': 'pallet', 'op2_offset': 2}, m, 1, None, 4),
                             (L.WCS_PALLET, 4))                       # set by hand in OP 2's setup
            self.assertEqual(L.softjaw_zero({'op2_wcs': 'pallet', 'op2_offset': 3}, m, 1, None, 0), (L.WCS_PALLET, 3))
            for on_part in (L.WCS_MODEL_TOP, L.WCS_MODEL_BOTTOM):     # the same point, over or in the jaws
                self.assertEqual(L.softjaw_zero({'op2_wcs': on_part, 'op2_offset': 3}, m), (L.WCS_OP2_POINT, 3))

    def test_softjaw_goes_by_where_op2s_zero_really_is(self):
        job = {'op2_wcs': 'pallet', 'op2_offset': 2}
        self.assertEqual(L.softjaw_zero(job, None, op2_at=L.WCS_PLATE_TOP), (L.WCS_PLATE_TOP, 2))
        point = (L.WCS_OP2_POINT, 2)
        self.assertEqual(L.softjaw_zero(job, None, op2_at=L.WCS_OP2_POINT), point)       # moved by hand onto the part
        self.assertEqual(L.softjaw_zero({}, None, op2_at=L.WCS_OP2_POINT), point)        # older job: no choice saved
        self.assertEqual(L.softjaw_zero({'op2_wcs': 'model_top'}, None, op2_at=L.WCS_PALLET), (L.WCS_PALLET, 2))
        self.assertEqual(L.softjaw_zero({'machine': 'vf2'}, self.VF2, op2_at=L.WCS_OP2_POINT), (L.WCS_PLATE_TOP, 2))

    def test_when_the_jaws_use_op1s_zero(self):
        m = lambda op1, softjaw='op1': {'id': 'm', 'wcs': {'op1': op1, 'softjaw': softjaw}}
        self.assertTrue(L.softjaw_on_op1(self.VF2))
        self.assertTrue(L.softjaw_on_op1(m(None), L.WCS_PALLET))      # OP 1 WCS from Settings
        self.assertFalse(L.softjaw_on_op1(m(None)))
        self.assertFalse(L.softjaw_on_op1(m('model_top'), L.WCS_PALLET))
        self.assertFalse(L.softjaw_on_op1(m('pallet', 'op2')))
        self.assertFalse(L.softjaw_on_op1(None))

    def test_bad_values_fall_back(self):
        for bad in (0, 7, 'G55', None):
            self.assertEqual(L.op1_offset(bad), 1)

    def test_saved_reloaded_and_renamed(self):
        path = os.path.join(tempfile.mkdtemp(), 'lib.json')
        lib = Library(path)
        lib.save_machine('VF2', wcs=self.VF2['wcs'])
        lib.save()
        again = Library(path)
        again.load()
        again.rename_machine('vf2', 'VF2SS')
        self.assertEqual(again.machines['vf2']['wcs'], dict(self.VF2['wcs'], op2=None))

    def test_softjaw_uses_op1s_plate_zero(self):
        self.assertEqual(L.softjaw_zero({'machine': 'vf2'}, self.VF2), (L.WCS_PLATE_TOP, 2))
        # The job's own OP 1 offset, and one set by hand in the setup, win on the same machine.
        self.assertEqual(L.softjaw_zero({'machine': 'vf2', 'op1_offset': 3}, self.VF2), (L.WCS_PLATE_TOP, 3))
        self.assertEqual(L.softjaw_zero({'machine': 'vf2', 'op1_offset': 3}, self.VF2, 1), (L.WCS_PLATE_TOP, 1))
        # OP 1 on another machine: this machine's offset.
        self.assertEqual(L.softjaw_zero({'machine': 'other', 'op1_offset': 3}, self.VF2, 4), (L.WCS_PLATE_TOP, 2))

    def test_softjaw_cant_share_a_zero_on_the_part_or_stock(self):
        for op1 in set(L.OP1_WCS) - set(L.PLATE_WCS_CHOICES):
            m = {'id': 'vf2', 'wcs': {'op1': op1, 'op1_offset': 2, 'softjaw': 'op1'}}
            self.assertEqual(L.softjaw_zero({'machine': 'vf2', 'op2_offset': 3}, m), (L.WCS_PALLET, 3))      # OP 2's
        self.assertNotIn(L.WCS_OP2_POINT, L.OP1_WCS + L.WCS_CHOICES)                  # never offered in a dialog

    def test_softjaw_follows_op1s_zero_from_settings(self):
        m = {'id': 'vf2', 'wcs': {'op1': None, 'op1_offset': 2, 'softjaw': 'op1'}}
        self.assertEqual(L.softjaw_zero({}, m, None, L.WCS_PLATE_TOP), (L.WCS_PLATE_TOP, 2))
        self.assertEqual(L.softjaw_zero({}, m), (L.WCS_PALLET, 2))    # Settings starts on Model Top Center: OP 2's

    def test_orient_starts_op1_on_the_machines(self):
        self.assertEqual(D.op1_offset_start({}, False, self.VF2), 2)
        self.assertEqual(D.op1_offset_start({}, False, None), 1)
        self.assertEqual(D.op1_offset_start({'machine': 'vf2'}, True, self.VF2), 1)     # older job: was G54
        self.assertEqual(D.op1_offset_start({'op1_offset': 4}, True, self.VF2), 4)

    def test_later_ops_start_above_op1(self):
        start = lambda op1, rec={}, built=False, cfg={}: [
            D.later_offset_start(n, rec, built, cfg, op1) for n in range(2, 7)]
        self.assertEqual(start(1), [2, 3, 4, 5, 6])                   # as before
        self.assertEqual(start(2), [3, 4, 5, 6, 6])                   # OP 1 G55: OP 2 G56 ...
        self.assertEqual(start(2, cfg={'defaults': {'op2_offset': 5}})[0], 5)
        self.assertEqual(start(2, rec={'op2_offset': 2})[0], 2)       # the job's own choice stays
        self.assertEqual(start(2, built=True), [2, 3, 4, 5, 6])

    def test_op2_on_another_machine_uses_that_machines_offset(self):
        trt = {'id': 'trt', 'wcs': {'op1_offset': 2}}
        table = {'id': 'table', 'wcs': {'op1': 'plate_top', 'op1_offset': 4, 'softjaw': 'op1'}}
        op2 = lambda m: D.later_offset_start(2, {}, False, {}, D.later_base(2, trt, m))
        self.assertEqual(op2(table), 5)                               # G58
        self.assertEqual(op2(trt), 3)                                 # G56
        self.assertEqual(op2(None), 3)                                # no stack yet: counts from OP 1
        # Its soft jaws are cut on the table too: the table's OP 1 zero, not the rotary's.
        self.assertEqual(L.softjaw_zero({'machine': 'trt', 'op1_offset': 2}, table, 2), (L.WCS_PLATE_TOP, 4))

    def test_op_not_built_yet(self):
        self.assertTrue(D.op_not_built(2, {'op1_offset': 2, 'op_count': 1}))
        self.assertFalse(D.op_not_built(2, {'op1_offset': 2, 'op_count': 2}))
        for old in ({'op_count': 1}, {'op1_offset': 2}, {}, None):
            self.assertFalse(D.op_not_built(2, old))

    def test_new_from_job_carries_it(self):
        from qs import newfrom as N
        self.assertIn('op1_offset', N.CARRY)


class PlateTop(unittest.TestCase):
    ADAPTER, PLATE = ['FM_PlateMount', 'FM_WCS', 'FM_AP_Center'], ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96']

    def test_zero_point_plate_wins(self):
        self.assertEqual(nm.plate_top({'adapter': self.ADAPTER, 'plate': self.PLATE}), ('plate', 'FM_WCS'))
        self.assertEqual(nm.plate_top({'adapter': self.ADAPTER, 'holder': ['FM_ZP_96']}), ('adapter', 'FM_WCS'))

    def test_none_without_a_plate(self):
        self.assertIsNone(nm.plate_top({'holder': ['FM_Bottom', 'FM_WCS']}))
        self.assertIsNone(nm.plate_top({'plate': ['FM_PlateMount']}))

    def test_is_plate_top(self):
        for n in ('FM_WCS', 'fm_wcs', 'Plate:FM_WCS'):
            self.assertTrue(nm.is_plate_top(n), n)
        for n in ('FM_PlateMount', 'FM_ZP_96', 'Joint Origin1'):
            self.assertFalse(nm.is_plate_top(n), n)


class JobOp2Wcs(unittest.TestCase):
    def test_default_is_pallet(self):
        self.assertEqual(L.op2_wcs(None), L.WCS_PALLET)
        self.assertEqual(L.op2_wcs('part'), L.WCS_PALLET)
        self.assertEqual(L.op2_wcs(L.WCS_STOCK_TOP), L.WCS_PALLET)     # OP 1 only

    def test_kept(self):
        self.assertEqual(L.op2_wcs(L.WCS_MODEL_BOTTOM), L.WCS_MODEL_BOTTOM)
        self.assertEqual(L.op2_wcs(L.WCS_MODEL_TOP), L.WCS_MODEL_TOP)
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
