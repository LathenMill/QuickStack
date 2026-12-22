"""Clamping range per jaw. Real numbers: Schunk KSC3 125-160 with its serrated (stepped) jaw, whose
range the vendor gives, and the soft jaws, read from the rigged files 2026-12-22."""

import os
import tempfile
import unittest

from qs import names as nm
from qs import reach as RE
from qs import xform as X
from qs.library import Library, LibraryError


def at(x, z=0.0):
    return X.trans((x, 0.0, z))


SERRATED = {'FM_Bolt': at(0), 'FM_Grip': at(2.496, 3.0), 'FM_GripRev': at(1.32, 3.0)}
SOFT = {'FM_Bolt': at(0), 'FM_Grip': at(3.302, 4.1402)}
SERRATED_ENDS, SOFT_ENDS = (-2.85, 2.848), (-2.794, 3.302)
RANGES = 'A 8-47.6, AR 84-123.6, B 47.4-87, BR 123.4-163'
VISE = ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_JawSeat_R1', 'FM_JawSeat_R2', 'FM_ZP_96']


class MeasureTests(unittest.TestCase):
    def test_serrated(self):
        r = RE.measure(SERRATED, SERRATED_ENDS)
        self.assertEqual(r, {'grips': {'FM_Grip': 2.496, 'FM_GripRev': -1.32}, 'front': 2.848, 'back': 2.85})

    def test_same_wherever_the_jaw_sits_in_its_file(self):
        place = X.mul(X.trans((5.0, -2.0, 7.0)), X.rotz(90))
        moved = {k: X.mul(place, f) for k, f in SERRATED.items()}
        self.assertEqual(RE.measure(moved, SERRATED_ENDS), RE.measure(SERRATED, SERRATED_ENDS))

    def test_needs_bolt_and_grip(self):
        self.assertIsNone(RE.measure({'FM_Bolt': at(0)}))
        self.assertIsNone(RE.measure({'FM_Grip': at(1)}))

    def test_touching(self):
        self.assertAlmostEqual(RE.touching(RE.measure(SERRATED, SERRATED_ENDS), False), 0.704)
        self.assertAlmostEqual(RE.touching(RE.measure(SERRATED, SERRATED_ENDS), True), 8.34)   # just under AR's 84
        self.assertEqual(RE.touching(RE.measure(SOFT, SOFT_ENDS), False), 0.0)
        self.assertEqual(RE.touching(RE.measure(SOFT), False), 0.0)          # no bodies measured


class ClampRangeTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library(os.path.join(tempfile.mkdtemp(), 'l.json'))
        self.lib.register('urn:car', 'Carrier', nm.CARRIAGE, ['FM_Bolt', 'FM_Bolt_B', 'FM_Slide'])
        self.lib.save_machine('MAM')
        self.jaw('urn:hard', 'Serrated', nm.HARD_JAW, SERRATED, SERRATED_ENDS)
        self.jaw('urn:soft', 'Soft', nm.SOFT_JAW, SOFT, SOFT_ENDS)
        self.vise('urn:hard')

    def jaw(self, urn, name, kind, frames, ends=None, measured=True):
        kw = {'cut_opening_cm': 2.54} if kind == nm.SOFT_JAW else {}
        self.lib.register(urn, name, kind, list(frames), jaw_interface='KSC3',
                          reach=RE.measure(frames, ends) if measured else None, **kw)

    def vise(self, range_jaw, ranges=RANGES):
        return self.lib.register('urn:ksc', 'KSC3 Base', nm.VISE, VISE, jaw_interface='KSC3', carriage='urn:car',
                                 ranges_cm=nm.parse_ranges(ranges), range_jaw=range_jaw)

    def stack(self, jaw, pos='A', rev=False, seat=nm.SEAT_STEP):
        return {'name': 's', 'machine': 'mam', 'plate': None, 'fixture': 'urn:ksc',
                'jaws': {'urn': jaw, 'position': pos, 'reversed': rev, 'seat': seat}}

    def rng(self, *a, **k):
        return tuple(round(v * 10, 2) for v in self.lib.clamp_range(self.stack(*a, **k)))

    def test_the_vendors_jaw_keeps_the_vendors_numbers(self):
        self.assertEqual(self.rng('urn:hard'), (8, 47.6))
        self.assertEqual(self.rng('urn:hard', rev=True), (84, 123.6))
        self.assertEqual(self.rng('urn:hard', 'B'), (47.4, 87))
        self.assertEqual(self.rng('urn:hard', 'B', rev=True), (123.4, 163))

    def test_soft_jaws_close_until_they_touch_and_open_less(self):
        self.assertEqual(self.rng('urn:soft'), (0, 31.48))
        self.assertEqual(self.rng('urn:soft', 'B'), (31.28, 70.88))
        for pos in 'AB':
            self.assertIsNone(self.lib.range_note(self.stack('urn:soft', pos)))

    def test_same_carrier_travel_as_the_vendors_jaw(self):
        """At its largest opening every jaw has the carriers in the same place (xform.layout)."""
        holder = {'name': 'KSC3', 'kind': nm.VISE}
        seats = {'FM_Bottom': X.ident(), 'FM_Center': X.ident(), 'FM_JawSeat_A1': X.mul(at(-5), X.ident()),
                 'FM_JawSeat_A2': X.mul(at(5), X.rotz(180))}
        def bolts(urn, frames):
            st = self.stack(urn)
            r = X.layout(st, None, holder, seats, {'name': urn}, frames, self.lib.clamp_range(st)[1])
            a, b = (X.origin(r['targets'][j][1]) for j in ('jaw1', 'jaw2'))
            return abs(a[0] - b[0])
        self.assertAlmostEqual(bolts('urn:hard', SERRATED), 9.752)
        self.assertAlmostEqual(bolts('urn:soft', SOFT), 9.752)

    def test_reversed_and_second_step(self):
        two = dict(SERRATED, FM_Grip2=at(1.496, 2.0), FM_GripRev=at(0.82, 3.0))
        self.jaw('urn:two', 'Two step', nm.HARD_JAW, two, SERRATED_ENDS)
        self.assertEqual(self.rng('urn:two', seat=nm.SEAT_STEP2), (28, 67.6))      # 10 mm further back
        self.assertEqual(self.rng('urn:two', rev=True), (74, 113.6))               # 5 mm further forward

    def test_jaws_that_touch_too_soon_are_refused(self):
        self.jaw('urn:long', 'Long nose', nm.SOFT_JAW, {'FM_Bolt': at(0), 'FM_Grip': at(6)}, (-3, 6))
        errs = self.lib.check_stack(self.stack('urn:long'))
        self.assertEqual(len(errs), 1)
        self.assertIn('the jaws touch', errs[0])
        self.assertEqual(self.lib.clamp_range(self.stack('urn:long')), (0, 0))
        self.assertEqual(self.lib.check_stack(self.stack('urn:soft')), [])

    def test_not_set_or_not_measured_keeps_the_range_and_says_so(self):
        self.vise(None)
        self.assertEqual(self.rng('urn:soft'), (8, 47.6))
        self.assertIn('Range above is for', self.lib.range_note(self.stack('urn:soft')))
        self.vise('urn:hard')
        self.jaw('urn:soft', 'Soft', nm.SOFT_JAW, SOFT, measured=False)
        self.assertEqual(self.rng('urn:soft'), (8, 47.6))
        self.assertIn('Soft is not measured yet', self.lib.range_note(self.stack('urn:soft')))
        self.assertIsNone(self.lib.range_note(self.stack('urn:hard')))
        self.jaw('urn:hard', 'Serrated', nm.HARD_JAW, SERRATED, measured=False)
        self.assertIn('Serrated and Soft are not measured yet', self.lib.range_note(self.stack('urn:soft')))

    def test_no_note_with_one_jaw_or_no_range(self):
        self.vise(None)
        self.lib.remove_item('urn:soft')
        self.assertIsNone(self.lib.range_note(self.stack('urn:hard')))
        self.vise(None, ranges='')
        self.assertIsNone(self.lib.clamp_range(self.stack('urn:hard')))
        self.assertIsNone(self.lib.range_note(self.stack('urn:hard')))

    def test_saved_and_loaded(self):
        self.lib.save()
        self.lib = Library(self.lib.path)
        self.assertEqual(self.rng('urn:soft'), (0, 31.48))

    def test_guess_and_guards(self):
        self.assertEqual(self.lib.range_jaw_guess('ksc3'), 'urn:hard')           # the only hard jaw
        self.jaw('urn:hard2', 'Smooth', nm.HARD_JAW, SERRATED)
        self.assertIsNone(self.lib.range_jaw_guess('KSC3'))
        self.assertEqual(self.lib.range_jaw_guess('KSC3', 'urn:ksc'), 'urn:hard')  # saved on the vise
        with self.assertRaises(LibraryError):
            self.lib.remove_item('urn:hard')
        with self.assertRaises(LibraryError):
            self.vise('urn:car')

    def test_what_each_jaw_gets_follows_the_picked_jaw(self):
        text = lambda jaw: nm.ranges_by_jaw_text(self.lib.ranges_by_jaw(nm.parse_ranges(RANGES), jaw, 'ksc3'))
        self.assertEqual(text('urn:hard'), 'Serrated: A 8-47.6, AR 84-123.6, B 47.4-87, BR 123.4-163\n'
                                           'Soft: A 0-31.5, B 31.3-70.9')
        # The wrong jaw picked: the typed numbers now belong to the soft jaw, and it shows.
        self.assertTrue(text('urn:soft').startswith('Soft: A 8-47.6, B 47.4-87\nSerrated: '))
        self.assertIn('Serrated: A 24.1-63.7, AR not known, B 63.5-103.1, BR not known', text('urn:soft'))

    def test_what_each_jaw_gets_matches_the_stacks(self):
        for name, got in self.lib.ranges_by_jaw(nm.parse_ranges(RANGES), 'urn:hard', 'KSC3'):
            urn = 'urn:hard' if name == 'Serrated' else 'urn:soft'
            for key, r in got.items():
                self.assertEqual(r, self.lib.clamp_range(self.stack(urn, key[0], rev=key.endswith('R'))))

    def test_what_each_jaw_gets_not_measured_or_touching(self):
        self.jaw('urn:soft', 'Soft', nm.SOFT_JAW, SOFT, measured=False)
        self.jaw('urn:long', 'Zlong', nm.SOFT_JAW, {'FM_Bolt': at(0), 'FM_Grip': at(6)}, (-3, 6))
        text = nm.ranges_by_jaw_text(self.lib.ranges_by_jaw({'A': (0.8, 4.76)}, 'urn:hard', 'KSC3'))
        self.assertIn('Soft: not known, a jaw isn\'t measured yet', text)
        self.assertIn('Zlong: A no (the jaws touch first)', text)

    def test_note_when_the_picked_jaw_cannot_be_reversed(self):
        self.vise('urn:soft')
        note = self.lib.range_note(self.stack('urn:hard', rev=True))
        self.assertIn('it is set for Soft, which can\'t be reversed', note)
        self.assertNotIn('measured', note)

    def test_range_text(self):
        self.assertEqual(nm.range_text((0.0, 3.148)), '0 to 31.5 mm')


if __name__ == '__main__':
    unittest.main()
