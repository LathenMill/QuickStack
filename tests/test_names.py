import unittest

from qs import names as nm


class NameTests(unittest.TestCase):
    def test_receivers_and_studs(self):
        keys = ['FM_PlateMount', 'FM_WCS', 'FM_ZP_Center_96', 'FM_ZP_A_52', 'FM_ZP_a_96',
                'Body:FM_ZP_Center_52']
        self.assertEqual(nm.plate_receivers(keys), {'Center': ['52', '96'], 'A': ['52'], 'a': ['96']})
        self.assertEqual(nm.studs(['FM_ZP_96', 'Sub:FM_ZP_52', 'FM_ZP_Center_96']), ['52', '96'])

    def test_seats(self):
        keys = ['FM_JawSeat_A1', 'FM_JawSeat_A2', 'fm_jawseat_b_1', 'FM_JawSeat_B2']
        self.assertEqual(nm.jaw_seats(keys), {'A': [1, 2], 'B': [1, 2]})

    def test_find_prefers_top_level(self):
        self.assertEqual(nm.find(['Sub:FM_Grip', 'FM_Grip'], 'fm_grip'), 'FM_Grip')
        self.assertIsNone(nm.find(['FM_Grip'], 'FM_Bolt'))

    def test_grip_names(self):
        self.assertEqual(nm.grip_name(), 'FM_Grip')
        self.assertEqual(nm.grip_name(True, nm.SEAT_STEP2), 'FM_GripRev2')
        with self.assertRaises(ValueError):
            nm.grip_name(False, nm.SEAT_BASE_TOP)

    def test_jaw_options(self):
        keys = ['FM_Bolt', 'FM_Grip', 'FM_Grip2', 'FM_GripRev']
        self.assertEqual(nm.jaw_seat_options(keys), [nm.SEAT_STEP, nm.SEAT_STEP2])
        self.assertTrue(nm.is_reversible(keys))

    def test_jaw_angles_and_counts(self):
        self.assertEqual(nm.jaw_angles(3), [0.0, 120.0, 240.0])
        self.assertEqual(nm.parse_jaw_counts('6, 3 3'), [3, 6])
        with self.assertRaises(ValueError):
            nm.parse_jaw_counts('1')

    def test_suggest_kind(self):
        self.assertEqual(nm.suggest_kind(['FM_PlateMount']), nm.PLATE)
        self.assertEqual(nm.suggest_kind(['FM_Bolt', 'FM_Grip']), nm.HARD_JAW)
        self.assertEqual(nm.suggest_kind(['FM_Center', 'FM_JawSeat_A1']), nm.CHUCK)
        self.assertEqual(nm.suggest_kind(['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2']), nm.VISE)
        self.assertEqual(nm.suggest_kind(['FM_Mount']), nm.FIXTURE)

    def test_validate(self):
        self.assertEqual(nm.validate(nm.VISE, ['FM_Center', 'FM_JawSeat_A1', 'FM_JawSeat_A2']), [])
        self.assertTrue(nm.validate(nm.VISE, ['FM_Center', 'FM_JawSeat_A1']))
        self.assertTrue(nm.validate(nm.PLATE, ['FM_PlateMount', 'FM_WCS']))
        self.assertEqual(nm.validate(nm.HARD_JAW, ['FM_Bolt', 'Sub:FM_Grip']), [])


if __name__ == '__main__':
    unittest.main()


class ChildOriginTests(unittest.TestCase):
    def test_child_only(self):
        from qs import names as nm
        keys = ['FM_Center', 'Jaw:FM_Bolt', 'Jaw:FM_Center', 'Body:Other']
        self.assertEqual(nm.child_only(keys), ['Jaw:FM_Bolt'])
        self.assertEqual(nm.child_only(['FM_Bolt', 'FM_Grip']), [])
