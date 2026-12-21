"""Adapter plates: a plate bolted to the machine pallet that a vise, fixture or zero-point plate
bolts onto (no zero-point pattern of its own)."""

import os
import tempfile
import unittest

from qs import names as nm
from qs import rig as R
from qs import xform as X
from qs.library import Library, LibraryError


def r(v):
    return tuple(round(c, 4) + 0.0 for c in v)


def M(a):
    """Fusion's Matrix3D.asArray() (row-major, translation in column 3) as a 4x4."""
    return [list(a[0:4]), list(a[4:8]), list(a[8:12]), [0.0, 0.0, 0.0, 1.0]]


# The MAM pallet adapter plate (Z-up file, cm) as it would be rigged: bottom on the pallet,
# one mounting spot at the top-face centre, 25.4 mm up.
ADAPTER = {
    'FM_PlateMount': M([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]),
    'FM_WCS': M([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 2.54]),
    'FM_AP_Center': M([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 2.54]),
}
# The Schunk KSC3 125-160 base exactly as rigged (Y-up file): stud origin at its bottom centre.
KSC3 = {
    'FM_ZP_96': M([-1, 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0]),
    'FM_Center': M([-1, 0, 0, 0, 0, 0, 1, 4.385, 0, 1, 0, 0]),
    'FM_JawSeat_A1': M([0, -1, 0, 0, 0, 0, 1, 4.54, -1, 0, 0, 3.053]),
    'FM_JawSeat_A2': M([0, 1, 0, 0, 0, 0, 1, 4.54, 1, 0, 0, -3.053]),
}
JAW = {
    'FM_Bolt': M([0, -1, 0, 0, 0, 0, 1, -0.42, -1, 0, 0, 0]),
    'FM_Grip': M([0, -1, 0, 0, 0, 0, 1, 3.0, -1, 0, 0, -2.496]),
}
Zup = lambda o: X.frame(o, (1, 0, 0), (0, 1, 0), (0, 0, 1))
ZP_PLATE = {'FM_PlateMount': Zup((0, 0, 0)), 'FM_WCS': Zup((0, 0, 3.0)),
            'FM_ZP_Center_96': Zup((0, 0, 3.0))}
HOLDER = {'name': 'KSC3', 'kind': nm.VISE}
JAWE = {'name': 'KSC3 jaw', 'kind': nm.HARD_JAW}


def stack(adapter=('Center', 0), plate=None):
    s = {'fixture': 'v', 'jaws': {'urn': 'j', 'position': 'A', 'seat': nm.SEAT_STEP}, 'offsets': {}}
    if adapter:
        s['adapter'] = {'urn': 'a', 'position': adapter[0], 'rotation': adapter[1]}
    if plate:
        s['plate'] = {'urn': 'p', 'position': 'Center', 'pattern': '96', 'rotation': 0}
    return s


class NamesTests(unittest.TestCase):
    KEYS = ['FM_PlateMount', 'FM_WCS', 'FM_AP_Center', 'FM_AP_Left']

    def test_spots_center_first(self):
        self.assertEqual(nm.adapter_spots(self.KEYS), ['Center', 'Left'])
        self.assertEqual(nm.spot_name('Center'), 'FM_AP_Center')

    def test_kind_guess_and_validation(self):
        self.assertEqual(nm.suggest_kind(self.KEYS), nm.ADAPTER)
        self.assertEqual(nm.validate(nm.ADAPTER, self.KEYS), [])
        self.assertTrue(nm.validate(nm.ADAPTER, ['FM_PlateMount', 'FM_WCS']))   # no spots
        # A zero-point plate is still a plate.
        self.assertEqual(nm.suggest_kind(['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96']), nm.PLATE)

    def test_bottom_point(self):
        self.assertEqual(nm.bottom_point(['FM_Center', 'FM_ZP_96']), 'FM_ZP_96')
        self.assertEqual(nm.bottom_point(['FM_Bottom', 'FM_ZP_96']), 'FM_Bottom')
        self.assertIsNone(nm.bottom_point(['FM_Center', 'FM_JawSeat_A1']))


class RigTests(unittest.TestCase):
    BASE = {'up': (0, 0, 1), 'x': (1, 0, 0), 'mount': (0, 0, 0), 'wcs': (0, 0, 2.54)}

    def test_no_spots_gives_one_center_spot_on_the_top_face(self):
        out = R.plan(nm.ADAPTER, dict(self.BASE, spots=[]), pattern=None)
        self.assertEqual(sorted(out), ['FM_AP_Center', 'FM_PlateMount', 'FM_WCS'])
        self.assertEqual(r(out['FM_AP_Center'][0]), (0, 0, 2.54))

    def test_spots_named_along_x(self):
        out = R.plan(nm.ADAPTER, dict(self.BASE, spots=[(5, 0, 2.54), (-5, 0, 2.54)]))
        self.assertEqual(r(out['FM_AP_Left'][0]), (-5, 0, 2.54))
        self.assertEqual(r(out['FM_AP_Right'][0]), (5, 0, 2.54))

    def test_vise_that_only_bolts_down(self):
        picks = {'up': (0, 0, 1), 'x': (1, 0, 0), 'stud': (0, 0, 0), 'center': (0, 0, 5),
                 'seat1': (0, 3, 4.5), 'seat2': (0, -3, 4.5)}
        out = R.plan(nm.VISE, picks, pattern=None)
        self.assertIn('FM_Bottom', out)
        self.assertFalse(nm.studs(list(out)))

    def test_plate_needs_a_pattern(self):
        with self.assertRaises(R.RigError):
            R.plan(nm.PLATE, dict(self.BASE, receivers=[(0, 0, 2.54)]), pattern=None)


class LayoutTests(unittest.TestCase):
    def test_ksc3_bolted_to_the_adapter(self):
        res = X.layout(stack(), None, HOLDER, KSC3, JAWE, JAW, 0.8, adapter_frames=ADAPTER)
        occ = res['occ']
        self.assertEqual(r(X.origin(occ['adapter'])), (0, 0, 0))
        # Base bottom centre on the adapter's top-face centre; dowels at (0, +-50 mm) like the plate.
        self.assertEqual(r(X.apply(occ['holder'], (0, 0, 0))), (0, 0, 2.54))
        self.assertEqual(r(X.apply(occ['holder'], (0, 0, 5.0))), (0, 5.0, 2.54))
        self.assertEqual(res['targets']['holder'][0], 'FM_ZP_96')
        # Grips 8 mm apart, 79.6 mm above the pallet (25.4 adapter + 54.2 vise to the grip).
        g1 = X.apply(occ['jaw1'], X.origin(JAW['FM_Grip']))
        g2 = X.apply(occ['jaw2'], X.origin(JAW['FM_Grip']))
        self.assertAlmostEqual(abs(g1[1] - g2[1]), 0.8)
        self.assertAlmostEqual(g1[2], 2.54 + 4.54 + 3.42)

    def test_rotation_on_the_adapter(self):
        res = X.layout(stack(adapter=('Center', 90)), None, HOLDER, KSC3, JAWE, JAW, 0.8,
                       adapter_frames=ADAPTER)
        # Turned 90 deg: the dowel that was at +Y is now at -X.
        self.assertEqual(r(X.apply(res['occ']['holder'], (0, 0, 5.0))), (-5.0, 0, 2.54))

    def test_zero_point_plate_on_the_adapter(self):
        res = X.layout(stack(plate=True), ZP_PLATE, HOLDER, KSC3, JAWE, JAW, 0.8, adapter_frames=ADAPTER)
        occ = res['occ']
        self.assertEqual(r(X.origin(occ['plate'])), (0, 0, 2.54))          # plate bottom on the spot
        self.assertEqual(res['targets']['plate'][0], 'FM_PlateMount')
        self.assertEqual(r(X.apply(occ['holder'], (0, 0, 0))), (0, 0, 5.54))   # vise on its receiver

    def test_without_an_adapter_nothing_changes(self):
        res = X.layout(stack(adapter=None), None, HOLDER, KSC3, JAWE, JAW, 0.8)
        self.assertNotIn('adapter', res['occ'])
        self.assertEqual(r(X.apply(res['occ']['holder'], (0, 0, 0))), (0, 0, 0))

    def test_missing_spot_and_missing_bottom(self):
        with self.assertRaises(X.LayoutError):
            X.layout(stack(adapter=('Left', 0)), None, HOLDER, KSC3, JAWE, JAW, 0.8, adapter_frames=ADAPTER)
        no_bottom = {k: v for k, v in KSC3.items() if k != 'FM_ZP_96'}
        with self.assertRaises(X.LayoutError):
            X.layout(stack(), None, HOLDER, no_bottom, JAWE, JAW, 0.8, adapter_frames=ADAPTER)

    def test_two_vises_on_a_zero_point_plate_on_the_adapter(self):
        plate = dict(ZP_PLATE, FM_ZP_Left_96=Zup((-10, 0, 3.0)), FM_ZP_Right_96=Zup((10, 0, 3.0)))
        s = stack(plate=True)
        s['plate']['position'] = 'Left'
        s['plate2'] = {'position': 'Right', 'rotation': 0}
        res = X.layout_stack(s, plate, HOLDER, KSC3, JAWE, JAW, 0.8, adapter_frames=ADAPTER)
        self.assertEqual(r(X.origin(res['occ']['plate'])), (0, 0, 2.54))
        self.assertAlmostEqual(res['span'], 20.0)                  # the two receivers, 200 mm apart
        self.assertEqual(r(X.apply(res['occ']['holder_b'], (0, 0, 0))), (10, 0, 5.54))


class LibraryTests(unittest.TestCase):
    VISE = ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_ZP_96']

    def setUp(self):
        self.lib = Library(os.path.join(tempfile.mkdtemp(), 'lib.json'))
        self.lib.register('urn:ad', 'MAM adapter', nm.ADAPTER, ['FM_PlateMount', 'FM_WCS', 'FM_AP_Center'])
        self.lib.register('urn:zp', 'Lang 96', nm.PLATE, ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96'])
        self.lib.register('urn:vise', 'KSC3', nm.VISE, self.VISE, jaw_interface='KSC3')
        self.lib.register('urn:bolt', 'Bolt-down vise', nm.VISE,
                          ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_Bottom'], jaw_interface='KSC3')
        self.lib.register('urn:bare', 'Bare vise', nm.VISE,
                          ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2'], jaw_interface='KSC3')
        self.lib.register('urn:jaw', 'KSC3 jaw', nm.HARD_JAW, ['FM_Bolt', 'FM_Grip'], jaw_interface='KSC3')
        self.lib.save_machine('MAM 42V', plates=['urn:ad', 'urn:zp'])

    def stack(self, **kw):
        s = {'name': 'KSC3 on adapter', 'machine': 'mam-42v', 'fixture': 'urn:vise',
             'adapter': {'urn': 'urn:ad', 'position': 'Center', 'rotation': 0},
             'jaws': {'urn': 'urn:jaw', 'position': 'A', 'reversed': False, 'seat': nm.SEAT_STEP}}
        s.update(kw)
        return s

    def test_machine_lists_adapter_plates(self):
        self.assertEqual(self.lib.machines['mam-42v']['plates'], ['urn:ad', 'urn:zp'])
        with self.assertRaises(LibraryError):
            self.lib.save_machine('Bad', plates=['urn:vise'])

    def test_vise_bolted_to_the_adapter(self):
        self.assertEqual(self.lib.check_stack(self.stack()), [])
        self.assertEqual(self.lib.check_stack(self.stack(fixture='urn:bolt')), [])
        saved = self.lib.save_stack(self.stack())
        self.assertEqual(saved['plate'], None)

    def test_zero_point_plate_on_the_adapter(self):
        s = self.stack(plate={'urn': 'urn:zp', 'position': 'Center', 'pattern': '96', 'rotation': 0})
        self.assertEqual(self.lib.check_stack(s), [])

    def test_adapter_errors(self):
        bad_spot = self.stack(adapter={'urn': 'urn:ad', 'position': 'Left', 'rotation': 0})
        self.assertTrue(any('mounting spot' in e for e in self.lib.check_stack(bad_spot)))
        not_adapter = self.stack(adapter={'urn': 'urn:zp', 'position': 'Center', 'rotation': 0})
        self.assertTrue(any('not a registered adapter' in e for e in self.lib.check_stack(not_adapter)))
        bare = self.stack(fixture='urn:bare')
        self.assertTrue(any('no bottom point' in e for e in self.lib.check_stack(bare)))
        turned = self.stack(adapter={'urn': 'urn:ad', 'position': 'Center', 'rotation': 45})
        self.assertTrue(self.lib.check_stack(turned))

    def test_adapter_must_be_on_the_machine(self):
        self.lib.save_machine('Other', plates=['urn:zp'])
        errs = self.lib.check_stack(self.stack(machine='other'))
        self.assertTrue(any('is not on Other' in e for e in errs))

    def test_used_adapter_cannot_be_removed(self):
        self.lib.save_stack(self.stack())
        with self.assertRaises(LibraryError):
            self.lib.remove_item('urn:ad')


if __name__ == '__main__':
    unittest.main()


class JawTypeWarningTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library(os.path.join(tempfile.mkdtemp(), 'lib.json'))
        self.lib.register('urn:vise', 'KSC3 Base', nm.VISE,
                          ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_ZP_96'], jaw_interface='Self Centering')

    def test_jaws_that_fit_no_vise_are_warned(self):
        w = self.lib.jaw_type_warning(nm.HARD_JAW, 'Serrated')
        self.assertIn('KSC3 Base ("Self Centering")', w)
        self.assertIsNone(self.lib.jaw_type_warning(nm.HARD_JAW, 'self-centering'))   # case/dash ignored

    def test_vise_with_no_matching_jaws(self):
        self.assertIsNone(self.lib.jaw_type_warning(nm.VISE, 'Anything'))     # no jaws yet: nothing to match
        self.lib.register('urn:jaw', 'KSC3 Jaw', nm.HARD_JAW, ['FM_Bolt', 'FM_Grip'], jaw_interface='Serrated')
        self.assertIn('KSC3 Jaw ("Serrated")', self.lib.jaw_type_warning(nm.VISE, 'Self Centering'))
        self.assertIsNone(self.lib.jaw_type_warning(nm.VISE, 'serrated'))

    def test_own_entry_and_other_kinds_ignored(self):
        # Re-registering the only vise: it has nothing to match against but itself.
        self.assertIsNone(self.lib.jaw_type_warning(nm.HARD_JAW, 'Serrated', urn='urn:vise'))
        self.assertIsNone(self.lib.jaw_type_warning(nm.PLATE, 'x'))
        self.assertIsNone(self.lib.jaw_type_warning(nm.HARD_JAW, '  '))
