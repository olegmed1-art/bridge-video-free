"""Optional frame-only observation of the reference table, independent of the play log."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.lesson_table_reader import TableReader
from tools.bridge_lesson_review import load_inputs, check, encode, digest

VERSION = "0.4.1"


def orientation(rgb):
    # Require both side labels, the lower S and their layout, not just a board number.
    if rgb.shape != (888, 1500, 3):
        return False
    ink = rgb[:, :, 0] < 140
    return bool(
        ink[52:69, 1446:1448].mean() > .93
        and .38 < ink[52:69, 1454:1456].mean() < .62
        and .47 < ink[52:69, 1373:1379].mean() < .68
        and .44 < ink[52:69, 1382:1389].mean() < .70
        and ink[90:92, 1415:1423].mean() > .82
        and ink[104:105, 1411:1422].mean() > .85
        and ink[89:90, 1414:1420].mean() < .20
        and ink[93:94, 1420:1423].mean() < .30
    )


def stripes(profile):
    """Contiguous white edges at two-pixel spacing, separated by dark grooves."""
    count = 0
    for i in range(0, len(profile), 2):
        if profile[i] < .16:
            break
        if profile[i] < .84 or profile[i+1] > .16:
            return None
        count += 1
    if any(x > .16 for x in profile[count*2:]):
        return None
    return count


def digit(mask):
    # Stroke checks on this UI only. No extrapolation to two-digit counters.
    pixels = int(mask.sum())
    if not 27 <= pixels <= 66 or mask.any(axis=1).sum() < 11:
        return None
    foot = int(mask[10:].sum())
    waist = int(mask[7:9].sum())
    top = int(mask[:3].sum())
    if mask[7:, :3].sum() == 0 and top <= 12 and foot <= 7:
        return 1
    if waist >= 12 and top <= 9 and foot <= 6:
        return 4
    if top >= 11 and foot >= 13 and waist <= 8:
        return 2
    if top >= 11 and 7 <= foot <= 12:
        if mask[4:6,:3].sum() <= 1 and waist <= 8:
            return 3
        if mask[4:6,:3].sum() >= 3:
            if mask[7:9,:3].sum() <= 3 and foot >= 10:
                return 5
            if mask[7:9,:3].sum() >= 4 and waist >= 10 and foot <= 10:
                return 6
    return None


def counter(rgb):
    if not orientation(rgb):
        return None, "orientation_or_scene"
    white = rgb.min(axis=2) > 168
    blue = rgb[:,:,2].astype(int) - rgb[:,:,0].astype(int) > 38
    edges = [stripes(white[703:725,860:834:-1].mean(axis=0)),
             stripes(white[718:744,886:906].mean(axis=1))]
    values = [digit(white[708:720,866:874]), digit(white[703:715,892:900])]
    if 0 in edges:
        # A hidden side and a genuine zero cannot be distinguished safely.
        return None, "absent_side_or_reset"
    if (blue[700:728,861:879].mean() < .72 or blue[700:718,882:910].mean() < .72
            or None in values or edges != values or sum(values) > 13):
        return None, "occluded_or_disagreement"
    return values, "digits_and_edges"


def previous(rgb, reader):
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.fromarray(rgb).convert("L"))
    flipped = a[::-1, ::-1]
    result = {}
    # The horizontal overlap hides the upper right and lower left corners.
    # Read the East and South cards upside down from the opposite corners.
    for seat, image, x, y in (("N", a, 34, 599), ("E", flipped, 1330, 72),
                             ("S", flipped, 1360, -2), ("W", a, 4, 672)):
        patch = np.pad(image[max(0,y):y+43,x:x+18], ((max(0,-y),0),(0,0)),
                       constant_values=255) < 168
        result[seat] = (reader.glyph(patch[2:25], "d", .077)
                        + reader.glyph(patch[25:43], "s", .08))
    return result


def observe(rgb, reader):
    count, reason = counter(rgb)
    cards = previous(rgb, reader) if reason != "orientation_or_scene" else {}
    complete = len(set(cards.values())) == 4 and all("?" not in x for x in cards.values())
    return dict(ns_ew=count, counter_basis=reason, previous=cards,
                four_read=complete, final_result=None, claim_accepted=None)


def transition(old, new):
    if not old or not new:
        return "unknown_or_reset"
    change = tuple(b-a for a,b in zip(old,new))
    if min(change)<0:
        return "rollback"
    if change == (0,0):
        return "duplicate_or_still"
    return "one_step" if change in {(1,0),(0,1)} else "gap"


def audit(job):
    from PIL import Image
    import numpy as np
    board, _, seq, media = load_inputs(job)
    check(job.get("layout")=="reference-1500x888" and seq["sample_crop_xyxy"]==[0,74,1500,962],
          "layout")
    profile = Path(job["profile"]).read_bytes()
    check(digest(profile)==job["profile_sha256"], "profile")
    reader = TableReader(profile,seq["bank_sha256"])
    observations = {}
    # Freeze every full frame before consulting labels. Cropped counters
    # without a compass cannot establish orientation.
    for key, frame in seq["frames"].items():
        if not frame["file"].startswith("table/"):
            continue
        with Image.open(BytesIO(media[frame["file"]])) as im:
            check(im.size==(1500,888),"dimensions")
            obs = observe(np.asarray(im.convert("RGB")),reader)
        observations[key] = dict(obs, sha256=frame["sha256"])
    frozen = digest(encode(observations))
    # Track visible drops without using annotated rollback times. A gap
    # cannot demonstrate continuous play or the absence of a reset.
    drops = []
    prior = None
    for stamp in sorted(map(int, observations)):
        value = observations[str(stamp)]["ns_ew"]
        if value and prior and transition(prior[1], value) == "rollback":
            drops.append(dict(interval_ms=[prior[0], stamp], before=prior[1], after=value,
                              meaning="possible_reset_or_new_board"))
        prior = (stamp, value) if value else None
    comparisons = []
    last = {}
    for row in seq["observations"]:
        t = row["previous_panel_ms"]
        raw = observations[str(t)]
        attempt = row["attempt"]
        meta = job["attempts"][attempt]
        axis = meta.get("counter_axis")=="NS_EW"
        scoped = bool(meta.get("basis")) and meta.get("kind") in {"first","demonstration","replay"}
        c = raw["ns_ew"]
        current = c if scoped and axis else None
        step = transition(last.get(attempt),current)
        last[attempt] = current
        reference = {p["seat"]:p["card"] for p in row["plays"]}
        matches = {s:k==reference.get(s) for s,k in raw["previous"].items() if "?" not in k}
        agrees = current == row["ns_ew"] if current is not None else None
        # A visible previous panel can remain on screen after a reset.
        # A panel reading alone never confirms the current state.
        panel = raw["previous"]==reference if raw["four_read"] else None
        comparisons.append(dict(attempt=attempt, time_ms=t, step=step,
                                count_match=agrees, panel_match=panel, individual=matches,
                                same_frame_match=bool(agrees and panel),
                                step_consistent=bool(agrees and panel and step=="one_step")))
    boundaries = []
    for k,times in seq["boundaries_ms"].items():
        if k.endswith("_rollback"):
            for a,b in zip(times,times[1:]):
                before=observations.get(str(a),{}).get("ns_ew")
                after=observations.get(str(b),{}).get("ns_ew")
                boundaries.append(dict(key=k, interval_ms=[a,b], change=transition(before,after)))
    return dict(version=VERSION, status="diagnostic_only", source=board["source"],
                sequence_sha256=job["sequence_sha256"], profile_sha256=job["profile_sha256"],
                observations=observations, observation_sha256=frozen, comparisons=comparisons,
                boundaries=boundaries, detected_drops=drops, production_ready=False, final_result=None)


def save_audit(job_path, root):
    report = audit(json.loads(job_path.read_bytes()))
    data = encode(report)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / ("panels-"+sha256(data).hexdigest()+".json")
    with TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp)/"report"
        staged.write_bytes(data)
        try:
            os.link(staged,target)
        except FileExistsError:
            pass
    check(target.read_bytes()==data,"report_readback")
    return dict(status=report["status"], path=str(target), sha256=digest(data))
