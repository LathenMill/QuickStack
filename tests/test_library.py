import os
import tempfile
import unittest

from qs import names as nm
from qs import plan
from qs.library import Library, LibraryError
from qs import library as L
from qs.orient import StockRule

PLATE = ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96', 'FM_ZP_A_52', 'FM_ZP_B_52']
VISE = ['FM_Center', 'FM_BaseTop', 'FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_ZP_96', 'FM_ZP_52']
JAW = ['FM_Bolt', 'FM_Grip', 'FM_GripRev', 'FM_Grip2']
CHUCK = ['FM_Center', 'FM_JawSeat_A1', 'FM_ZP_96']


def build(path):
    lib = Library(path)
    lib.register('urn:plate', 'Lang 96 plate', nm.PLATE, PLATE)
    lib.register('urn:vise', '125 vise', nm.VISE, VISE, jaw_interface='125 Lang')
    lib.register('urn:jaw', '125 serrated', nm.HARD_JAW, JAW, jaw_interface='125 lang')
    lib.register('urn:soft', '125 soft', nm.SOFT_JAW, ['FM_Bolt', 'FM_Grip'],
                 jaw_interface='125 Lang', cut_opening_cm=2.54)
    lib.register('urn:chuck', '3-jaw', nm.CHUCK, CHUCK, jaw_interface='Chuck 160', jaw_counts=[3, 6])
    lib.register('urn:cjaw', 'Chuck jaw', nm.HARD_JAW, ['FM_Bolt', 'FM_Grip'], jaw_interface='Chuck 160')
    lib.register('urn:fix', 'Pin fixture', nm.FIXTURE, ['FM_Mount', 'FM_ZP_52'])
    lib.save_machine('DVF 5000 #1', plates=['urn:plate'],
                     stock=StockRule(xy=0.1, top=0.1, bottom=0.6, round_to=0.3175))
    lib.save_machine('HMC')
    return lib


def vise_stack(**kw):
    s = {'name': '125 vise center', 'machine': 'dvf-5000-1',
         'plate': {'urn': 'urn:plate', 'position': 'Center', 'pattern': '96', 'rotation': 0},
         'fixture': 'urn:vise',
         'jaws': {'urn': 'urn:jaw', 'position': 'A', 'reversed': False, 'seat': nm.SEAT_STEP}}
    s.update(kw)
    return s


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'lib.json')
        self.lib = build(self.path)

    def test_register_rejects_bad_files(self):
        with self.assertRaises(LibraryError):
            self.lib.register('', 'x', nm.FIXTURE, ['FM_Mount'])
        with self.assertRaises(LibraryError):
            self.lib.register('urn:x', 'x', nm.VISE, VISE)  # no jaw interface
        with self.assertRaises(LibraryError):
            self.lib.register('urn:x', 'x', nm.HARD_JAW, ['FM_Bolt'], jaw_interface='a')

    def test_jaws_match_interface_case_insensitively(self):
        names = [j['name'] for j in self.lib.jaws_for('urn:vise')]
        self.assertEqual(names, ['125 serrated', '125 soft'])
        self.assertEqual(self.lib.jaws_for('urn:fix'), [])

    def test_machine_ids_and_stock(self):
        self.assertEqual([m['id'] for m in self.lib.machine_list()], ['dvf-5000-1', 'hmc'])
        self.assertAlmostEqual(self.lib.stock_rule('dvf-5000-1').bottom, 0.6)
        with self.assertRaises(LibraryError):
            self.lib.save_machine('Bad', plates=['urn:vise'])

    def test_good_stack_round_trips(self):
        s = self.lib.save_stack(vise_stack())
        self.lib.save()
        again = Library(self.path)
        self.assertEqual(again.stacks[s['id']]['fixture'], 'urn:vise')
        self.assertEqual([x['name'] for x in again.stacks_for('dvf-5000-1')], ['125 vise center'])
        self.assertEqual(again.stacks_for('hmc'), [])

    def test_stack_errors(self):
        cases = [
            dict(machine='nope'),
            dict(plate={'urn': 'urn:plate', 'position': 'Z', 'pattern': '96', 'rotation': 0}),
            dict(plate={'urn': 'urn:plate', 'position': 'A', 'pattern': '96', 'rotation': 0}),
            dict(plate={'urn': 'urn:plate', 'position': 'Center', 'pattern': '96', 'rotation': 45}),
            dict(jaws={'urn': 'urn:cjaw', 'position': 'A', 'seat': nm.SEAT_STEP}),
            dict(jaws={'urn': 'urn:jaw', 'position': 'B', 'seat': nm.SEAT_STEP}),
            dict(jaws={'urn': 'urn:jaw', 'position': 'A', 'seat': nm.SEAT_STEP3}),
            dict(jaws={'urn': 'urn:soft', 'position': 'A', 'reversed': True, 'seat': nm.SEAT_STEP}),
            dict(jaws=None),
            dict(fixture='urn:jaw'),
        ]
        for kw in cases:
            with self.subTest(kw=kw):
                self.assertTrue(self.lib.check_stack(vise_stack(**kw)))

    def test_plate_must_be_on_machine(self):
        # A machine with no plates listed accepts no-plate stacks; a listed plate is enforced.
        self.lib.register('urn:plate2', 'Other plate', nm.PLATE, PLATE)
        errs = self.lib.check_stack(vise_stack(
            plate={'urn': 'urn:plate2', 'position': 'Center', 'pattern': '96', 'rotation': 0}))
        self.assertIn('Other plate is not on DVF 5000 #1.', errs)
        self.assertEqual(self.lib.check_stack(vise_stack(machine='hmc', plate=None)), [])

    def test_base_top_seat_and_steps(self):
        self.assertEqual(self.lib.check_stack(vise_stack(
            jaws={'urn': 'urn:jaw', 'position': 'A', 'seat': nm.SEAT_BASE_TOP})), [])
        self.assertEqual(self.lib.check_stack(vise_stack(
            jaws={'urn': 'urn:jaw', 'position': 'A', 'reversed': True, 'seat': nm.SEAT_STEP2})), [])

    def test_chuck_counts(self):
        s = vise_stack(fixture='urn:chuck',
                       jaws={'urn': 'urn:cjaw', 'position': 'A', 'seat': nm.SEAT_STEP, 'count': 4})
        self.assertIn('3-jaw runs 3 or 6 jaws, not 4.', self.lib.check_stack(s))
        s['jaws']['count'] = 6
        errs = self.lib.check_stack(s)                  # valid, but chucks can't be built yet
        self.assertEqual(len(errs), 1)
        self.assertIn('Chuck stacks can', errs[0])
        self.assertEqual(plan.jaw_count(s, self.lib), 6)

    def test_fixture_stack(self):
        s = vise_stack(fixture='urn:fix', jaws=None,
                       plate={'urn': 'urn:plate', 'position': 'A', 'pattern': '52', 'rotation': 90})
        self.assertEqual(self.lib.check_stack(s), [])
        s['mount'] = 'FM_Other'
        self.assertTrue(self.lib.check_stack(s))

    def test_remove_guards(self):
        self.lib.save_stack(vise_stack())
        with self.assertRaises(LibraryError):
            self.lib.remove_item('urn:jaw')
        with self.assertRaises(LibraryError):
            self.lib.remove_item('urn:plate')
        with self.assertRaises(LibraryError):
            self.lib.remove_machine('dvf-5000-1')
        self.assertTrue(self.lib.remove_item('urn:cjaw'))

    def test_broken_stacks_after_reregister(self):
        self.lib.save_stack(vise_stack())
        self.lib.register('urn:jaw', '125 serrated', nm.HARD_JAW, ['FM_Bolt', 'FM_Grip'],
                          jaw_interface='125 Lang')
        self.assertEqual(self.lib.broken_stacks(), {})
        self.lib.register('urn:vise', '125 vise', nm.VISE, VISE, jaw_interface='6in Kurt')
        self.assertIn('125 vise center', self.lib.broken_stacks())

    def test_duplicate_names_get_unique_ids(self):
        a = self.lib.save_stack(vise_stack())
        b = self.lib.save_stack(vise_stack(name='125 vise: center'))   # different name, same slug
        self.assertNotEqual(a['id'], b['id'])

    def test_newer_schema_refused(self):
        import json
        with open(self.path, 'w') as f:
            json.dump({'schema': 99}, f)
        with self.assertRaises(LibraryError):
            Library(self.path)


class PlanTests(unittest.TestCase):
    def test_fresh_apply(self):
        p = plan.diff({}, vise_stack())
        self.assertEqual((p.plate, p.fixture, p.jaws), (plan.INSERT, plan.INSERT, plan.INSERT))

    def test_same_stack_only_rebuilds_joints(self):
        s = vise_stack()
        p = plan.diff(plan.state_for(s), s)
        self.assertEqual((p.plate, p.fixture, p.jaws), (plan.KEEP,) * 3)
        self.assertFalse(p.changes_files)

    def test_new_vise_forces_new_jaws(self):
        old = plan.state_for(vise_stack(fixture='urn:other'))
        p = plan.diff(old, vise_stack())
        self.assertEqual((p.fixture, p.jaws), (plan.REPLACE, plan.REPLACE))

    def test_fresh_blanks(self):
        s = vise_stack()
        self.assertEqual(plan.diff(plan.state_for(s), s, new_soft_jaw_blanks=True).jaws, plan.REPLACE)

    def test_drop_plate(self):
        p = plan.diff(plan.state_for(vise_stack()), vise_stack(plate=None))
        self.assertEqual(p.plate, plan.REMOVE)

    def test_chuck_count_change(self):
        a = vise_stack(fixture='urn:chuck', jaws={'urn': 'urn:cjaw', 'position': 'A', 'count': 3})
        b = vise_stack(fixture='urn:chuck', jaws={'urn': 'urn:cjaw', 'position': 'A', 'count': 6})
        p = plan.diff(plan.state_for(a), b)
        self.assertTrue(p.rebuild_jaws_for_count)


class SharedSafety(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.path = os.path.join(tempfile.mkdtemp(), 'library.json')

    def test_save_refuses_when_the_file_cant_be_read(self):
        from unittest import mock
        a = L.Library(self.path)
        a.workholding['x'] = {'n': 1}
        a.save()
        b = L.Library(self.path)
        a.workholding['theirs'] = {'n': 2}
        a.save()
        b.workholding['mine'] = {'n': 3}
        with mock.patch.object(L, 'READ_WAIT', 0), mock.patch('builtins.open', side_effect=PermissionError):
            self.assertRaises(L.LibraryError, b.save)
        self.assertEqual(sorted(L.Library(self.path).workholding), ['theirs', 'x'])
        b.save()                                                    # readable again: both are kept
        self.assertEqual(sorted(L.Library(self.path).workholding), ['mine', 'theirs', 'x'])

    def test_first_join_keeps_the_shared_version(self):
        ours = {'workholding': {'v': 'old', 'same': 1, 'only here': 1}}
        theirs = {'workholding': {'v': 'new', 'same': 1, 'only there': 1}}
        base, differ = L.first_join_base(ours, theirs)
        merged, clashes = L.merge_tables(base, ours, theirs)
        self.assertEqual(merged['workholding'], {'v': 'new', 'same': 1, 'only here': 1, 'only there': 1})
        self.assertEqual((differ, clashes), (['workholding/v'], []))


class StackSignature(unittest.TestCase):
    ST = {'id': 's', 'name': 'A', 'machine': 'm', 'notes': '', 'fixture': 'v', 'mount': '',
          'plate': {'urn': 'p', 'position': 'Left', 'pattern': '96', 'rotation': 0},
          'jaws': {'urn': 'j', 'position': 'A', 'reversed': False}, 'offsets': {'x_cm': 0.0}}

    def test_name_and_empty_values_dont_count(self):
        same = dict(self.ST, name='B', notes='n', adapter=None, riser=None, offsets={'x_cm': 0, 'y_cm': 0.0})
        self.assertEqual(L.stack_signature(self.ST), L.stack_signature(same))

    def test_layout_edits_count(self):
        one = L.stack_signature(self.ST)
        for edit in ({'plate': dict(self.ST['plate'], rotation=90)}, {'plate': dict(self.ST['plate'], position='Right')},
                     {'jaws': dict(self.ST['jaws'], reversed=True)}, {'offsets': {'x_cm': 0.1}}, {'riser': {'urn': 'r'}}):
            self.assertNotEqual(one, L.stack_signature(dict(self.ST, **edit)), edit)
        self.assertNotEqual(one, L.stack_signature(self.ST, {'centering': False}))


if __name__ == '__main__':
    unittest.main()


class InterfaceMatchTests(unittest.TestCase):
    def test_spaces_and_case_ignored(self):
        d = tempfile.mkdtemp()
        lib = Library(os.path.join(d, 'l.json'))
        lib.register('urn:v', 'V562X', nm.VISE, VISE, jaw_interface='5th Axis V5')
        lib.entry = lib.register('urn:j', 'V5 jaw', nm.HARD_JAW, JAW, jaw_interface='5th axis  v5')
        lib.workholding['urn:j']['jaw_interface'] = ' 5TH AXIS V5 '   # as if hand-edited
        self.assertEqual([j['name'] for j in lib.jaws_for('urn:v')], ['V5 jaw'])


class DualStackTests(unittest.TestCase):
    def setUp(self):
        self.lib = build(os.path.join(tempfile.mkdtemp(), 'l.json'))

    def test_valid_dual(self):
        s = vise_stack(plate={'urn': 'urn:plate', 'position': 'A', 'pattern': '52', 'rotation': 90})
        s['plate2'] = {'position': 'B', 'rotation': 90}
        self.assertEqual(self.lib.check_stack(s), [])

    def test_dual_errors(self):
        base = dict(plate={'urn': 'urn:plate', 'position': 'A', 'pattern': '52', 'rotation': 90})
        for p2 in ({'position': 'A', 'rotation': 90}, {'position': 'Center', 'rotation': 90},
                   {'position': 'B', 'rotation': 45}):
            s = vise_stack(**base)
            s['plate2'] = p2
            with self.subTest(p2=p2):
                self.assertTrue(self.lib.check_stack(s))
        s = vise_stack(fixture='urn:fix', jaws=None, **base)
        s['plate2'] = {'position': 'B', 'rotation': 90}
        self.assertIn('A second vise needs a vise as the workholding.', self.lib.check_stack(s))


class ManageTests(unittest.TestCase):
    def setUp(self):
        self.lib = build(os.path.join(tempfile.mkdtemp(), 'l.json'))
        self.st = self.lib.save_stack(vise_stack())

    def test_unique_stack_names_per_machine(self):
        with self.assertRaises(LibraryError):
            self.lib.save_stack(vise_stack(name=' 125 VISE center '))
        self.lib.save_stack(vise_stack(machine='hmc', plate=None))   # same name, other machine: fine

    def test_rename_and_duplicate(self):
        self.lib.rename_stack(self.st['id'], 'Center MG')
        self.assertEqual(self.lib.stacks[self.st['id']]['name'], 'Center MG')
        dup = self.lib.duplicate_stack(self.st['id'], 'Center MG copy')
        self.assertNotEqual(dup['id'], self.st['id'])
        self.assertEqual(dup['fixture'], 'urn:vise')
        with self.assertRaises(LibraryError):
            self.lib.duplicate_stack(self.st['id'], 'center mg')

    def test_machines(self):
        with self.assertRaises(LibraryError):
            self.lib.save_machine('dvf 5000 #1')
        self.lib.rename_machine('dvf-5000-1', 'DVF1')
        self.assertEqual(self.lib.machines['dvf-5000-1']['name'], 'DVF1')
        self.assertEqual(self.lib.machines['dvf-5000-1']['plates'], ['urn:plate'])
        self.assertTrue(self.lib.remove_machine_and_stacks('dvf-5000-1'))
        self.assertEqual(self.lib.stacks, {})

    def test_workholding(self):
        self.lib.rename_item('urn:vise', 'Makro 125')
        self.assertEqual(self.lib.item('urn:vise')['name'], 'Makro 125')
        stacks, machines = self.lib.users_of('urn:plate')
        self.assertEqual((stacks, machines), (['125 vise center'], ['DVF 5000 #1']))


class RangeLibraryTests(unittest.TestCase):
    def test_ranges_stored_and_checked(self):
        lib = Library(os.path.join(tempfile.mkdtemp(), 'l.json'))
        seats = VISE + ['FM_JawSeat_R1', 'FM_JawSeat_R2']
        lib.register('urn:v', 'V562X', nm.VISE, seats, jaw_interface='V5',
                     ranges_cm=nm.parse_ranges('A 8.3-78, R 60.3-128'))
        st = {'fixture': 'urn:v', 'jaws': {'position': 'R'}}
        self.assertEqual(tuple(round(x, 3) for x in lib.clamp_range(st)), (6.03, 12.8))
        with self.assertRaises(LibraryError):     # range for a position the file doesn't have
            lib.register('urn:v2', 'V2', nm.VISE, VISE, jaw_interface='V5',
                         ranges_cm=nm.parse_ranges('R 60-128'))


class RiserLibraryTests(unittest.TestCase):
    def setUp(self):
        self.lib = build(os.path.join(tempfile.mkdtemp(), 'l.json'))
        self.lib.register('urn:riser', '96 riser', nm.RISER, ['FM_ZP_96', 'FM_ZP_Center_96'])

    def test_kind_and_validation(self):
        self.assertEqual(nm.suggest_kind(['FM_ZP_96', 'FM_ZP_Center_96']), nm.RISER)
        self.assertTrue(nm.validate(nm.RISER, ['FM_ZP_96']))
        with self.assertRaises(LibraryError):
            self.lib.register('urn:x', 'bad', nm.RISER, ['FM_ZP_Center_96'])

    def test_stack_with_riser(self):
        s = vise_stack(riser={'urn': 'urn:riser', 'position': 'Center', 'pattern': '96'})
        self.assertEqual(self.lib.check_stack(s), [])
        s['riser']['position'] = 'Left'
        self.assertTrue(self.lib.check_stack(s))
        s = vise_stack(plate=None, machine='hmc', riser={'urn': 'urn:riser', 'position': 'Center', 'pattern': '96'})
        self.assertIn('A riser needs a zero point plate under it.', self.lib.check_stack(s))
        st = self.lib.save_stack(vise_stack(riser={'urn': 'urn:riser', 'position': 'Center', 'pattern': '96'}))
        with self.assertRaises(LibraryError):              # in use: can't be removed
            self.lib.remove_item('urn:riser')


class CenteringTests(unittest.TestCase):
    def test_flag_stored_only_when_off(self):
        lib = Library(os.path.join(tempfile.mkdtemp(), 'l.json'))
        a = lib.register('urn:a', 'V562X', nm.VISE, VISE, jaw_interface='V5')
        b = lib.register('urn:b', 'DX6', nm.VISE, VISE, jaw_interface='Kurt 6', centering=False)
        self.assertNotIn('centering', a)
        self.assertIs(b['centering'], False)
        b = lib.register('urn:b', 'DX6', nm.VISE, VISE, jaw_interface='Kurt 6', centering=True)
        self.assertNotIn('centering', b)


class CarriageLibraryTests(unittest.TestCase):
    def test_link_and_guard(self):
        lib = Library(os.path.join(tempfile.mkdtemp(), 'l.json'))
        lib.register('urn:car', 'DX6 carrier', nm.CARRIAGE, ['FM_Bolt'])
        v = lib.register('urn:dx6', 'DX6', nm.VISE, VISE, jaw_interface='Kurt 6', centering=False,
                         carriage='urn:car')
        self.assertEqual(v['carriage'], 'urn:car')
        with self.assertRaises(LibraryError):
            lib.remove_item('urn:car')                                   # the vise still uses it
        with self.assertRaises(LibraryError):
            lib.register('urn:dx4', 'DX4', nm.VISE, VISE, jaw_interface='Kurt 4', carriage='urn:nope')


class TwoPositionCarrierLibraryTests(unittest.TestCase):
    """Self-centering vise (KSC-style) whose carriers take the jaw in two places, reversible."""
    VISE_AR = VISE + ['FM_JawSeat_R1', 'FM_JawSeat_R2']

    def setUp(self):
        self.lib = build(os.path.join(tempfile.mkdtemp(), 'l.json'))
        self.lib.register('urn:car', 'KSC carrier', nm.CARRIAGE, ['FM_Bolt', 'FM_Bolt_B', 'FM_Slide'])
        self.lib.register('urn:ksc', 'KSC3', nm.VISE, self.VISE_AR, jaw_interface='125 Lang',
                          carriage='urn:car',
                          ranges_cm=nm.parse_ranges('A 0-60, AR 50-110, B 40-100, BR 90-150'))

    def stack(self, pos, rev=False):
        return vise_stack(fixture='urn:ksc', jaws={'urn': 'urn:jaw', 'position': pos, 'reversed': rev,
                                                   'seat': nm.SEAT_STEP})

    def test_positions_include_the_carriers(self):
        self.assertEqual(self.lib.jaw_positions(self.lib.item('urn:ksc')), ['A', 'B', 'R'])
        self.assertEqual(self.lib.check_stack(self.stack('B')), [])
        self.assertEqual(self.lib.check_stack(self.stack('B', rev=True)), [])
        self.assertTrue(self.lib.check_stack(self.stack('C')))

    def test_range_per_position_and_reversal(self):
        rng = lambda st: tuple(round(x * 10, 3) for x in self.lib.clamp_range(st))
        self.assertEqual(rng(self.stack('A')), (0, 60))
        self.assertEqual(rng(self.stack('A', rev=True)), (50, 110))
        self.assertEqual(rng(self.stack('B')), (40, 100))
        self.assertEqual(rng(self.stack('B', rev=True)), (90, 150))

    def test_range_keys_checked(self):
        with self.assertRaises(LibraryError):        # no position C on the vise or the carrier
            self.lib.register('urn:ksc', 'KSC3', nm.VISE, self.VISE_AR, jaw_interface='125 Lang',
                              carriage='urn:car', ranges_cm=nm.parse_ranges('C 0-60'))
        with self.assertRaises(LibraryError):        # B only exists through the carrier
            self.lib.register('urn:ksc2', 'KSC3 bare', nm.VISE, self.VISE_AR, jaw_interface='125 Lang',
                              ranges_cm=nm.parse_ranges('B 40-100'))

    def test_old_single_reversed_range_still_used(self):
        self.lib.register('urn:ksc', 'KSC3', nm.VISE, self.VISE_AR, jaw_interface='125 Lang',
                          carriage='urn:car', ranges_cm=nm.parse_ranges('A 0-60, R 50-110'))
        self.assertEqual(tuple(round(x * 10, 3) for x in self.lib.clamp_range(self.stack('A', rev=True))),
                         (50, 110))


class HubHookTests(unittest.TestCase):
    def test_after_save_and_read_only(self):
        path = os.path.join(tempfile.mkdtemp(), 'l.json')
        lib = Library(path)
        seen = []
        lib.after_save.append(seen.append)
        lib.register('urn:p', 'Plate', nm.PLATE, ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96'])
        lib.save()
        self.assertEqual(seen, [path])
        lib.read_only = 'offline'
        with self.assertRaises(LibraryError):
            lib.save()
        self.assertEqual(seen, [path])


class SharedSaveTests(unittest.TestCase):
    """Two computers editing one library file: neither loses the other's changes."""

    def setUp(self):
        import tempfile, shutil
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, 'library.json')
        lib = L.Library(self.path)
        lib.register('urn:a', 'Plate A', nm.PLATE, ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96'])
        lib.save()

    def test_both_edits_survive(self):
        pc1, pc2 = L.Library(self.path), L.Library(self.path)
        pc1.register('urn:b', 'Plate B', nm.PLATE, ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96'])
        pc1.save()
        pc2.register('urn:c', 'Plate C', nm.PLATE, ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96'])
        pc2.save()                                         # used to overwrite Plate B
        final = L.Library(self.path)
        self.assertEqual(sorted(final.workholding), ['urn:a', 'urn:b', 'urn:c'])
        self.assertEqual(pc2.merged_clashes, [])

    def test_delete_on_one_edit_on_other(self):
        pc1, pc2 = L.Library(self.path), L.Library(self.path)
        pc1.register('urn:b', 'Plate B', nm.PLATE, ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96'])
        pc1.save()
        del pc2.workholding['urn:a']
        pc2.save()
        final = L.Library(self.path)
        self.assertEqual(sorted(final.workholding), ['urn:b'])

    def test_same_entry_ours_wins_and_is_reported(self):
        pc1, pc2 = L.Library(self.path), L.Library(self.path)
        pc1.workholding['urn:a']['name'] = 'From PC1'
        pc1.save()
        pc2.workholding['urn:a']['name'] = 'From PC2'
        pc2.save()
        self.assertEqual(L.Library(self.path).workholding['urn:a']['name'], 'From PC2')
        self.assertEqual(pc2.merged_clashes, ['workholding/urn:a'])

    def test_single_computer_unchanged(self):
        lib = L.Library(self.path)
        lib.register('urn:b', 'Plate B', nm.PLATE, ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96'])
        lib.save()
        lib.workholding['urn:b']['name'] = 'Renamed'
        lib.save()
        self.assertEqual(L.Library(self.path).workholding['urn:b']['name'], 'Renamed')
