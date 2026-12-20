"""Synthetic checks via the opt-in classroom review entry point."""
import hashlib
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

import numpy as np

from tools.bridge_video_positions import main


class TestVoices(unittest.TestCase):
    def cli(self, bad=None):
        with TemporaryDirectory() as d:
            d = Path(d)
            t = np.arange(16000)/16000
            signal = np.concatenate([np.sin(2*np.pi*f*t) for f in [110,0,203]])
            clip = d/"a.wav"
            with wave.open(str(clip), "wb") as wav:
                wav.setparams((1,2,16000,0,"NONE",""))
                wav.writeframes((signal * 10000).astype("<i2").tobytes())
            job = d/"in.json"
            row = dict(id="a", start_ms=3510, end_ms=6510,
                       sha256=hashlib.sha256(clip.read_bytes()).hexdigest())
            row.update(bad or {})
            job.write_text(json.dumps(dict(source_sha256="2"*64, clips=[row], segments=[dict(index=4,start=3510,end=6510),dict(index=5,start=6510,end=8000)])))
            with patch.object(sys, "argv", ["bridge_video_positions",str(d),"--voice-audit",str(job)]), redirect_stdout(io.StringIO()):
                main()
            return json.loads((d/"voice-candidates.json").read_text())["clips"]["a"]["windows"]

    def test_change_and_silence(self):
        rows = self.cli()
        self.assertEqual([r["candidate"] for r in rows], ["voice_1","unknown","voice_2"])
        self.assertEqual((rows[0]["start_ms"], rows[-1]["end_ms"]), (3510,6510))
        self.assertTrue(all(r["temporal_candidates"] == [4] for r in rows))
        self.assertTrue(all(a["end_ms"] == b["start_ms"] for a,b in zip(rows,rows[1:])))

    def test_mixed_not_proof_of_overlap(self):
        from tools.lesson_voice_audit import classify
        self.assertEqual(classify(np.array([100,200]*10)), "mixed_or_change")
        self.assertTrue(all(not r["actor"] and not r["role"] and r["needs_review"]
                            and r["overlap"] == "unverified" for r in self.cli()))

    def test_bad_clip(self):
        for bad in [dict(sha256="0"*64),dict(id="../a"),dict(end_ms=6511),dict(start_ms=-1)]:
            with self.assertRaises(ValueError):
                self.cli(bad)
