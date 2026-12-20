"""No footage or student data. Test the CLI and the nested play validator."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.bridge_video_positions import main


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        hands = {s: [r + suit for r in "23456789TJQKA"]
                 for s, suit in zip("NESW", "SHDC")}
        prefix = [hands[s][k] for k in range(10) for s in "ESWN"]
        self.row = dict(id="test", contract="3NT", declarer="N", axis="NS_EW",
                        hands=hands, prefix=prefix, next="E", score_ns_ew=[0, 10],
                        position_ms=80, boundary_ms=100, stop="undo")

    def cli(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "job.json"
            path.write_text(json.dumps(dict(lines=[self.row])))
            args = ["bridge_video_positions", root, "--lesson-continuation", str(path)]
            with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()):
                main()
            return json.loads((Path(root) / "continuations.json").read_text())["results"]["test"]

    def test_top_cards_switch_is_not_a_result(self):
        self.row["stop"] = "switch"
        r = self.cli()
        self.assertTrue(r["forced"])
        self.assertEqual(r["all_legal_totals"], [0])
        self.assertIsNone(r["actual_result"])

    def test_card_order_matters(self):
        h = dict(N=["AS","9S","5S"], E=["KS","8S","4S"],
                 S=["QS","7S","3S"], W=["JS","TS","6S"])
        prefix = []
        lead = 0
        for n, suit in enumerate("HHHDDDCCC"):
            high = 1 if n < 7 else 0
            pack = [r+suit for r in "3456789TJQKA"[4*(n%3):4*(n%3)+4]]
            cards = {high: pack.pop()}
            for i in range(4):
                if i != high:
                    cards[i] = pack.pop()
                h["NESW"[i]].append(cards[i])
            prefix.extend(cards[(lead+i)%4] for i in range(4))
            lead = high
        for seat, suit in zip("NESW","CHDS"):
            h[seat].append("2"+suit)
            prefix.append("2"+suit)
        self.row.update(hands=h, prefix=prefix, next="N", declarer="W", score_ns_ew=[3, 7])
        r = self.cli()
        self.assertEqual(r["all_legal_totals"], [7, 8, 9])
        self.assertEqual(r["optimal"], 8)
        self.assertFalse(r["forced"])
        self.assertIsNone(r["actual_result"])

    def test_trump_overrides_high_lead(self):
        from bridge_contracts.lesson_continuation import step
        state = ((("2S",), (), (), ()), 1, ("AH","KH","QH"))
        self.assertEqual(step(state, "2S", "S", 0)[1], 1)
        self.assertEqual(step(state, "2S", "NT", 0)[1], 0)

    def test_partial_undo(self):
        self.row["prefix"] += ["QH", "AD"]
        self.row["next"] = "W"
        r = self.cli()
        self.assertEqual(r["variation"][0]["fixed"], 2)
        self.assertEqual(r["variation"][0]["cards"][:2], ["QH", "AD"])
        self.assertEqual(r["variation"][1]["lead"], "E")

    def test_statement_never_overrides_play(self):
        self.row["statement"] = dict(line="test", total=9, source="example")
        r = self.cli()
        self.assertEqual((r["comparison"], r["optimal"]), ("differs_from_optimal", 0))
        self.assertIsNone(r["actual_result"])

    def test_missing_card(self):
        self.row["hands"]["S"].pop()
        self.assertEqual(self.cli()["status"], "unresolved")

    def test_unknown_axis(self):
        self.row["axis"] = None
        self.assertEqual(self.cli()["status"], "unresolved")

    def test_wrong_side(self):
        self.row["next"] = "S"
        self.assertEqual(self.cli()["status"], "unresolved")

    def test_solver_not_implicit(self):
        self.row["prefix"] = self.row["prefix"][:-4]
        self.row["score_ns_ew"] = [0, 9]
        self.assertEqual(self.cli()["reason"], "solver_required")
