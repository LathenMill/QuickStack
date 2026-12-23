"""Register measures a jaw only when all of it can be measured (with a stand-in for Fusion)."""

import types
import unittest

from standin import FusionStandIn


class Frame(object):
    def __init__(self, x):
        self.x = x

    def getCell(self, r, c):
        return self.x if (r, c) == (0, 3) else float(r == c)


def body(lo, hi, visible=True):
    return types.SimpleNamespace(name='Body1', isSolid=True, isVisible=visible, lo=lo, hi=hi)


class JawReach(FusionStandIn):
    """A stepped jaw: gripping face 20 mm from the bolt, body 10 mm past it."""
    def reach(self, *bodies, origins=(('FM_Bolt', 0.0), ('FM_Grip', 2.0))):
        self.adsk.core.Vector3D = types.SimpleNamespace(create=lambda *v: v)

        def box(b, along, across):
            if b.lo is None:
                raise RuntimeError('InternalValidationError')
            return types.SimpleNamespace(centerPoint=types.SimpleNamespace(x=(b.lo + b.hi) / 2.0, y=0, z=0),
                                         length=b.hi - b.lo)
        self.app.measureManager.getOrientedBoundingBox.side_effect = box
        root = types.SimpleNamespace(
            jointOrigins=[types.SimpleNamespace(name=n, transform=Frame(x)) for n, x in origins],
            bRepBodies=list(bodies), allOccurrences=[])
        return self.load('fusion_register').jaw_reach(types.SimpleNamespace(rootComponent=root))

    def test_measured(self):
        got, problem = self.reach(body(-2.0, 3.0), body(-9.0, 9.0, visible=False))
        self.assertIsNone(problem)
        self.assertEqual((got['front'], got['back']), (3.0, 2.0))
        self.assertAlmostEqual(self.load('reach').touching(got, False), 2.0)        # touch at 20 mm

    def test_hidden_bodies_are_not_a_measured_jaw(self):
        got, problem = self.reach(body(-2.0, 3.0, visible=False))
        self.assertIsNone(got)
        self.assertIn('bodies are hidden', problem)

    def test_a_body_fusion_cannot_measure(self):
        got, problem = self.reach(body(-2.0, 1.0), body(None, None))
        self.assertIsNone(got)
        self.assertIn('Body1', problem)

    def test_no_grip(self):
        got, problem = self.reach(body(-2.0, 3.0), origins=(('FM_Bolt', 0.0),))
        self.assertIsNone(got)
        self.assertIn('FM_Grip', problem)


if __name__ == '__main__':
    unittest.main()
