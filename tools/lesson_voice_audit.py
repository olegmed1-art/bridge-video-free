"""Opt-in acoustic turn triage for short, consented, mixed two-voice clips.

Pitch bands are NOT identities. No enrolment, embeddings or reusable templates.
No role, agency, quoted text or confirmed overlap is inferred by this module.
"""
import hashlib
import io
import json
import re
from pathlib import Path

import wave,numpy as np
from numpy.lib.stride_tricks import sliding_window_view
def candidates(x):
    # 50 ms frames at a 10 ms stride. Local normalized autocorrelation.
    frames = sliding_window_view(x.astype(float),800)[::160].copy()
    frames -= frames.mean(axis=1,keepdims=True)
    energy = np.mean(frames**2, axis=1)**.5
    f = np.fft.rfft(frames,1600,axis=1)
    ac = np.fft.irfft(f*f.conj(),axis=1)[:,44:230]
    e = np.pad(np.cumsum(frames**2,axis=1),((0,0),(1,0)))
    lag = np.arange(44,230)
    ac = 2*ac/(e[:,800-lag]+e[:,800,None]-e[:,lag]+1e-9)
    peaks = (ac>=np.roll(ac,1,1)) & (ac>=np.roll(ac,-1,1))
    peaks[:,[0,-1]]=False
    strength = (ac*peaks).max(axis=1)
    match = peaks & (ac>=.88*strength[:,None])
    hz = 16000/lag[match.argmax(axis=1)]
    valid = (strength>=.56)&(energy>max(70,np.percentile(energy,85)*.075))
    return np.where(valid,hz,0)


def classify(samples):
    if len(samples) < 5:
        return "unknown"
    valid = samples[samples > 0]
    if len(valid) < 5:
        return "unknown"
    lo, hi = np.mean(valid < 145), np.mean(valid > 155)
    if lo >= .70:
        return "voice_1"
    if hi >= .70:
        return "voice_2"
    return "mixed_or_change" if min(lo, hi) >= .23 else "unknown"


def scan(raw, start):
    with wave.open(io.BytesIO(raw)) as f:
        if f.getparams()[:3] != (1, 2, 16000) or not 4000 <= f.getnframes() <= 960000:
            raise ValueError("expected 0.25-60 seconds of mono 16 kHz signed PCM16")
        n = f.getnframes()
        samples = np.frombuffer(f.readframes(n), "<i2")
        if len(samples) != n:
            raise ValueError("truncated clip")
    hz = candidates(samples)
    rows = []
    for i in range(0, len(samples), 4000):
        a, b = start+i//16, start+min(n, i+4000)//16
        if a == b:
            continue
        chunk = hz[max(0, i//160-2):max(0, i//160+23)]
        label = classify(chunk)
        if rows and rows[-1]["candidate"] == label:
            rows[-1]["end_ms"] = b
        else:
            rows.append(dict(start_ms=a, end_ms=b, candidate=label, role=None,
                             actor=None, overlap="unverified", needs_review=True))
    return rows


def run(job, out):
    data = job.read_bytes()
    config = json.loads(data)
    source = config["source_sha256"]
    if not re.fullmatch("[0-9a-f]{64}", source) or not config["clips"]:
        raise ValueError("missing source or clips")
    segments = config.get("segments", [])
    if len(segments) > 20000 or any(type(s.get("index")) is not int or
                                    type(s.get("start")) is not int or type(s.get("end")) is not int or
                                    not 0 <= s["start"] < s["end"] for s in segments):
        raise ValueError("invalid segment bounds")
    if len({s["index"] for s in segments}) != len(segments):
        raise ValueError("duplicate segment")
    clips = {}
    prev = -1
    for row in config["clips"]:
        key, start = row["id"], row["start_ms"]
        if not re.fullmatch("[A-Za-z0-9_-]{1,64}", key) or key in clips:
            raise ValueError("unsafe or duplicate id")
        if type(start) is not int or start < max(0, prev):
            raise ValueError("check timeline")
        path = job.parent / (key+".wav")
        if path.is_symlink() or path.stat().st_size > 2000000:
            raise ValueError("invalid clip")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("clip checksum")
        rows = scan(raw, start)
        prev = rows[-1]["end_ms"]
        if prev != row["end_ms"]:
            raise ValueError("duration mismatch")
        if segments:
            local = [s for s in segments if s["start"] < prev and s["end"] > start]
            for turn in rows:
                turn["temporal_candidates"] = [s["index"] for s in local
                                               if s["start"] < turn["end_ms"] and s["end"] > turn["start_ms"]]
        clips[key] = dict(sha256=row["sha256"], windows=rows)
    result = dict(version="0.4.5", source_sha256=source, clips=clips,
                  mode="candidate_only", input_sha256=hashlib.sha256(data).hexdigest())
    out.mkdir(parents=True, exist_ok=True)
    with (out/"voice-candidates.json").open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2, sort_keys=True)
    return dict(clips=len(clips), mode=result["mode"])
