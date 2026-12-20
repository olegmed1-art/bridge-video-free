"""Synthetic regression tests through the existing CLI. No recordings."""
from copy import deepcopy
import json
import unittest
from zipfile import ZipFile
import test_linked_lesson as synthetic
from tools.bridge_lesson_review import encode


class Graph(unittest.TestCase):
    def setUp(self):
        self.fx = f = synthetic.LessonReview()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.rows = f.rows[:1]
        f.rows[0]["plays"][0]["annotation"] = dict(player_view=dict(
            frame_ms=10, value=["2H", "3H"], basis="synthetic hand"))
        f.lines[0].update(text="Try the two, then try three again")
        self.item = dict(board=1, attempt="A", trick=1, seat="E", segment=1,
                         about_board=1, about_attempt="A", relation="advice", proposed_card="2H",
                         review=dict(before_ms=10, played_ms=20, played_card="2H",
                                     public_sequence=[], seat="E", trick=1,
                                     position_basis="visible lead", quote="Try the two",
                                     meaning_basis="lead named", visibility="visible"))

    def invoke(self, repeat=False, copies=1):
        f = self.fx
        if repeat:
            f.cuts["A_rollback"] = [50, 60]
            second = deepcopy(f.rows[0])
            second.update(attempt="B",reference_before_ms=70,lead_seen_ms=80,
                          full_ms=90,previous_panel_ms=100)
            second["plays"][0].update(card="3H",annotation={})
            f.rows.append(second)
        f.build()
        job = json.loads(f.job.read_bytes())
        if repeat:
            job["attempts"]["B"] = dict(f.meta, start_ms=70, kind="replay")
        for k in ("linked_sha256", "sequence_sha256"):
            self.item["review"].setdefault(k,job[k])
        job["decision_review"] = [self.item] * copies
        f.job.write_bytes(encode(job))
        f.invoke(False)
        with ZipFile(next(f.out.glob("*.zip"))) as z:
            self.assertIn("decision-graph.json",json.loads(z.read("manifest.json"))["files"])
            g=json.loads(z.read("decision-graph.json"))
            self.assertEqual(g,f.result["decision_graph"])
            self.assertNotIn("meaning_basis",z.read("student.md").decode())
        return g

    def edge(self, **opts):
        return self.invoke(**opts)["edges"][0]

    def test_before_and_dedup(self):
        g=self.invoke(copies=2)
        self.assertEqual(len(g["edges"]),1)
        e=g["edges"][0]
        self.assertEqual(e["action_to_speech"],"frame_and_meaning")
        self.assertTrue(e["prior_matching_advice"])
        self.assertIsNone(e["independent_choice"])
        self.assertIsNone(g["actions"][0]["decider"]["value"])
        self.assertEqual(g["actions"][1]["play_type"],"discard")
        self.assertIsNone(g["actions"][1]["before"]["player_view"]["value"])

    def test_after(self):
        self.fx.lines[0].update(start=21,end=30)
        e=self.edge()
        self.assertEqual(e["timing"],"after")
        self.assertFalse(e["prior_matching_advice"])

    def test_straddle(self):
        self.fx.lines[0].update(end=15)
        e=self.edge()
        self.assertEqual(e["timing"],"uncertain")
        self.assertFalse(e["prior_matching_advice"])

    def test_reference_to_other_board(self):
        self.item["about_board"]=2
        self.assertEqual(self.edge()["action_to_speech"],"unconfirmed")

    def test_bad_quote(self):
        self.item["review"]["quote"]="different words"
        self.assertEqual(self.edge()["action_to_speech"],"temporal_candidate")

    def test_gap_between(self):
        self.fx.sp["gaps_ms"]=[[8,10,"damaged_audio"]]
        self.assertEqual(self.edge()["action_to_speech"],"unconfirmed")

    def test_view_hidden(self):
        self.item["review"]["visibility"]="hidden"
        self.assertEqual(self.edge()["position_to_action"],"unconfirmed")

    def test_partial_and_alternative(self):
        self.item.update(relation="alternative",proposed_card="3H")
        self.item["review"]["visibility"]="partial"
        g=self.invoke()
        self.assertEqual(g["edges"][0]["visibility"],"partial")
        self.assertEqual(g["actions"][0]["actual"]["value"],"2H")
        self.assertFalse(g["edges"][0]["prior_matching_advice"])

    def test_agreement_without_scope(self):
        self.item["relation"]="agreement"
        e=self.edge()
        self.assertIsNone(e["agreement_scope"])
        self.assertEqual(e["action_to_speech"],"temporal_candidate")

    def test_no_binding(self):
        self.item["review"]["linked_sha256"]="0"*64
        self.assertEqual(self.edge()["position_to_action"],"unconfirmed")

    def test_rollback_only(self):
        self.item["replay"]=dict(board=1,attempt="B",trick=1,seat="E")
        self.assertEqual(self.edge(repeat=True)["speech_to_replay"],"unconfirmed")

    def test_explicit_replay(self):
        self.item["replay"]=dict(board=1,attempt="B",trick=1,seat="E",return_ms=[50,60],
                                 quote="try three again", meaning_basis="explicit retry",
                                 played_card="3H", played_ms=80)
        self.assertEqual(self.edge(repeat=True)["speech_to_replay"],"frame_and_meaning")

    def test_unknown_reference(self):
        self.item["trick"]=2
        g=self.invoke()
        self.assertFalse(g["edges"])
        self.assertEqual(g["rejected"][0]["level"],"unconfirmed")

    def test_gap_to_replay(self):
        self.fx.sp["gaps_ms"]=[[55,65,"damaged_audio"]]
        self.item["replay"]=dict(board=1,attempt="B",trick=1,seat="E",return_ms=[50,60],
                                 quote="try three again", meaning_basis="explicit retry",
                                 played_card="3H", played_ms=80)
        e=self.edge(repeat=True)
        self.assertEqual(e["action_to_speech"],"frame_and_meaning")
        self.assertEqual(e["speech_to_replay"],"unconfirmed")

    def test_legacy_output(self):
        f=self.fx
        f.invoke()
        with ZipFile(next(f.out.glob("*.zip"))) as z:
            self.assertNotIn("decision-graph.json",z.namelist())
            self.assertNotIn("decision_graph",f.result)
            self.assertEqual(f.result["version"],"0.4.0")
            self.assertFalse(f.result["canonical_promotion_allowed"])

    def test_scoped_agreement(self):
        self.item.update(relation="agreement")
        self.item["review"]["pair_scope"]="synthetic pair, NT only"
        g=self.invoke()
        self.assertEqual(g["edges"][0]["agreement_scope"],"synthetic pair, NT only")
        self.assertIsNone(g["actions"][0]["vulnerability"])
        self.assertIsNone(g["actions"][0]["scoring_format"])
        self.assertIsNone(g["actions"][0]["score"]["value"])
        self.assertIsNotNone(g["actions"][0]["possible_range"]["value"])
