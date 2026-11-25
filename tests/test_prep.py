import unittest

from qs import names as nm
from qs import orient as o
from qs import prep as P

IN = 2.54


def profile_edges(dv, length):
    """Edges along X of the extruded dovetail section, as Fusion would list them."""
    out = []
    for k, (y, z) in enumerate(dv.profile(3.0)):
        out.append(('e{}'.format(k), (-length / 2, y, z), (length / 2, y, z)))
    return out


class PrepTests(unittest.TestCase):
    def setUp(self):
        self.dv = o.size_dovetail(2.5 * IN, nm.DOVETAIL_5TH_AXIS)

    def test_roles_from_the_real_template(self):
        self.assertEqual(P.role_of('face', 'face mill'), P.ROLE_FACE)
        self.assertEqual(P.role_of('contour2d', 'flat end mill'), P.ROLE_FLATS)
        self.assertEqual(P.role_of('contour2d', 'dovetail mill'), P.ROLE_DOVETAIL)
        self.assertEqual(P.role_of('chamfer2d', 'chamfer mill'), P.ROLE_CHAMFER)
        self.assertIsNone(P.role_of('drill', 'drill'))

    def test_classify_finds_both_sides(self):
        c = P.classify(profile_edges(self.dv, 10.0), self.dv.width, self.dv.depth)
        self.assertEqual(sorted(c['shoulder']), [-1, 1])
        self.assertEqual(sorted(c['point']), [-1, 1])
        self.assertAlmostEqual(c['shoulder'][1][1][1], self.dv.width / 2)
        self.assertAlmostEqual(c['point'][-1][1][1], -(self.dv.width / 2 + self.dv.depth))
        self.assertAlmostEqual(c['point'][1][1][2], 0.0)

    def test_chain_direction_keeps_tool_outside(self):
        s, e = (-5, 1, 0), (5, 1, 0)            # +X travel on the +Y side
        self.assertTrue(P.needs_reverse(s, e, +1))
        self.assertFalse(P.needs_reverse(e, s, +1))
        self.assertFalse(P.needs_reverse(s, e, -1))
        self.assertFalse(P.needs_reverse(s, e, +1, 'right'))

    def test_roughing_steps(self):
        # 2.5" stock, 75%: flat .3125, depth .080 -> .2325 + .050 clear < .500 tool: one pass
        self.assertEqual(P.roughing_steps(self.dv.flat, self.dv.depth, 0.5 * IN, 0.4 * IN), 1)
        # 5" stock in a V562X (dovetail capped at 78 mm): flat 24.5 mm
        big = o.size_dovetail(5.0 * IN, nm.DOVETAIL_5TH_AXIS, clamp=(0.83, 7.8))
        k = P.roughing_steps(big.flat, big.depth, 0.5 * IN, 0.4 * IN)
        reach = big.flat - big.depth + P.CLEAR_CM
        self.assertGreaterEqual((k - 1) * 0.4 * IN + 0.5 * IN, reach)
        self.assertLess((k - 2) * 0.4 * IN + 0.5 * IN, reach)
