"""Check fit: overlaps between a stack's parts sorted into rig errors and normal bolt overlaps.
Sizes are the KSC3 interference results (cm) from before and after the 0.37.5 rig fix."""

import unittest

from qs import fitcheck as F

SLAB = (0.04, 6.0, 3.0)            # a jaw 0.4 mm into its carrier (thin along X here)
SLAB_Z = (6.0, 3.0, 0.04)          # the same, thin along Z (up): sits too low
BOLT = (1.0, 1.0, 1.529)           # M10 jaw bolt in a hole drawn at tap-drill size (0.3486 cm3)
SCREW = (1.595, 1.77, 1.595)       # the drive screw through a carrier's nut (0.6346 cm3)
WRONG = (12.5, 4.69, 3.18)         # a jaw dropped into the adapter plate: a solid chunk


class ClassifyTests(unittest.TestCase):
    def test_slab_is_a_rig_error(self):
        self.assertEqual(F.classify(SLAB_Z), (F.SINKS, 2, 0.04))
        self.assertEqual(F.classify(SLAB)[:2], (F.SINKS, 0))

    def test_bolts_and_screws_are_normal(self):
        self.assertEqual(F.classify(BOLT, 0.3486)[0], F.OVERLAPS)
        self.assertEqual(F.classify(SCREW, 0.6346)[0], F.OVERLAPS)

    def test_a_part_in_the_wrong_place_is_an_error(self):
        self.assertEqual(F.classify(WRONG, 120.0)[0], F.CLASH)
        self.assertEqual(F.classify((4.06, 0.77, 0.27), 0.6)[0], F.CLASH)   # jaw 2.7 mm into the base
        self.assertEqual(F.classify(BOLT, 1.4)[0], F.CLASH)                 # round but solid: not a thread

    def test_small_cube_is_not_a_slab(self):
        # a 1.5 mm pin end: thin, but not much thinner than its other sides
        self.assertEqual(F.classify((0.15, 0.15, 0.3), 0.002)[0], F.OVERLAPS)


class ReportTests(unittest.TestCase):
    def test_findings_group_same_lumps_and_put_errors_first(self):
        fs = F.findings([('Carrier 1', 'Jaw 1', [(0.3486, BOLT), (0.3486, BOLT)]),
                         ('Jaw 1', 'SCHUNK KSC3 Base', [(0.7, SLAB_Z)])])
        self.assertEqual([f[0] for f in fs], [F.SINKS, F.OVERLAPS])
        self.assertEqual(fs[1][-1], 2)                       # two bolts, one line

    def test_wording_mm_and_inch(self):
        sink = F.findings([('Jaw 1', 'Carrier 1', [(0.7, SLAB_Z)])])[0]
        self.assertEqual(F.describe(sink, 'mm'),
                         'Jaw 1 sits 0.40 mm into Carrier 1: one of them is at the wrong height.')
        self.assertIn('0.016 in', F.describe(sink, 'in'))
        side = F.findings([('Carrier 1', 'Carrier 2', [(0.1, SLAB)])])[0]
        self.assertEqual(F.describe(side, 'mm'), 'Carrier 1 and Carrier 2 run 0.40 mm into each other.')
        clash = F.findings([('Adapter', 'Jaw 1', [(120.0, WRONG)])])[0]
        self.assertEqual(F.describe(clash, 'mm'), 'Adapter and Jaw 1 run into each other, 125.0 x 46.9 x '
                                                  '31.8 mm: one of them is in the wrong place.')
        bolt = F.findings([('Carrier 1', 'Jaw 1', [(0.3486, BOLT), (0.3486, BOLT)])])[0]
        self.assertIn('(2 places), 10.0 x 10.0 x 15.3 mm', F.describe(bolt, 'mm'))

    def test_report(self):
        ok = [('the smallest opening, 8.00 mm', []), ('the largest opening, 47.60 mm', [])]
        title, text, errors = F.report('KSC3', ok, 'mm', shown='the smallest opening, 8.00 mm')
        self.assertEqual((title, errors), ('Check fit: "KSC3" fits', 0))
        self.assertEqual(text.count('no parts run into each other'), 2)
        self.assertNotIn('The view shows', text)
        bad = [('8 mm', F.findings([('Jaw 1', 'Carrier 1', [(0.7, SLAB_Z)]),
                                    ('Carrier 1', 'Jaw 1', [(0.3486, BOLT)])]))]
        title, text, errors = F.report('KSC3', bad, 'mm', shown='8 mm')
        self.assertEqual((title, errors), ('Check fit: 1 problem in "KSC3"', 1))
        self.assertIn('\u2716 Jaw 1 sits 0.40 mm into Carrier 1', text)
        self.assertIn('  ? Carrier 1 and Jaw 1, 10.0 x 10.0 x 15.3 mm', text)
        self.assertIn('The view shows the stack at 8 mm, overlaps in red (\u2716) and yellow (?).', text)
        bolts = F.findings([('Carrier 1', 'Jaw 1', [(0.3486, BOLT)])])
        text = F.report('KSC3', [('8 mm', bolts), ('47.6 mm', bolts)], 'mm', shown='8 mm')[1]
        self.assertIn('overlaps in yellow (?).', text)
        self.assertEqual(text.count('Carrier 1 and Jaw 1'), 1)          # listed once, not per opening
        # The drive screw's overlap gets shorter as its nut moves: still one line.
        screw_far = (1.6, 1.06, 1.6)
        text = F.report('KSC3', [('8 mm', F.findings([('Base', 'Carrier 2', [(0.66, SCREW)])])),
                                 ('47.6 mm', F.findings([('Base', 'Carrier 2', [(0.4, screw_far)])]))],
                        'mm')[1]
        self.assertEqual(text.count('Base and Carrier 2'), 1)
        # Bolts and a dowel pin between the same two parts: both listed.
        pin = (0.6, 0.6, 1.2)
        fs = F.findings([('Carrier 1', 'Jaw 1', [(0.3486, BOLT), (0.3486, BOLT), (0.08, pin)])])
        text = F.report('KSC3', [('8 mm', fs)], 'mm')[1]
        self.assertEqual(text.count('Carrier 1 and Jaw 1'), 2)


if __name__ == '__main__':
    unittest.main()
