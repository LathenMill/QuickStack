import unittest
from qs.names import safe_file_name as f


class SafeName(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(f('Bracket 123-4'), 'Bracket 123-4')
        self.assertEqual(f('a/b:c*d?"e<f>g|h'), 'a_b_c_d__e_f_g_h')
        self.assertEqual(f('Part.  '), 'Part')
        self.assertEqual(f('line1\nline2\t'), 'line1 line2')
        self.assertEqual(f(''), 'QuickStack Job')
        self.assertEqual(f(None), 'QuickStack Job')
        self.assertEqual(f('...'), 'QuickStack Job')
        self.assertEqual(f('CON'), '_CON')
        self.assertEqual(len(f('x' * 300)), 80)


if __name__ == '__main__':
    unittest.main()
