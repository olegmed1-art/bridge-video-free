"""Independent counterfactual continuations. No writes to the observation stream."""
import ctypes as ct
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from bridge_contracts.lesson_play import SEATS, check, replay

RANK = "--23456789TJQKA"
SUIT = "SHDC"
DDS_SHA = "d75117387f719d565b974248eec812dbf0de75ff97f44048fafe2adf42048782"


def legal(state):
    hands, lead, table = state
    hand = hands[(lead + len(table)) % 4]
    return [c for c in hand if table and c[1] == table[0][1]] or list(hand)


def step(state, card, trump, side):
    hands, lead, table = state
    turn = (lead + len(table)) % 4
    check(card in legal(state), "illegal_move")
    left = list(hands)
    left[turn] = tuple(c for c in left[turn] if c != card)
    table += (card,)
    if len(table) != 4:
        return (tuple(left), lead, table), 0
    i = max(range(4), key=lambda j: (table[j][1] == trump, table[j][1] == table[0][1],
                                     RANK.index(table[j][0])))
    win = (lead + i) % 4
    return (tuple(left), win, ()), int(win % 2 == side)


def exhaustive(trump, side):
    @lru_cache(None)
    def solve(state):
        if not any(state[0]):
            return (0,), 0
        opt = max if (state[1] + len(state[2])) % 2 == side else min
        choices = scores(state)
        return tuple(sorted({s for outcomes, _ in choices.values() for s in outcomes})), opt(
            v for _, v in choices.values())

    def scores(state):
        result = {}
        for card in legal(state):
            child, gain = step(state, card, trump, side)
            possible, best = solve(child)
            result[card] = (tuple(gain + x for x in possible), best + gain)
        return result

    return scores


class Deal(ct.Structure):
    _fields_ = [("trump", ct.c_int), ("first", ct.c_int), ("suit", ct.c_int * 3),
                ("rank", ct.c_int * 3), ("hand", (ct.c_uint * 4) * 4)]


class Future(ct.Structure):
    _fields_ = [("nodes", ct.c_int), ("cards", ct.c_int)] + [
        (k, ct.c_int * 13) for k in ("suit", "rank", "equals", "score")]


def pinned_solver(path):
    """Optional, explicit offline Linux DDS. Never accept a library from the job."""
    libpath = Path(path).resolve(strict=True)
    check(hashlib.sha256(libpath.read_bytes()).hexdigest() == DDS_SHA, "solver_identity")
    dll = ct.CDLL(str(libpath))
    dll.SetMaxThreads(1)

    def scores(state, trump, side):
        hands, lead, table = state
        left = max(map(len, hands))
        deal, future = Deal(), Future()
        deal.trump, deal.first = (4 if trump == "NT" else SUIT.index(trump)), lead
        for i, c in enumerate(table):
            deal.suit[i], deal.rank[i] = SUIT.index(c[1]), RANK.index(c[0])
        for i, hand in enumerate(hands):
            for c in hand:
                deal.hand[i][SUIT.index(c[1])] |= 1 << RANK.index(c[0])
        check(dll.SolveBoard(deal, -1, 3, 1, ct.byref(future), 0) == 1, "dds_failed")
        result = {}
        for i in range(future.cards):
            value = future.score[i]
            check(0 <= value <= left, "dds_score")
            for r in range(2, 15):
                if r == future.rank[i] or future.equals[i] & (1 << r):
                    c = RANK[r] + SUIT[future.suit[i]]
                    result[c] = value if (lead + len(table)) % 2 == side else left - value
        check(set(result) == set(legal(state)), "dds_move_coverage")
        return result
    return scores


def analyse(row, solver=None):
    contract, decl = row["contract"], row["declarer"]
    check(re.fullmatch(r"[1-7](?:NT|[SHDC])X{0,2}", contract) and decl in tuple(SEATS), "contract")
    check(row["stop"] in {"undo", "switch", "cut", "unknown", "accepted"}, "boundary")
    check(0 <= row["position_ms"] <= row["boundary_ms"], "timeline")
    side = SEATS.index(decl) % 2
    trump = contract[1:].rstrip("X")
    cards = row["prefix"]
    check(0 < len(cards) < 52 and row["axis"] == "NS_EW", "unverified_axis_or_prefix")
    before = replay(row["hands"], contract, decl, cards)
    check(before["legal"] and before["cards_played"] == len(cards), "history")
    won = before["declarer_tricks"]
    check([won, before["defense_tricks"]] == row["score_ns_ew"][::1 if side == 0 else -1], "score")
    hands = [sorted(row["hands"][seat]) for seat in SEATS]
    for play in before["played"]:
        hands[play["seat"]].remove(play["card"][::-1])
    snap = before["snapshots"][-1]
    partial = tuple(c["card"][::-1] for c in snap["current_trick"])
    state = (tuple(map(tuple, hands)), snap["trick_leader"], partial)
    check(SEATS[before["next_seat"]] == row["next"], "turn")
    result = dict(status="unresolved", actual_result=None, left=dict(zip(SEATS, hands)),
                  lead=SEATS[state[1]], partial=partial, next=row["next"], declarer_won=won,
                  position=snap["position_id"], comparison="no_numeric_statement")
    if max(map(len, hands)) > 3 and not solver:
        return dict(result, reason="solver_required")
    search = exhaustive(trump, side)
    sequence, tricks = [], []
    expected = None
    while any(state[0]):
        n = max(map(len, state[0]))
        dd = solver(state, trump, side) if solver and n > 1 else None
        if n <= 3:
            choices = search(state)
            values = {c: v for c, (_, v) in choices.items()}
            check(dd is None or values == dd, "solver_disagrees")
            if not sequence:
                result["all_legal_totals"] = sorted({won + a for xs, _ in choices.values() for a in xs})
        else:
            values = dd
        turn = (state[1] + len(state[2])) % 4
        best = (max if turn % 2 == side else min)(values.values())
        if not sequence:
            result["first_move_totals_optimal_after"] = {c: won + s for c, s in values.items()}
            expected = won + best
        check(expected == won + best, "inconsistent_variation")
        move = min((c for c, v in values.items() if v == best),
                   key=lambda c: (RANK.index(c[0]) * (1 if state[2] else -1), c[1]))
        sequence.append(move)
        new, gain = step(state, move, trump, side)
        if not new[2]:
            tricks.append(dict(lead=SEATS[state[1]], cards=state[2] + (move,),
                               fixed=len(partial) if not tricks else 0, winner=SEATS[new[1]]))
        won += gain
        state = new
    after = replay(row["hands"], contract, decl, cards + sequence)
    check(after["completed_tricks"] == 13 and after["declarer_tricks"] == expected == won
          and [x["trick_winner_name"] for x in after["played"][len(cards):]
               if "trick_winner_name" in x] == [t["winner"] for t in tricks], "replay_failed")
    speech = row.get("statement")
    if speech is not None:
        check(speech["line"] == row["id"] and speech["source"] and
              type(speech["total"]) is int and 0 <= speech["total"] <= 13, "speech_scope")
        result["comparison"] = ("agrees_with_optimal" if speech["total"] == expected
                                else "differs_from_optimal")
    return dict(result, status="hypothesis_only", optimal=expected, variation=tricks,
                forced=result.get("all_legal_totals") == [expected] if "all_legal_totals" in result else None)


def run(job, out, library=None):
    data = job.read_bytes()
    rows = json.loads(data)["lines"]
    solver = pinned_solver(library) if library else None
    results = {}
    for row in rows:
        key = row["id"]
        check(key and key not in results, "duplicate_line")
        try:
            results[key] = analyse(row, solver)
        except (KeyError, TypeError, IndexError, ValueError, AttributeError) as exc:
            results[key] = dict(status="unresolved", actual_result=None, reason=str(exc))
    payload = dict(version="0.4.4", input_sha256=hashlib.sha256(data).hexdigest(),
                   dds_sha256=DDS_SHA if solver else None, results=results)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "continuations.json").open("x", encoding="utf-8") as f:
        json.dump(payload, f, sort_keys=True, ensure_ascii=False, indent=2)
    return dict(lines=len(results), unresolved=sum(x["status"] == "unresolved" for x in results.values()))
