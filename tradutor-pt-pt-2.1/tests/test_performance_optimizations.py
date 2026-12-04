"""Offline regression tests for the 2.1 batch workflow; no translation model is used."""
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path


class FakeMCP:
    def __init__(self, name):
        self.name = name

    def tool(self):
        return lambda function: function

    def run(self):
        pass


mcp_pkg = types.ModuleType("mcp")
server_pkg = types.ModuleType("mcp.server")
fast_pkg = types.ModuleType("mcp.server.fastmcp")
fast_pkg.FastMCP = FakeMCP
sys.modules.update(
    {
        "mcp": mcp_pkg,
        "mcp.server": server_pkg,
        "mcp.server.fastmcp": fast_pkg,
    }
)


class TranslationWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.import_root = tempfile.TemporaryDirectory()
        os.environ["TRANSLATOR_WORKSPACE"] = cls.import_root.name
        source = Path(__file__).parents[1] / "server" / "server.py"
        spec = importlib.util.spec_from_file_location("translator_server_21", source)
        cls.server = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.server
        spec.loader.exec_module(cls.server)

    @classmethod
    def tearDownClass(cls):
        cls.import_root.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.server.ROOT = self.root
        self.server.DB = self.root / "translator_jobs.sqlite3"
        self.source = self.root / "sample.docx"
        from docx import Document

        document = Document()
        document.add_paragraph("First source paragraph.")
        document.add_paragraph("Second source paragraph.")
        document.add_paragraph("Third source paragraph.")
        document.save(self.source)
        self.job_id = self.server.create_translation_job(str(self.source))["job_id"]

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def translations(batch, prefix="PT-PT: "):
        return [
            {
                "segment_id": segment["segment_id"],
                "translated_text": prefix + segment["source_text"],
            }
            for segment in batch["segments"]
        ]

    def test_combined_save_returns_next_batch(self):
        first = self.server.get_translation_batch(self.job_id, batch_size=1)
        result = self.server.save_and_get_next_batch(
            self.job_id, self.translations(first), batch_size=1
        )
        self.assertEqual(result["saved_in_call"], 1)
        self.assertEqual(result["translated_segments"], 1)
        self.assertEqual(result["next_batch"]["batch_count"], 1)
        self.assertEqual(result["next_batch"]["segments"][0]["ordinal"], 1)

    def test_same_translation_can_be_replayed_without_advancing_twice(self):
        batch = self.server.get_translation_batch(self.job_id, batch_size=1)
        translations = self.translations(batch)
        first = self.server.save_translation_batch(self.job_id, translations)
        replay = self.server.save_translation_batch(self.job_id, translations)
        self.assertEqual(first["saved_in_call"], 1)
        self.assertEqual(replay["saved_in_call"], 0)
        self.assertEqual(replay["translated_segments"], 1)

    def test_conflicting_replay_is_rejected_without_overwriting(self):
        batch = self.server.get_translation_batch(self.job_id, batch_size=1)
        original = self.translations(batch)
        self.server.save_translation_batch(self.job_id, original)
        conflicting = self.translations(batch, prefix="Different: ")
        with self.assertRaises(ValueError):
            self.server.save_translation_batch(self.job_id, conflicting)
        status = self.server.get_job_status(self.job_id)
        self.assertEqual(status["translated_segments"], 1)
        self.assertEqual(status["pending_segments"], 2)

    def test_invalid_item_rolls_back_the_whole_batch(self):
        batch = self.server.get_translation_batch(self.job_id, batch_size=2)
        translations = self.translations(batch)
        translations.append(
            {"segment_id": "not-a-segment", "translated_text": "Invalid"}
        )
        with self.assertRaises(ValueError):
            self.server.save_translation_batch(self.job_id, translations)
        status = self.server.get_job_status(self.job_id)
        self.assertEqual(status["translated_segments"], 0)
        self.assertEqual(status["pending_segments"], 3)

    def test_duplicate_segment_in_one_request_is_rejected(self):
        batch = self.server.get_translation_batch(self.job_id, batch_size=1)
        translations = self.translations(batch)
        translations.append(dict(translations[0]))
        with self.assertRaises(ValueError):
            self.server.save_translation_batch(self.job_id, translations)
        self.assertEqual(self.server.get_job_status(self.job_id)["translated_segments"], 0)

    def test_combined_call_rejects_empty_or_invalid_batch_size_before_saving(self):
        batch = self.server.get_translation_batch(self.job_id, batch_size=1)
        translations = self.translations(batch)
        with self.assertRaises(ValueError):
            self.server.save_and_get_next_batch(
                self.job_id, translations, batch_size=101
            )
        self.assertEqual(self.server.get_job_status(self.job_id)["translated_segments"], 0)
        with self.assertRaises(ValueError):
            self.server.save_and_get_next_batch(self.job_id, [], batch_size=1)


if __name__ == "__main__":
    unittest.main()