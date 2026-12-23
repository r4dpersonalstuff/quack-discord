import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import knowledge_base as kb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWLEDGE_FILE = os.path.join(ROOT, "rds_knowledge.jsonl")


class KnowledgeBaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_db = kb.DB_NAME
        self._old_ready = kb._TABLE_READY
        kb.DB_NAME = os.path.join(self.tmp.name, "test.db")
        kb._TABLE_READY = False

    def tearDown(self):
        kb.DB_NAME = self._old_db
        kb._TABLE_READY = self._old_ready
        self.tmp.cleanup()

    def test_seed_from_file_is_idempotent(self):
        with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
            expected = sum(1 for line in f if line.strip())
        self.assertGreaterEqual(expected, 90)
        added = kb.seed_from_file(KNOWLEDGE_FILE)
        self.assertEqual(added, expected)
        self.assertEqual(kb.seed_from_file(KNOWLEDGE_FILE), 0)
        self.assertEqual(len(kb.list_materials()), expected)
        for subj in ("programming", "drawing", "animation", "sound", "vfx", "modeling", "scripting"):
            self.assertIn(subj, kb.subjects())

    def test_english_query_finds_indonesian_material_with_synonyms(self):
        kb.seed_from_file(KNOWLEDGE_FILE)
        text, score = kb.retrieve_scored("sound", "what is a sound wave", k=1)
        self.assertTrue(
            "Dasar gelombang suara" in text or "Suara dan gelombang" in text, text
        )
        self.assertGreater(score, 0)

    def test_english_question_matches_title_via_topic(self):
        kb.seed_from_file(KNOWLEDGE_FILE)
        text = kb.retrieve("vfx", "how does a particle emitter work", k=1)
        self.assertIn("[Particle emitter]", text)

    def test_title_match_ranks_above_body_match(self):
        kb.add_material("test", "Particle emitter", "Short note about sparks.")
        kb.add_material("test", "Catatan lain", "particle particle particle particle particle")
        text = kb.retrieve("test", "particle", k=1)
        self.assertIn("Particle emitter", text)

    def test_subject_filter_limits_results(self):
        kb.seed_from_file(KNOWLEDGE_FILE)
        text = kb.retrieve("drawing", "particle emitter effect", k=4)
        self.assertNotIn("[Particle emitter]", text)

    def test_general_entries_are_included_for_specific_subject(self):
        kb.seed_from_file(KNOWLEDGE_FILE)
        text = kb.retrieve("programming", "apa itu gravitasi", k=4)
        self.assertIn("gravitasi", text.lower())

    def test_stopwords_are_ignored(self):
        self.assertEqual(kb._canonical_tokens("what is the of to and"), [])
        kb.add_material("test", "Dasar menggambar", "Belajar garis dan bentuk.")
        text, score = kb.retrieve_scored("test", "what is the and of", k=1)
        self.assertEqual(score, 0.0)
        self.assertIn("Dasar menggambar", text)

    def test_strong_match_score_detects_builtin_material(self):
        kb.seed_from_file(KNOWLEDGE_FILE)
        text, score = kb.retrieve_scored(
            "general", "what is a variable in luau", k=4
        )
        self.assertIn("Variabel", text)
        self.assertGreaterEqual(score, kb.STRONG_MATCH_SCORE)

    def test_unrelated_question_is_not_a_strong_match(self):
        kb.seed_from_file(KNOWLEDGE_FILE)
        _, score = kb.retrieve_scored("general", "weather forecast in jakarta", k=4)
        self.assertLess(score, kb.STRONG_MATCH_SCORE)


if __name__ == "__main__":
    unittest.main()
