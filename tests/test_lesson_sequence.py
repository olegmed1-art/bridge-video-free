"""Synthetic, source-free fixtures that exercise the public audit entry point."""
import io
import json
from copy import deepcopy
from contextlib import redirect_stdout
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.bridge_video_positions import main


class SequenceAudit(unittest.TestCase):
    def setUp(self):
        hands = {s: [r + suit for r in "23456789TJQKA"]
                 for s,suit in zip("NESW","SHDC")}
        cards = deepcopy(hands)
        self.frames = []
        self.line = dict(context="board/attempt", hands=hands, contract="3NT",
                         declarer="N", frames=self.frames)

        def snap(center, count, prev=None):
            self.frames.append(dict(context="board/attempt", hands=deepcopy(cards),
                                    center=center, counter=[0,count], previous=prev or {},
                                    axis="NS_EW"))

        for n in range(13):
            table = {"E":cards["E"].pop(0)}
            snap(dict(table), n)
            if n == 1:
                snap(dict(table), n)
                self.frames[-1]["hands"]["S"] = cards["S"][2:]
                snap(dict(table), n)
            for s in "SWN":
                table[s] = cards[s].pop(0)
            snap(table,n)
            snap({}, n+1,table)

    def audit(self):
        for i,f in enumerate(self.frames):
            f.update(ms=i*250,hash=sha256(str(i).encode()).hexdigest())
        with TemporaryDirectory() as root:
            file = Path(root)/"job.json"
            file.write_text(json.dumps(dict(source_sha256="e"*64,revision="r",
                                            lines=[self.line])))
            with patch.object(sys,"argv",["bridge_video_positions",root,
                                          "--sequence-audit",str(file)]), redirect_stdout(io.StringIO()) as capture:
                main()
            result=json.loads(capture.getvalue())
            data=Path(result["path"]).read_bytes()
            self.assertEqual(sha256(data).hexdigest(),result["sha256"])
            return json.loads(data)["lines"]["board/attempt"]

    def test_dip_then_verified_last(self):
        r=self.audit()
        self.assertEqual(r["filtered"],[1250])
        self.assertEqual(r["status"],"verified_thirteenth")
        self.assertEqual(len(r["tricks"]),13)
        self.assertIsNone(r["actual_result"])

    def test_true_reset(self):
        self.frames[5]["hands"]["N"].append("2S")
        self.assertEqual(self.audit()["status"],"returned_card_or_conflict")

    def test_counter_reversed(self):
        self.frames[4]["counter"]=[0,0]
        self.assertEqual(self.audit()["status"],"possible_reset")

    def test_counter_unreadable(self):
        self.frames[4]["counter"]=[None,None]
        self.assertEqual(self.audit()["status"],"possible_reset")

    def test_changed_center(self):
        self.frames[4]["center"]={}
        self.assertEqual(self.audit()["status"],"possible_reset")

    def test_unfinished_dip(self):
        del self.frames[6:]
        self.assertEqual(self.audit()["status"],"unresolved_reset")

    def test_reversal_before_settlement(self):
        self.frames.insert(6,deepcopy(self.frames[5]))
        self.frames[6]["center"]={}
        self.assertEqual(self.audit()["status"],"unresolved_reset")

    def test_no_lead(self):
        del self.frames[-3]
        self.assertEqual(self.audit()["status"],"unverified_last_center")

    def test_blank_outro(self):
        self.frames[-2]["center"]={}
        self.assertEqual(len(self.audit()["tricks"]),12)

    def test_post_without_panel(self):
        self.frames[-1]["previous"]={}
        self.assertEqual(self.audit()["status"],"unverified_last_panel")

    def test_wrong_final_count(self):
        self.frames[-1]["counter"]=[1,12]
        self.assertEqual(len(self.audit()["tricks"]),12)

    def test_wrong_axis(self):
        self.frames[-1]["axis"]="EW_NS"
        self.assertEqual(len(self.audit()["tricks"]),12)

    def test_returned_final_card(self):
        self.frames[-1]["hands"]["S"]=["AD"]
        self.assertEqual(len(self.audit()["tricks"]),12)

    def test_duplicate_center(self):
        self.frames.insert(-1,deepcopy(self.frames[-2]))
        self.assertEqual(len(self.audit()["tricks"]),13)

    def test_wrong_context(self):
        self.frames[-1]["context"]="unrelated"
        with self.assertRaisesRegex(ValueError,"attempt_or_board"):
            self.audit()

    def test_same_frame_cannot_be_its_own_confirmation(self):
        self.frames[-1]["previous"]={}
        self.frames[-2]["previous"]=self.frames[-2]["center"]
        self.assertEqual(len(self.audit()["tricks"]),12)

    def test_false_review(self):
        self.frames[1]["reviewed_center"]=self.frames[1]["center"]
        with self.assertRaisesRegex(ValueError,"unbound_center_review"):
            self.audit()

    def test_no_reset_across_missing_frames(self):
        self.frames[4]["counter"]=[0,1]
        self.frames[4]["previous"]={"N":"AS"}
        self.assertEqual(self.audit()["status"],"possible_reset")
