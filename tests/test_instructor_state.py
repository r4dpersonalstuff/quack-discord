import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import instructor as ins


class InstructorStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = (
            ins._STATE_FILE, ins._LEGACY_STATE_FILE, ins._SUMMARY_FILE,
            dict(ins._sessions), ins._state_loaded,
        )
        ins._STATE_FILE = os.path.join(self.tmp.name, "instructor_state.json")
        ins._LEGACY_STATE_FILE = os.path.join(self.tmp.name, "data", "instructor_state.json")
        ins._SUMMARY_FILE = os.path.join(self.tmp.name, "instructor_summaries.jsonl")
        ins._sessions.clear()
        ins._state_loaded = False

    def tearDown(self):
        (ins._STATE_FILE, ins._LEGACY_STATE_FILE, ins._SUMMARY_FILE,
         old_sessions, ins._state_loaded) = self._old
        ins._sessions.clear()
        ins._sessions.update(old_sessions)
        self.tmp.cleanup()

    def test_legacy_state_is_migrated_beside_database(self):
        os.makedirs(os.path.dirname(ins._LEGACY_STATE_FILE))
        with open(ins._LEGACY_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"123": {"mode": "teaching", "subject": "sound", "history": [["user", "hi"]]}}, f)
        ins._load_saved_state()
        self.assertIn(123, ins._sessions)
        self.assertEqual(ins._sessions[123]["subject"], "sound")
        self.assertTrue(os.path.exists(ins._STATE_FILE))

    def test_save_summary_appends_entry(self):
        ins._sessions[42] = {"subject": "drawing", "lesson_title": "Garis"}
        ins.save_summary(42, "Hari ini belajar garis.")
        ins.save_summary(42, "Ringkasan kedua.")
        with open(ins._SUMMARY_FILE, "r", encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["subject"], "drawing")
        self.assertEqual(rows[0]["summary"], "Hari ini belajar garis.")


if __name__ == "__main__":
    unittest.main()
