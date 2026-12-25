import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import club


class ClubStorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_db = club.DB_NAME
        club.DB_NAME = os.path.join(self.tmp.name, "test.db")
        with sqlite3.connect(club.DB_NAME) as conn:
            club.migrate_club_db(conn.cursor())

    def tearDown(self):
        club.DB_NAME = self._old_db
        self.tmp.cleanup()

    def test_club_roles_round_trip(self):
        self.assertEqual(club.get_club_roles(1), [])
        club.set_club_roles(1, [10, 20, 30])
        club.set_club_roles(2, [99])
        self.assertEqual(club.get_club_roles(1), [10, 20, 30])
        self.assertEqual(club.get_club_roles(2), [99])
        club.set_club_roles(1, [20])
        self.assertEqual(club.get_club_roles(1), [20])
        club.set_club_roles(1, [])
        self.assertEqual(club.get_club_roles(1), [])

    def test_club_panels_round_trip(self):
        self.assertEqual(club.get_club_panels(1), [])
        club.add_club_panel(1, 100, 200)
        club.add_club_panel(1, 100, 300)
        club.add_club_panel(1, 100, 200)
        club.add_club_panel(2, 100, 400)
        self.assertEqual(club.get_club_panels(1), [(100, 200), (100, 300)])
        club.remove_club_panel(100, 200)
        self.assertEqual(club.get_club_panels(1), [(100, 300)])
        self.assertFalse(club.is_club_panels_scanned(1))
        club.mark_club_panels_scanned(1)
        self.assertTrue(club.is_club_panels_scanned(1))
        self.assertFalse(club.is_club_panels_scanned(2))

    def test_save_club_image(self):
        path = club.save_club_image(1, b"png-bytes", "club.png")
        self.assertEqual(path, os.path.join(self.tmp.name, "club_images", "1", "club.png"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"png-bytes")
        self.assertEqual(
            club.save_club_image(2, b"x", "other.png"),
            os.path.join(self.tmp.name, "club_images", "2", "other.png"),
        )


if __name__ == "__main__":
    unittest.main()
