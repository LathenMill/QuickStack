"""Soft Jaws checks the typed gap before it moves anything (with a stand-in for Fusion)."""

import types
import unittest
from unittest import mock

from standin import FusionStandIn

FLIPPED = [[-1, 0, 0, 0], [0, 1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]]


def point(x, y, z):
    return types.SimpleNamespace(x=x, y=y, z=z)


class SoftJawsGap(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.sj = self.load('fusion_softjaw')
        self.adsk.core.Vector3D = types.SimpleNamespace(create=lambda *v: v)
        # A 10 x 4 x 2 cm part in two bodies, side by side across the jaws.
        self.bodies = [types.SimpleNamespace(y=-1.5, w=1.0), types.SimpleNamespace(y=0.5, w=3.0)]
        self.app.measureManager.getOrientedBoundingBox.side_effect = \
            lambda b, along, other: types.SimpleNamespace(centerPoint=point(0, b.y, 0), length=b.w)
        self.put(mock.patch.object(self.sj, '_part_bodies', return_value=self.bodies))
        self.moved = self.put(mock.patch.object(self.load('fusion_stack'), 'jaws_are_copies',
                                                side_effect=RuntimeError('went on to move the jaws')))

    def run_with(self, gap, clamp=(0.83, 7.8), note=None):
        c = object.__new__(self.sj._Controller)
        c.design, c.lib, c.stack, c.held, c.inputs = mock.MagicMock(), mock.MagicMock(), {}, FLIPPED, mock.MagicMock()
        c.design.unitsManager.formatInternalValue.side_effect = lambda cm, *a: '{:.1f} mm'.format(cm * 10)
        c.lib.clamp_range.return_value, c.lib.range_note.return_value = clamp, note
        c.inputs.itemById.return_value.value = gap
        with mock.patch.object(self.sj, '_measured_held', return_value=FLIPPED), \
                mock.patch.object(self.sj.trail, 'start'):
            c.execute()

    def test_width_across_all_bodies(self):
        self.assertAlmostEqual(self.sj._width_across(None, FLIPPED), 4.0)

    def test_as_wide_as_the_part_stops_before_anything_moves(self):
        self.run_with(4.5)
        self.assertIn('Nothing was cut. Jaw gap 45.0 mm is as wide as the part (40.0 mm across the jaws)', self.boxes[0])
        self.assertFalse(self.moved.called)

    def test_outside_the_range_or_0_says_what_to_type(self):
        self.run_with(0.5)
        self.assertIn('Type a gap in that range.', self.boxes[0])
        self.run_with(0.0)
        self.assertEqual(self.boxes[1], 'Nothing was cut. Enter a jaw gap bigger than 0.')

    def test_a_good_gap_goes_on(self):
        with self.assertRaisesRegex(RuntimeError, 'went on'):
            self.run_with(2.0)
        self.assertEqual(self.boxes, [])

    def test_a_range_that_may_be_wrong_does_not_stop_it(self):
        with self.assertRaisesRegex(RuntimeError, 'went on'):
            self.run_with(0.5, note='The clamping range may be wrong for Soft.')
        self.run_with(4.5, note='The clamping range may be wrong for Soft.')
        self.assertIn('as wide as the part', self.boxes[0])


if __name__ == '__main__':
    unittest.main()
