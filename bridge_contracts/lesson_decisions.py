"""Optional review graph. The caller supplies human evidence, never authority."""
from bridge_contracts.lesson_play import check

VERSION = "0.4.2"
CONFIRMED = "frame_and_meaning"
CANDIDATE = "temporal_candidate"
UNKNOWN = "unconfirmed"


def key(ref):
    return tuple(ref[k] for k in ("board", "attempt", "trick", "seat"))


def nodes(result):
    """Use validated actions only. Never substitute solver hands for the player view."""
    index = {}
    for board in result["boards"]:
        for attempt in board["attempts"]:
            for action in attempt["actions"]:
                plays = action["plays"]
                for p in plays:
                    card = p["played"]["value"]
                    led = plays[0]["played"]["value"][-1]
                    role = ("lead" if p["order"] == 1 else
                            "follow" if card[-1] == led else "discard")
                    ref = dict(board=board["board"], attempt=attempt["attempt"],
                               trick=action["trick"], seat=p["seat"])
                    a, b = p["observation_window_ms"]
                    attr = p["attribution"]
                    node = dict(ref=ref, attempt_kind=attempt["kind"], play_type=role,
                                actual=p["played"], window_ms=[a, b],
                                before=dict(public_sequence=p["public_sequence_before"],
                                            player_view=attr["player_view"]),
                                controller=attr["controller"], decider=attr["decider"],
                                independence=None, return_ms=attempt["rollback"],
                                score=attempt["actual_tricks"],
                                possible_range=attempt["possible_declarer_tricks"],
                                vulnerability=None, scoring_format=None)
                    index[key(ref)] = node
    return index


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def assess(item, node, index, result, job):
    a, b = node["window_ms"]
    n, attempt, trick, seat = key(node["ref"])
    meta = job["attempts"][attempt]
    board = next(x for x in result["boards"] if x["board"] == n)
    lo, hi = board["range_ms"]
    start = max(lo, meta.get("start_ms", lo))
    cut = node["return_ms"]
    stop = cut[0] if cut else hi
    # Never attach speech to a later attempt whose start was not established.
    bounded = (meta.get("kind") == "first" or "start_ms" in meta)
    role = item.get("relation")
    check(role in ("advice", "alternative", "explanation", "agreement", "comment"),
          "unknown_relation")
    line = next((x for x in result["speech"] if x["index"] == item["segment"]), None)
    check(line, "unknown_segment")
    left, right = line["start"], line["end"]
    timing = "before" if right <= a else "after" if left >= b else "uncertain"
    same = (bounded and start <= left < right <= stop and start <= a < b <= stop
            and item.get("about_board", n) == n
            and item.get("about_attempt", attempt) == attempt)
    gap = any(g["interval_ms"][0] < max(right, b) and
              g["interval_ms"][1] > min(left, a) for g in result["speech_review"])
    # If the action occurred before the sample, no time ordering is established.
    if a == b:
        timing = "uncertain"
    ev = item.get("review", {})
    visible = ev.get("visibility")
    view = node["before"]["player_view"]
    frame = ev.get("before_ms")
    play_frame = ev.get("played_ms")
    evidence = result["evidence"]
    # A frame from the start of the trick cannot prove a later player's view.
    def table(t):
        return type(t) is int and evidence.get(str(t), {}).get("file") == f"table/{t}.jpg"
    pins = (ev.get("sequence_sha256") == job["sequence_sha256"] and
            ev.get("linked_sha256") == job["linked_sha256"])
    visual = (pins and table(frame) and table(play_frame) and
              a <= frame < play_frame <= b and
              play_frame in node["actual"]["source"] and
              ev.get("played_card") == node["actual"]["value"] and
              ev.get("public_sequence") == node["before"]["public_sequence"] and
              ev.get("seat") == seat and ev.get("trick") == trick and
              visible in ("partial", "visible") and nonempty(ev.get("position_basis")) and
              view["status"] == "annotated" and view["source"][0] == frame and
              bool(view["value"]) and node["attempt_kind"]["status"] == "reviewed")
    # An exact quote and a reviewer explanation are both required. No inferred speaker.
    scope = ev.get("pair_scope")
    semantic = (nonempty(ev.get("meaning_basis")) and nonempty(ev.get("quote"))
                and ev["quote"] in line["text"] and item.get("about_board") == n
                and item.get("about_attempt") == attempt
                and (role != "agreement" or nonempty(scope)))
    ok = same and not gap and visual and semantic
    nearby = max(0, left-b, a-right) <= 5000
    level = CONFIRMED if ok else CANDIDATE if same and nearby and not gap else UNKNOWN
    reason = ("context" if not same else "speech_review" if gap else
              "frame_or_position" if not visual else "meaning" if not semantic else None)
    proposal = item.get("proposed_card")
    guided = (ok and role == "advice" and timing == "before"
              and proposal == node["actual"]["value"])
    edge = dict(action=node["ref"], segment=line["index"], phrase_ms=[left, right],
                timing=timing, relation=role, proposed_card=proposal,
                agreement_scope=scope if ok and role == "agreement" else None,
                position_to_action=CONFIRMED if ok else UNKNOWN,
                action_to_speech=level, speech_to_replay=UNKNOWN,
                visibility=visible if visual else "unknown", reason=reason,
                prior_matching_advice=guided, independent_choice=None,
                speaker=None, review=ev, replay=None, usable_as_fact=False)
    target = item.get("replay")
    if not target:
        return edge
    other = index.get(key(target))
    edge["replay"] = target
    # Compare only the same decision in a later, independently indexed attempt.
    # A rewind marker, matching cards, or a repeated contract alone proves nothing.
    if (ok and other and cut
            and not any(g["interval_ms"][0] < other["window_ms"][1] and
                        g["interval_ms"][1] > min(left, a) for g in result["speech_review"]) and target["board"] == n and target["seat"] == seat
            and target["trick"] == trick and target["attempt"] != attempt
            and other["attempt_kind"]["value"] in ("demonstration", "replay")
            and other["attempt_kind"]["status"] == "reviewed"
            and other["before"]["public_sequence"] == node["before"]["public_sequence"]
            and other["window_ms"][0] >= job["attempts"][target["attempt"]].get("start_ms", hi) >= cut[-1]
            and other["window_ms"][0] < other["window_ms"][1]
            and (not other["return_ms"] or other["window_ms"][1] <= other["return_ms"][0])
            and target.get("return_ms") == cut
            and other["window_ms"][1] in other["actual"]["source"]
            and target.get("played_card") == other["actual"]["value"]
            and target.get("played_ms") == other["window_ms"][1] and table(target["played_ms"])
            and nonempty(target.get("meaning_basis")) and nonempty(target.get("quote"))
            and target["quote"] in line["text"]):
        edge["speech_to_replay"] = CONFIRMED
    return edge


def build(result, job):
    check(isinstance(job["decision_review"], list), "invalid_decision_review")
    index = nodes(result)
    edges = []
    rejected = []
    for i, item in enumerate(job["decision_review"]):
        try:
            node = index[key(item)]
            edge = assess(item, node, index, result, job)
            if edge not in edges:
                edges.append(edge)
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            rejected.append(dict(index=i, level=UNKNOWN, reason="unbound_or_invalid"))
    return dict(version=VERSION, review_only=True, source=result["source"],
                pins=result["source_hashes"], actions=list(index.values()),
                edges=edges, rejected=rejected)
