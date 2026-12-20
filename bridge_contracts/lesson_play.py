"""Offline lesson review. Cards are rank first except at the playline boundary."""
from copy import deepcopy
from itertools import product

from bridge_contracts.video_auction import validate_auction_prefix
from bridge_contracts.video_deal import canonicalize_video_deal
from dds_training.playline import replay_line

SEATS = "NESW"
ROLES = {"student", "teacher", "program", "unknown"}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def field(value=None, source=None, status="unknown"):
    return dict(value=value, source=source, status=status)


def pbn(hands):
    deal = canonicalize_video_deal({"hands": hands})
    check(all(len(h.cards) == 13 for h in deal.hands.values()), "incomplete_deal")
    return "N:" + " ".join(".".join("".join(c[0] for c in deal.hands[s].cards
                                               if c[1] == suit)
                                    for suit in "SHDC") for s in SEATS)


def bounds(contract, declarer, pair, attempt_known, axis):
    if not attempt_known or axis != "NS_EW" or not pair:
        return field()
    value = pair[SEATS.index(declarer) % 2]
    high = value + 13 - sum(pair)
    target = int(contract[0]) + 6
    return field(dict(min=value, max=high, impossible=high < target,
                      secured=value >= target), "verified_tricks", "derived")


def near(lines, start, end, flags):
    before = [x for x in lines if x["end"] <= start]
    after = [x for x in lines if x["start"] >= end]
    matches = [x["index"] for x in lines if x["start"] < end and x["end"] > start]
    return dict(before=before[-1]["index"] if before else None,
                during=matches, after=after[0]["index"] if after else None,
                status="temporal_only", flagged=any(a < end and b > start for a, b, _ in flags))


def decisions(play, start, end, lines, frames, flags, lo, hi):
    evidence = play.get("annotation", {})
    result = {k: field() for k in ("controller", "decider", "player_view", "proposal",
                                   "advice", "motive", "independence", "personal_agreement",
                                   "inference", "hypothesis")}
    for k in ("controller", "decider", "player_view"):
        item = evidence.get(k)
        if not item:
            continue
        t = item["frame_ms"]
        check(t in frames and lo <= t <= start and item.get("basis"), "annotation_frame")
        if k != "player_view":
            check(item["value"] in ROLES, "role")
        result[k] = field(item["value"], [t, item["basis"]], "annotated")
    for k in ("proposal", "advice", "motive", "personal_agreement", "inference", "hypothesis"):
        item = evidence.get(k)
        if not item:
            continue
        x = next((x for x in lines if x["index"] == item["segment"]), None)
        check(x and x["start"] >= lo and x["end"] <= hi, "unbound_speech")
        if any(a < x["end"] and b > x["start"] for a,b,_ in flags):
            result[k] = field(None, x["index"], "speech_review")
            continue
        relation = ("before" if x["end"] <= start else
                    "after" if x["start"] >= end else "timing_uncertain")
        speaker = item.get("speaker", "unknown")
        check(speaker in ROLES and (speaker == "unknown" or item.get("speaker_basis")), "speaker")
        result[k] = field(dict(text=item["value"], speaker=speaker,
                               speaker_basis=item.get("speaker_basis"), timing=relation,
                               interval=[x["start"], x["end"]]), x["index"], "review_only")
    return result


def choose(cards, hand, role, led, after):
    # Only a previously proven hand may be used. No hidden hand derivation.
    raw = cards.get("card") or "??"
    check(len(raw) == 2, "card_code")
    options = set(hand)
    if led and any(k[1] == led for k in hand):
        options = {k for k in hand if k[1] == led}
    options = {k for k in options if all(x == "?" or x == y for x,y in zip(raw,k))}
    for k in cards.get("adjacent_center", []):
        options &= {k}
    if after is not None:
        check(len(after) == len(set(after)), "duplicate_remaining")
        options = {k for k in options if set(hand) - {k} == set(after)}
    check(options, "illegal_or_conflicting_" + role)
    return sorted(options)


def replay(hand, contract, declarer, cards):
    strain = contract[1:].rstrip("X")
    trump = ["S", "H", "D", "C", "NT"].index(strain)
    return replay_line(deal=pbn(hand), declarer=SEATS.index(declarer),
                       trump=trump, cards=[k[::-1] for k in cards])


def resolve(hand, remaining, auction, prefix, row, leader):
    check(len(row["plays"]) == 4, "incomplete_center")
    choices = []
    for i,p in enumerate(row["plays"]):
        s = SEATS[(SEATS.index(leader)+i)%4]
        check(p.get("card") and p["seat"] == s and p.get("absent_in_sample") is True, "seat_or_unsettled")
        if "hand_before" in p:
            check(sorted(p["hand_before"]) == sorted(remaining[s]), "before_conflict")
        if p.get("center_match"):
            check(p.get("center_reader") == [p["card"]], "reader_conflict")
        led = choices[0][0][1] if i and len(choices[0]) == 1 else None
        choices.append(choose(p,remaining[s],s,led,row.get("remaining",{}).get(s)))
    count = 1
    for opts in choices:
        count *= len(opts)
    if count > 256:
        return None, choices
    accepted = []
    for seq in product(*choices):
        try:
            res = replay(hand,auction["contract"],auction["declarer"],prefix + list(seq))
        except ValueError:
            continue
        if res["played"][-1]["trick_winner_name"] == row["winner"]:
            accepted.append(seq)
    check(accepted, "winner_or_legality_conflict")
    if len(accepted) != 1:
        return None, [sorted(set(v)) for v in zip(*accepted)]
    return accepted[0], choices


def run_attempt(page, attempt, rows, meta, frames, speech, flags):
    auction = page["auction"]
    hands = page["position"]["hands"]
    now = deepcopy(hands)
    side = SEATS.index(auction["declarer"]) % 2
    leader = SEATS[(SEATS.index(auction["declarer"])+1)%4]
    counts, cards, actions, issues = [0,0], [], [], []
    start, stop = page["start_frame"][0], page["last_frame"][0]
    prev = page["auction_frames"][-1][0]
    rollback = meta.get("rollback", [])
    axis = meta.get("counter_axis")
    known = bool(meta.get("basis")) and meta.get("kind") in {"first", "demonstration", "replay", "changed"}
    limit = rollback[1] if len(rollback)>1 else stop+1
    start = max(start,meta.get("start_ms",start))
    if rollback:
        check(len(rollback)>=2 and rollback == sorted(set(rollback))
              and all(t in frames and start <= t <= stop for t in rollback), "rollback_evidence")
    segs = [s for s in speech if start <= s["start"] < s["end"] < limit]
    for i,r in enumerate(rows,1):
        a,b,c,d = (r[k] for k in ("reference_before_ms","lead_seen_ms","full_ms","previous_panel_ms"))
        try:
            check(r["trick"] == i and r["attempt"] == attempt, "number_or_attempt")
            check(start <= a <= b < c < d < limit and prev <= b
                  and all(t in frames for t in (a,b,c,d)), "time_or_missing_frames")
            if i > 1:
                check(a >= rows[i-2]["full_ms"], "stale_before")
            check(r.get("panel_checked") is True and r.get("counter_checked") is True, "unverified_panel")
            seq,choices = resolve(hands,now,auction,cards,r,leader)
            if not seq:
                issues.append(dict(reason="ambiguous_card", interval=[a,d], options=choices,
                                   need="adjacent center or settled hand"))
                break
            if i == 1 and meta.get("kind") == "first":
                check(seq[0] == page["lead"]["observed_play"] and leader == page["lead"]["seat"],
                      "opening_lead")
            new_counts = counts[:]
            new_counts[SEATS.index(r["winner"])%2] += 1
            check(axis == "NS_EW" and r["ns_ew"] == new_counts
                  and all(type(k) is int for k in r["ns_ew"]), "counter_or_axis")
            batch = []
            for j,(p,k) in enumerate(zip(r["plays"],seq)):
                left,right = (a,b) if not j else (b,c)
                settled = p.get("settled_ms", c)
                check(settled in frames and c <= settled <= d, "animation")
                before_cards = cards + list(seq[:j])
                auto_options = None
                if p.get("reread") and any("?" in v for v in p["reread"]):
                    auto_options = choose({"card":p["reread"][0]}, now[p["seat"]],
                                          p["seat"],seq[0][1] if j else None,
                                          r.get("remaining",{}).get(p["seat"])
                                          if p.get("full_hand_delta_by_reader") else None)
                batch.append(dict(attempt=attempt,trick=i,order=j+1,seat=p["seat"],
                    played=field(k, [a,b,c,settled,d],
                                 "unique_legal" if "?" in p["card"] else "evidence_checked"),
                    reader_candidates=auto_options,center_read=p.get("center_reader"),reread=p.get("reread"),basis=p.get("basis"),
                    hand_delta_automatic=p.get("full_hand_delta_by_reader",False),
                    observation_window_ms=[left,right], inherited_opening=a==b and j==0,
                    public_sequence_before=before_cards,
                    source_hand_before=sorted(now[p["seat"]]),
                    speech=near(segs,left,right,flags),
                    attribution=decisions(p,left,right,segs,frames,flags,start,limit-1)))
            for p,k in zip(r["plays"],seq):
                now[p["seat"]].remove(k)
            counts,leader,prev = new_counts,r["winner"],d
            cards += list(seq)
            actions.append(dict(trick=i,plays=batch,winner=leader,previous_panel_ms=d,
                                ns_ew=counts,verification=r.get("verification","review_input")))
        except (ValueError,KeyError,IndexError,TypeError) as e:
            issues.append(dict(reason=str(e),interval=[a,d],need="review original frames"))
            break
    result = field()
    claim = meta.get("claim")
    if claim and len(actions)<13:
        try:
            t,u,pair = claim["accepted_ms"],claim["scoreboard_ms"],claim["ns_ew"]
            check(prev < t < u < limit and t in frames and u in frames
                  and claim["attempt"]==attempt and claim["accepted"] is True
                  and claim["board"]==page["board"] and claim["display"]=="final_scoreboard" and claim.get('panel_reviewed') is True
                  and len(pair)==2 and all(type(n) is int for n in pair) and sum(pair)==13
                  and all(x>=y for x,y in zip(pair,counts)), "claim_evidence")
            if actions and known and not issues and not rollback and meta.get("kind")=="first":
                result = field(pair[side], [t,u], "accepted_claim")
        except (KeyError,ValueError,TypeError):
            issues.append(dict(reason="claim_unconfirmed",interval=[prev,limit-1]))
    if len(actions)==13 and known and not issues and not rollback and meta.get("kind")=="first":
        result=field(counts[side],prev,"complete_play")
    if len(actions)<13 and result["value"] is None:
        issues.append(dict(reason="unclosed_line", interval=[prev,limit-1]))
    return dict(attempt=attempt,kind=field(meta.get("kind"),meta.get("basis"),
                "reviewed" if known else "unknown"),rollback=rollback,actions=actions,
                remaining=now,unverified_rows=rows[len(actions):],issues=issues,
                last_counter=counts if actions else None,
                possible_declarer_tricks=bounds(auction["contract"],auction["declarer"],
                    counts if actions else None,known and not any(x['reason']=='counter_or_axis' for x in issues),axis),
                actual_tricks=result,score_points=field(),
                continuous=bool(result["value"] is not None and not rollback and not issues
                                and meta.get("continuous_checked") is True and known))
