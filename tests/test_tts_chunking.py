"""Unit tests for the TTS chunker (pure text; ffmpeg paths are exercised live)."""
import importlib.util
import os
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("tts_chunking", Path(__file__).parents[1] / "plugins/vessel/tts_chunking.py")
assert spec is not None and spec.loader is not None
tc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tc)


class TestChunks(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("VESSEL_MAX_CHUNKS", None)
        os.environ.pop("VESSEL_MAX_CHUNK", None)

    def test_one_sentence_per_chunk(self):
        out = tc.chunks("First sentence here, with a clause. Second sentence follows after it. Third one ends the reply.")
        self.assertEqual(out, [
            "First sentence here, with a clause.",
            "Second sentence follows after it.",
            "Third one ends the reply.",
        ])

    def test_decimals_and_abbreviations_protected(self):
        out = tc.chunks("The disk has 163.6 gigabytes free, e.g. after the sweep. Dr. Smith signed off on the result.")
        self.assertEqual(out[0], "The disk has 163.6 gigabytes free, e.g. after the sweep.")
        self.assertEqual(out[1], "Dr. Smith signed off on the result.")

    def test_long_sentence_cut_at_clause_boundary(self):
        # Comma at ~char 120 — in the back half of the 160 window, so the cut lands there.
        long = ("This is a very long sentence that keeps going and going and going with many "
                "repeated words so that the first comma appears deliberately late here, "
                "and after that comma it continues far enough to clearly exceed the cap.")
        out = tc.chunks(long)
        self.assertGreaterEqual(len(out), 2)
        for c in out:
            self.assertLessEqual(len(c), 161)  # comma kept with the head can give cap+1 pre-strip
        self.assertTrue(out[0].endswith(","))       # punctuation stays with the head
        self.assertFalse(out[1].startswith(","))    # tail never opens with stray punctuation

    def test_long_sentence_front_half_comma_falls_back_to_space(self):
        # Comma in the FRONT half of the window is ignored; the cut is a word boundary instead.
        long = ("This long sentence has one early comma right here, then it runs on and on and on "
                "with no further punctuation at all so the chunker has to fall back to cutting on "
                "a plain word boundary somewhere near the hard cap instead.")
        out = tc.chunks(long)
        self.assertGreaterEqual(len(out), 2)
        self.assertFalse(out[0].endswith(","))
        self.assertFalse(out[1].startswith(","))

    def test_tiny_fragment_folded_forward(self):
        out = tc.chunks("Done. The full install finished without any errors at all.")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith("Done. The full install"))

    def test_tiny_fragment_folded_back(self):
        out = tc.chunks("The full install finished without any errors at all. Done.")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].endswith("Done."))

    def test_letterless_chunk_never_stands_alone(self):
        out = tc.chunks("42. The answer to everything, obviously.")
        self.assertEqual(len(out), 1)

    def test_stray_period_after_sentence_removed(self):
        out = tc.chunks("That works fine. . And this continues normally afterwards, right here.")
        for c in out:
            self.assertFalse(c.startswith("."))

    def test_max_chunks_cap(self):
        os.environ["VESSEL_MAX_CHUNKS"] = "3"
        text = " ".join(f"Sentence number {i} is right here padded out." for i in range(10))
        self.assertEqual(len(tc.chunks(text)), 3)

    def test_empty_and_whitespace(self):
        self.assertEqual(tc.chunks(""), [])
        self.assertEqual(tc.chunks("   \n  "), [])


if __name__ == "__main__":
    unittest.main()
