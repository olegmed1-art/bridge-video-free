"""Only synthetic screens. No embedded crops, user identifiers or lesson data."""
from pathlib import Path
import json
import sys
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory

import numpy as np

from tools.lesson_panel_audit import observe, transition
from tools.bridge_video_positions import main


class RejectingReader:
    def glyph(self, *args):
        return "?"


def screen():
    rgb = np.full((888,1500,3), 102, dtype=np.uint8)
    rgb[0:125,1360:1480] = 255
    for a,b,c,d in [(52,69,1446,1448),(52,60,1454,1456),(52,62,1373,1379),
                    (52,62,1382,1389),(90,92,1415,1423),(104,105,1411,1422)]:
        rgb[a:b,c:d] = 0
    rgb[700:728,861:879] = [102,120,209]
    rgb[700:718,882:910] = [102,120,209]
    rgb[703:725,860] = 255
    rgb[718,886:906] = 255
    for x,y in [(866,708),(892,703)]:
        rgb[y:y+12,x+3:x+6] = 255
        rgb[y+2:y+5,x+1:x+3] = 255
    return rgb


class Panels(TestCase):
    def read(self, rgb):
        return observe(rgb,RejectingReader())

    def test_visible(self):
        obs = self.read(screen())
        self.assertEqual(obs["ns_ew"],[1,1])
        self.assertFalse(obs["four_read"])

    def test_obscured(self):
        for box in [(704,722,865,874),(701,716,891,905),(697,735,830,934)]:
            rgb = screen()
            y,b,x,r = box
            rgb[y:b,x:r] = 0
            self.assertIsNone(self.read(rgb)["ns_ew"])

    def test_orientation(self):
        self.assertIsNone(self.read(screen()[::-1,::-1])["ns_ew"])
        rgb = screen()
        rgb[:125,1360:1480] = rgb[:125,1360:1480][:,::-1].copy()
        self.assertIsNone(self.read(rgb)["ns_ew"])

    def test_stale_panel_or_missing_zero(self):
        rgb = screen()
        rgb[698:742,881:912] = 105
        self.assertIsNone(self.read(rgb)["ns_ew"])
        self.assertEqual(transition([1,1],None),"unknown_or_reset")

    def test_mismatch(self):
        rgb = screen()
        rgb[703:725,858] = 255
        self.assertIsNone(self.read(rgb)["ns_ew"])

    def test_transition(self):
        self.assertEqual(transition([4,6],[4,5]),"rollback")
        self.assertEqual(transition([2,2],[2,1]),"rollback")
        self.assertEqual(transition([1,1],[1,1]),"duplicate_or_still")
        self.assertEqual(transition([1,1],[1,3]),"gap")
        self.assertEqual(transition([1,1],[2,1]),"one_step")

    def test_outro(self):
        rgb = np.zeros_like(screen())
        rgb[400:450,600:900] = 195
        obs = self.read(rgb)
        self.assertIsNone(obs["ns_ew"])
        self.assertIsNone(obs["final_result"])
        self.assertFalse(obs["previous"])

    def test_request_only(self):
        from PIL import Image, ImageDraw
        im = Image.fromarray(screen())
        ImageDraw.Draw(im).text((652,420),"Claim remaining tricks?",fill="white")
        obs = self.read(np.asarray(im))
        self.assertIsNone(obs["claim_accepted"])
        self.assertIsNone(obs["final_result"])

    def test_off_by_default(self):
        with patch.object(sys,"argv",["cmd","out","--lesson-review","job.json"]), \
             patch("tools.bridge_lesson_review.publish",return_value={}) as standard, \
             patch("tools.lesson_panel_audit.save_audit") as audit, patch("builtins.print"):
            main()
            standard.assert_called_once()
            audit.assert_not_called()

    def test_entry(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)
            job=p/"job.json"
            job.write_text("{}")
            with patch.object(sys,"argv",["cmd",tmp,"--lesson-review",str(job),"--panel-audit"]), \
                 patch("tools.lesson_panel_audit.audit",return_value={"status":"diagnostic_only"}), \
                 patch("builtins.print"):
                main()
                main()
            paths=list(p.glob("panels-*.json"))
            self.assertEqual(len(paths),1)
            self.assertEqual(json.loads(paths[0].read_bytes())["status"],"diagnostic_only")
