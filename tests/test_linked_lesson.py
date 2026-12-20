"""Synthetic public fixtures. No account, model, network or media files needed."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from bridge_contracts.lesson_play import bounds, validate_auction_prefix
from tools.bridge_lesson_review import clock, digest, encode
from tools.bridge_video_positions import main


class LessonReview(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.out=self.root/"out"
        self.job=self.root/"job.json"
        self.source=dict(id="synthetic",sha="c"*64,rev="r1",size=100)
        self.lines=[dict(index=1,start=1,end=8,text="example")]
        self.ref=lambda n:[n,"e"*64]
        # Independent expected line: one suit per seat. East wins every
        # trick in NT, every player discards from their only suit.
        hands={s:[v+k for v in "23456789TJQKA"] for s,k in zip("NESW","SHDC")}
        self.page=dict(board=1,start_frame=self.ref(0),last_frame=self.ref(800),
            auction_frames=[self.ref(9),self.ref(10)],position=dict(hands=hands,frames=[self.ref(0)]),
            dealer="N",auction=validate_auction_prefix(["3NT","PASS","PASS","PASS"],dealer="N"),
            lead=dict(seat="E",observed_play="2H"),possible_resets=[],table_snapshots=[])
        self.sp=dict(source=self.source,audio="d"*64,review=[],segments=self.lines)
        self.rows=[]
        for i,v in enumerate("23456789TJQKA"):
            t=20+i*30
            plays=[dict(seat=s,card=v+k,absent_in_sample=True) for s,k in zip("ESWN","HDCS")]
            self.rows.append(dict(attempt="A",trick=i+1,winner="E",ns_ew=[0,i+1],plays=plays,
                reference_before_ms=t-10,lead_seen_ms=t,full_ms=t+10,previous_panel_ms=t+20))
        self.times=list(range(0,801,10))
        self.meta=dict(board=1,kind="first",basis="synthetic control",counter_axis="NS_EW",
                       continuous_checked=True)
        self.cuts={}

    def build(self):
        base=self.root/"b.zip"
        seq=self.root/"s.zip"
        evidence={str(t):["e"*64,"test"] for t in self.times+[9]}
        b={"boards.json":encode(dict(source=self.source,pages=[self.page],version=1)),
           "speech-index.json":encode(self.sp),"evidence.json":encode(evidence)}
        b["manifest.json"]=encode({k:digest(v) for k,v in b.items()})
        with ZipFile(base,"w") as z:
            for k,v in b.items():
                z.writestr(k,v)
        contents={f"table/{t}.jpg":str(t).encode() for t in self.times}
        frames={str(t):dict(file=f"table/{t}.jpg",sha256=digest(str(t).encode()),pts=clock(t))
                for t in self.times}
        pin=digest(base.read_bytes())
        contents["sequence.json"]=encode(dict(observations=self.rows,source=self.source,
            drive_version=1,package_sha256=pin,speech_sha256=self.sp["audio"],
            frames=frames,boundaries_ms=self.cuts))
        contents["checksums.sha256"]="".join(digest(v)+"  "+k+"\n"
                                              for k,v in contents.items()).encode()
        with ZipFile(seq,"w") as z:
            for k,v in contents.items():
                z.writestr(k,v)
        self.meta["panel_review"]=digest(seq.read_bytes())
        self.job.write_bytes(encode(dict(linked=str(base),sequence=str(seq),linked_sha256=pin,
            sequence_sha256=self.meta["panel_review"],version=1,source=self.source,
            attempts={"A":self.meta})))

    def invoke(self,build=True):
        if build:
            self.build()
        with patch.object(sys,"argv",["bridge_video_positions",str(self.out),
                                      "--lesson-review",str(self.job)]),patch("builtins.print"):
            main()
        path=max(self.out.glob("*.zip"),key=lambda p:p.stat().st_mtime_ns)
        with ZipFile(path) as z:
            self.speech=z.read("speech.txt").decode()
            self.assertNotIn("remaining",z.read("student.md").decode())
            self.result=json.loads(z.read("school.json"))
        return self.result["boards"][0]["attempts"][0]

    def test_full(self):
        a=self.invoke()
        self.assertTrue(a["continuous"])
        self.assertEqual(a["actual_tricks"]["value"],0)
        self.assertEqual(a["last_counter"],[0,13])
        self.assertFalse(self.result["audio_coverage_verified"])
        self.assertEqual(self.result["status"],"linked_review_ready")

    def test_unknown_counter(self):
        self.meta["counter_axis"]=None
        self.assertIsNone(self.invoke()["possible_declarer_tricks"]["value"])

    def test_bounds(self):
        v=bounds("3NT","N",[4,6],True,"NS_EW")["value"]
        self.assertEqual((v["min"],v["max"],v["impossible"]),(4,7,True))
        self.assertIsNone(bounds("3NT","N",[4,6],False,"NS_EW")["value"])

    def test_rollback(self):
        self.cuts["A_rollback"]=[200,210]
        a=self.invoke()
        self.assertFalse(a["continuous"])
        self.assertIsNone(a["actual_tricks"]["value"])

    def test_missing_rank(self):
        self.rows[1]["plays"][0]["card"]="?H"
        a=self.invoke()
        self.assertEqual(a["issues"][0]["reason"],"ambiguous_card")
        self.assertEqual(len(a["actions"]),1)

    def test_unique_last(self):
        self.rows[-1]["plays"][0]["card"]="?H"
        a=self.invoke()
        self.assertEqual(a["actions"][-1]["plays"][0]["played"]["status"],"unique_legal")

    def test_repeat_illegal(self):
        self.rows[1]["plays"][0]["card"]="2H"
        self.assertEqual(len(self.invoke()["actions"]),1)

    def test_duplicate(self):
        self.rows.insert(0,self.rows[0])
        self.assertEqual(len(self.invoke()["actions"]),13)

    def test_bad_counter(self):
        self.rows[4]["ns_ew"]=[1,4]
        self.assertIsNone(self.invoke()["possible_declarer_tricks"]["value"])

    def test_gap(self):
        self.lines[0]["unintelligible"]=True
        self.invoke()
        self.assertIn("речь не разобрана",self.speech)
        self.assertEqual(self.result["speech_status"],"review")

    def test_claim(self):
        self.rows=self.rows[:7]
        self.meta["claim"]=dict(board=1,attempt="A",accepted=True,accepted_ms=300,
            scoreboard_ms=310,ns_ew=[0,13],display="final_scoreboard")
        self.assertEqual(self.invoke()["actual_tricks"]["status"],"accepted_claim")

    def test_outro(self):
        self.rows=self.rows[:7]
        self.meta["claim"]=dict(board=1,attempt="A",accepted=True,accepted_ms=300,
            scoreboard_ms=310,ns_ew=[0,13],display="outro")
        self.assertIsNone(self.invoke()["actual_tricks"]["value"])

    def test_no_scoreboard(self):
        self.rows=self.rows[:7]
        self.meta["claim"]=dict(accepted=True,accepted_ms=300)
        self.assertFalse(self.invoke()["continuous"])

    def test_decision(self):
        self.rows[0]["plays"][0]["annotation"]=dict(advice=dict(
            segment=1,value="example",speaker="teacher",speaker_basis="test annotation"))
        d=self.invoke()["actions"][0]["plays"][0]["attribution"]
        self.assertEqual(d["advice"]["value"]["timing"],"before")
        self.assertIsNone(d["decider"]["value"])

    def test_restart(self):
        with patch("tools.bridge_lesson_review.render",side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.invoke()
        self.assertFalse(list(self.out.glob("*.zip")))
        with patch("tools.bridge_lesson_review.assemble",side_effect=AssertionError):
            self.invoke(False)
            self.invoke(False)
        self.assertEqual(len(list(self.out.glob("*.zip"))),1)

    def test_pin(self):
        self.build()
        (self.root/"s.zip").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"input_sha256"):
            self.invoke(False)

    def test_no_counter_recognition_without_review(self):
        self.build()
        data=json.loads(self.job.read_bytes())
        data["attempts"]["A"].pop("panel_review")
        self.job.write_bytes(encode(data))
        self.assertEqual(self.invoke(False)["issues"][0]["reason"],"unverified_panel")

    def test_missing_speech_never_auto_promotes(self):
        self.sp["segments"]=[]
        self.invoke()
        self.assertFalse(self.result["production_ready"])
        self.assertFalse(self.result["audio_coverage_verified"])

    def test_mixed_claim(self):
        self.rows=self.rows[:7]
        self.meta["claim"]=dict(board=1,attempt="B",accepted=True,accepted_ms=300,
            scoreboard_ms=310,ns_ew=[0,13],display="final_scoreboard")
        self.assertIsNone(self.invoke()["actual_tricks"]["value"])

    def test_conflicting_read(self):
        self.rows[1]["plays"][0].update(center_match=True,center_reader=["4H"])
        a=self.invoke()
        self.assertEqual(a["issues"][0]["reason"],"reader_conflict")

    def test_gap_blocks_retry(self):
        from tools.bridge_lesson_review import retry_local
        with self.assertRaisesRegex(ValueError,"not_retryable"):
            retry_local(self.source,{"task":0},[{"retry_window_ms":None}])

    def test_resume_collision(self):
        self.invoke()
        path=next(self.out.glob("*.zip"))
        path.write_bytes(b"other")
        from zipfile import BadZipFile
        with self.assertRaises(BadZipFile):
            self.invoke(False)
        self.assertEqual(path.read_bytes(),b"other")

    def test_attempt_unknown(self):
        self.meta["kind"]="unknown"
        a=self.invoke()
        self.assertIsNone(a["possible_declarer_tricks"]["value"])
        self.assertIsNone(a["actual_tricks"]["value"])

    def test_disappearing_table_is_not_a_claim(self):
        self.rows=self.rows[:3]
        self.page["table_snapshots"]=[dict(first=self.ref(20),last=self.ref(30),
            table=[["E","2H"],["S","2D"]]),dict(first=self.ref(40),last=self.ref(50),
            table=[["E","2H"]])]
        self.invoke()
        b=self.result["boards"][0]
        self.assertEqual(b["candidates"][-1]["status"],"possible_undo_or_occlusion")
        self.assertEqual(b["status"],"partial_visual")

    def test_unbound_comment(self):
        self.build()
        j=json.loads(self.job.read_bytes())
        j["links"]=[dict(board=1,attempt="other",segment=1)]
        self.job.write_bytes(encode(j))
        self.invoke(False)
        self.assertEqual(self.result["issues"][0]["reason"],"unbound_comment")

    def test_legal_independent_trump_and_ownership(self):
        from bridge_contracts.lesson_play import replay
        hands=self.page["position"]["hands"]
        cards=["2H","2D","2C","2S"]
        # Only North holds any spades. Only East holds hearts.
        self.assertEqual(replay(hands,"3S","N",cards)["played"][-1]["trick_winner_name"],"N")
        with self.assertRaises(ValueError):
            replay(hands,"3S","N",cards+["3H"])

    def test_no_hidden_hand_inference(self):
        self.page["position"]["derived"]={"seat":"N"}
        self.build()
        with patch.object(sys,"argv",["bridge_video_positions",str(self.out),
                                      "--lesson-review",str(self.job)]),patch("builtins.print"):
            main()
        with ZipFile(next(self.out.glob("*.zip"))) as z:
            b=json.loads(z.read("school.json"))["boards"][0]
            self.assertEqual(b["issues"],["derived_input_needs_visual_confirmation"])
            self.assertEqual(b["attempts"],[])
