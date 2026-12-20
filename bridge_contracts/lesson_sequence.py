"""Offline review of source-bound table samples, before the lesson adapter."""
from hashlib import sha256
from pathlib import Path
import json
import re

from bridge_contracts.lesson_play import SEATS, check, pbn, replay

VERSION = "0.4.3"


def seen(frame):
    return {s: {v for v in frame["hands"][s] if "?" not in v} for s in SEATS}


def agrees(pair, score):
    return len(pair) == 2 and any(k is not None for k in pair) and all(
        k is None or (type(k) is int and k == v) for k, v in zip(pair, score))


def dropout(history, remaining, score, leader):
    """Allow a bounded OCR dip, never the return of an already played card."""
    end = history[-1]
    center = end["center"]
    if not 0 < len(center) < 4:
        return False
    first = SEATS.index(leader)
    if set(center) != set((SEATS * 2)[first:first + len(center)]):
        return False
    if any(c not in remaining[s] for s, c in center.items()):
        return False
    if sum(len(remaining[s] - seen(end)[s]) for s in SEATS) > len(center)+1:
        return False
    stable = 0
    for f in reversed(history):
        if end["ms"] - f["ms"] > 4000 or f["center"] != center:
            break
        cards = seen(f)
        if not agrees(f["counter"], score) or any(
                not cards[s] <= remaining[s] or center.get(s) in cards[s] for s in SEATS):
            return False
        if any(f["previous"].get(s) != end["previous"].get(s) for s in SEATS):
            return False
        # During animation the next card may leave its hand one sample early.
        missing = sum(len(remaining[s] - cards[s]) for s in SEATS) - len(center)
        if missing < 0 or missing > 4:
            return False
        if missing <= 1:
            stable += 1
        if stable >= 2 and end["ms"] - f["ms"] >= 400:
            return True
    return False


def scan(line):
    hands = line["hands"]
    pbn(hands)
    remain = {s: set(hands[s]) for s in SEATS}
    seat = SEATS[(SEATS.index(line["declarer"]) + 1) % 4]
    score, played, accepted, filtered = [0, 0], [], [], []
    frames = line["frames"]
    check(frames and all(a["ms"] < b["ms"] for a,b in zip(frames,frames[1:])), "time")
    check(all(f["context"] == line["context"] for f in frames), "attempt_or_board")
    check(all(type(f["ms"]) is int and f["ms"] >= 0 and
              re.fullmatch("[0-9a-f]{64}", f["hash"]) and set(f["hands"]) == set(SEATS)
              and set(f["center"]) <= set(SEATS) for f in frames), "frame")
    def report(reason, at):
        return dict(status=reason, at_ms=at, tricks=accepted, filtered=filtered,
                    computed_ns_ew=score, actual_result=None, production_ready=False)

    history = []
    previous = None
    pending = []
    for i, f in enumerate(frames):
        ms = f["ms"]
        center = f["center"]
        reviewed = f.get("reviewed_center")
        if reviewed is not None:
            check(not center and f.get("review_basis") and len(played) < 48
                  and set(reviewed) == set(SEATS) and len(history) > 0
                  and len(history[-1]["center"]) == 3
                  and history[-1]["center"].items() <= reviewed.items(),
                  "unbound_center_review")
            center = reviewed
        current = seen(f)
        history.append(f)
        if i and ms - frames[i-1]["ms"] > 1500:
            return report("sample_gap", ms)
        if accepted and center == accepted[-1]["center"] and ms <= accepted[-1]["settled_ms"]:
            continue
        if any(not current[s] <= remain[s] for s in SEATS):
            return report("returned_card_or_conflict", ms)
        if accepted and center == accepted[-1]["center"] and frames[i-1]["center"] == center:
            continue
        counts = list(map(len, current.values()))
        total = sum(counts)
        if previous is not None and total >= previous + 2 and max(counts)-min(counts) <= 1:
            if not dropout(history, remain, score, seat):
                return report("possible_reset", ms)
            pending.append(ms)
        previous = total
        if pending:
            anchor = next(row for row in reversed(history) if row["ms"] == pending[0])
            if not anchor["center"].items() <= center.items() or not agrees(f["counter"], score):
                return report("unresolved_reset", ms)
        if len(center) != 4:
            continue
        if not all(center[s] in remain[s] for s in SEATS):
            return report("conflicting_center", ms)
        pos = SEATS.index(seat)
        order = (SEATS * 2)[pos:pos + 4]
        cards = [center[s] for s in order]
        verified = replay(hands, line["contract"], line["declarer"], played + cards)
        winner = verified["played"][-1]["trick_winner_name"]
        expected = score[:]
        expected[SEATS.index(winner) % 2] += 1
        after = {s: remain[s] - {center[s]} for s in SEATS}
        terminal = len(played) == 48
        panel = None
        settled = ms
        if terminal:
            # No lower bound on cards left here. Require a visible singleton
            # lead, the last four distinct cards and a subsequent panel.
            lead = {seat:center[seat]}
            starts = [j for j,x in enumerate(history[:-1]) if x["center"] == lead]
            if (pending or f.get("reviewed_center") is not None or any(f["hands"][s] for s in SEATS) or not starts or
                    not all(lead.items() <= x["center"].items() <= center.items()
                            for x in history[starts[-1]:]) or
                    not all(seen(history[starts[-1]])[s] == remain[s] - {lead.get(s)}
                            for s in SEATS)):
                return report("unverified_last_center", ms)
            for x in frames[i+1:]:
                if x["ms"] - ms > 1500 or any(x["hands"][s] for s in SEATS):
                    break
                if x["center"] == center:
                    continue
                if x["center"]:
                    break
                if (x["previous"] == center and x["counter"] == expected
                        and all(type(v) is int for v in x["counter"])
                        and x.get("axis") == "NS_EW" and x["hash"] != f["hash"]):
                    panel = x["ms"]
                break
            if panel is None:
                return report("unverified_last_panel", ms)
        else:
            if f.get("reviewed_center") is not None:
                check(current == after and f["counter"] == expected, "review_delta_or_score")
            if current != after:
                for q in frames[i+1:]:
                    if q["ms"] - ms > 1600 or (q["center"] != center and
                            (q["center"] or q["previous"] != center or
                             not agrees(q["counter"], expected))):
                        break
                    if seen(q) == after:
                        current, settled = after, q["ms"]
                        break
            if current != after:
                if any(not current[s] <= after[s] for s in SEATS):
                    return report("unsettled", ms)
                # One unread card requires the same four on a subsequent panel.
                for q in frames[i+1:]:
                    if q["ms"] - ms > 1500 or not all(seen(q)[s] <= after[s] for s in SEATS):
                        break
                    if q["center"] == center:
                        continue
                    if (not q["center"] and q["previous"] == center
                            and agrees(q["counter"], expected)):
                        panel = q["ms"]
                    break
                reviewed = (f.get("reviewed_panel") == center and f.get("review_basis"))
                if (sum(len(after[s]-current[s]) for s in SEATS) != 1 or
                        not (panel or reviewed)):
                    return report("remaining_mismatch", ms)
            if pending and current != after:
                return report("unresolved_reset", ms)
        accepted.append(dict(number=len(accepted)+1, ms=ms, center=center, settled_ms=settled,
                             winner=winner, panel_ms=panel, basis=f.get("review_basis","center")))
        filtered.extend(pending)
        played.extend(cards)
        seat, remain, score = winner, after, expected
        previous, history, pending = None, [], []
        if terminal:
            return report("verified_thirteenth", panel)
    return report("unresolved_reset" if pending else "open", frames[-1]["ms"])


def audit(path, root):
    data = Path(path).read_bytes()
    job = json.loads(data)
    check(re.fullmatch("[0-9a-f]{64}", job["source_sha256"]) and job["revision"], "source")
    names = [x["context"] for x in job["lines"]]
    check(names and len(set(names)) == len(names), "duplicate_line")
    result = dict(version=VERSION, input_sha256=sha256(data).hexdigest(),
                  code_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                  source_sha256=job["source_sha256"], revision=job["revision"],
                  lines={x["context"]:scan(x) for x in job["lines"]})
    payload = json.dumps(result, sort_keys=True, allow_nan=False).encode()
    digest = sha256(payload).hexdigest()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = root / ("sequence-" + digest + ".json")
    try:
        with dest.open("xb") as stream:
            stream.write(payload)
    except FileExistsError:
        pass
    check(dest.read_bytes() == payload, "output_drift")
    return dict(path=str(dest), sha256=digest, version=VERSION)
