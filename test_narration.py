import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

from core import run
from narration import evaluate_speech_intervals as score


class TimingTests(unittest.TestCase):
    def test_example(self):
        result = run(json.loads(Path("narration-example.json").read_text(encoding="utf-8")))
        self.assertTrue(result["passed"])
        self.assertEqual(result["speech_seconds"], 3)
        self.assertEqual(result["chars_per_voiced_second"], 4)
        self.assertEqual(result["max_internal_pause_s"], .6)
        self.assertNotIn("text", result)

    def test_old_false_positives(self):
        for bad in ([[0, 3], [2, 4]], [[-1, 3.9]], [[0, 4.3]]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                score(4, bad, "x" * 20)

    def test_malformed(self):
        for bad in ([[1, 1]], [[2, 1]], [[3, 4], [0, 2]], [[0, True]], [[0, "1"]],
                    [[0, float("nan")]], [[0, float("inf")]], [None], [[1]], None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                score(4, bad, "demo")
        for bad in (float("inf"), 0, -1, True, "4", 10**500):
            with self.assertRaises(ValueError):
                score(bad, [], "demo")

    def test_touching_and_thresholds(self):
        self.assertTrue(score(3, [[0, 1], [1, 3]], "x" * 6)["passed"])
        self.assertTrue(score(3, [[0, 1], [2, 3]], "x" * 12)["passed"])
        self.assertTrue(score(3, [[0, 1], [2, 3]], "x" * 13, max_rate=7)["passed"])

    def test_pauses_and_rate(self):
        r = score(4, [[.1, 1.1], [2.2, 3.2]], "字" * 16)
        self.assertEqual(r["issues"], ["too_fast", "long_pause"])
        self.assertEqual(r["long_pauses"], [[1.1, 2.2]])
        self.assertEqual(score(6, [[2, 4]], "字")["issues"], ["too_slow", "late_start", "early_end"])
        self.assertIn("no_speech", score(4, [], "demo")["issues"])
        self.assertIn("empty_transcript", score(4, [[0, 4]], "…")["issues"])

    def test_cli_and_rejection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.json"
            for spans, expected in [([[0, 3], [2, 4]], 2), ([[-1, 3.9]], 2),
                                    ([[0, 4.3]], 2), ([[0, 4]], 0)]:
                path.write_text(json.dumps(dict(action="narration", text="x"*16,
                                                duration=4, intervals=spans)))
                r = subprocess.run([sys.executable, "-B", "cli.py", path],
                                   capture_output=True, timeout=15)
                self.assertEqual(r.returncode, expected)
                if expected == 0:
                    self.assertTrue(json.loads(r.stdout)["passed"])

    def test_invalid_options(self):
        for item in [dict(input="https://example.invalid/clip.wav"),
                     dict(limits={"min_rate": 10}), dict(limits={"max_pauses": 4}),
                     dict(threshold=.1), dict(limits=[]), dict(limits={"max_pause": -1})]:
            with self.assertRaises(ValueError):
                run(dict(action="narration", duration=2, intervals=[[0, 2]], text="demo", **item))
        with self.assertRaises(ValueError):
            run(dict(action="narration", input="https://example.invalid/clip.wav", text="test"))

    def test_local_wav(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.wav"
            def check():
                return run({"action": "narration", "input": str(path), "text": "test"})
            for rate, level in [(16000, 0), (16000, 8192), (8000, 0)]:
                with wave.open(str(path), "wb") as w:
                    w.setparams((1, 2, rate, 0, "NONE", ""))
                    w.writeframes(level.to_bytes(2, "little") * rate)
                if rate == 8000:
                    with self.assertRaises(ValueError):
                        check()
                else:
                    self.assertEqual(check()["passed"], level > 0)
            path.write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                check()
