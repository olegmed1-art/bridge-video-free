"""Post-process Universal Video keyframes through the school-owned Bridge Vision engine.

Native Bridge Vision is the default. The old BBO screenshot parser remains an
explicit opt-in legacy adapter only; it is never silently selected.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from bridge_vision import BridgeVisionEngine, fuse_card_evidence
from bridge_vision.evidence_fusion import MAX_DECLARATIONS
from bridge_vision.pbn import export_frame_pbns

NativeDetectorInjection = Callable[[Path], dict[str, Any]]

LegacyParserInjection = Callable[[Path], dict[str, Any]]

FRAME_EVIDENCE_SCHEMA = "universal-video-frame-evidence-v1"
SPEECH_FRAME_BINDING_SCHEMA = "bridge-speech-frame-binding-v1"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _bounded_speech_declarations(
    declarations: Iterable[Mapping[str, Any]] | None,
) -> list[Mapping[str, Any]]:
    if declarations is None:
        return []
    if isinstance(declarations, (str, bytes)):
        raise TypeError("speech declarations must be an iterable of objects")
    bounded: list[Mapping[str, Any]] = []
    for index, declaration in enumerate(declarations):
        if index >= MAX_DECLARATIONS:
            raise ValueError("too many speech declarations")
        if not isinstance(declaration, Mapping):
            raise TypeError("speech declaration must be an object")
        bounded.append(declaration)
    return bounded


def _bind_speech_declarations(
    declarations: list[Mapping[str, Any]],
    *,
    frames: list[Any],
    source_fingerprint: Any,
) -> tuple[dict[str, list[tuple[int, Mapping[str, Any]]]], list[dict[str, Any]]]:
    """Bind each phrase to exactly one hash-bound frame or retain a review reason."""
    source_id = str(source_fingerprint or "").strip()
    indexed: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for frame_index, raw in enumerate(frames):
        if not isinstance(raw, Mapping):
            raise TypeError("manifest frame entry must be an object")
        file_name = str(raw.get("file") or "").strip()
        frame_sha = str(raw.get("sha256") or "").strip().lower()
        try:
            timestamp = float(raw.get("time"))
        except (TypeError, ValueError) as exc:
            raise ValueError("manifest frame time is invalid") from exc
        if (
            not file_name
            or Path(file_name).name != file_name
            or not _SHA256.fullmatch(frame_sha)
            or not math.isfinite(timestamp)
            or timestamp < 0.0
        ):
            raise ValueError("manifest frame identity is invalid")
        if file_name in seen_files:
            raise ValueError("manifest frame identity is ambiguous")
        seen_files.add(file_name)
        indexed.append({
            "index": frame_index,
            "file": file_name,
            "sha256": frame_sha,
            "time": timestamp,
        })

    by_sha: dict[str, list[dict[str, Any]]] = {}
    for item in indexed:
        by_sha.setdefault(item["sha256"], []).append(item)
    bound: dict[str, list[tuple[int, Mapping[str, Any]]]] = {}
    unbound: list[dict[str, Any]] = []

    def reject(index: int, declaration: Mapping[str, Any], reason: str) -> None:
        unbound.append({
            "index": index,
            "evidence_locator": str(declaration.get("evidence_locator") or ""),
            "reason": reason,
        })

    for index, declaration in enumerate(declarations):
        if not source_id:
            reject(index, declaration, "SOURCE_IDENTITY_MISSING")
            continue
        if str(declaration.get("source_fingerprint") or "").strip() != source_id:
            reject(index, declaration, "SOURCE_IDENTITY_MISMATCH")
            continue
        try:
            start = float(declaration.get("start"))
            end = float(declaration.get("end"))
        except (TypeError, ValueError):
            reject(index, declaration, "INVALID_SPEECH_INTERVAL")
            continue
        if not all(math.isfinite(value) for value in (start, end)) or start < 0.0 or end <= start:
            reject(index, declaration, "INVALID_SPEECH_INTERVAL")
            continue
        declared_sha = str(declaration.get("frame_sha256") or "").strip().lower()
        declared_file = declaration.get("frame_file")
        method: str
        selected: dict[str, Any] | None = None
        if declared_sha:
            if not _SHA256.fullmatch(declared_sha) or declared_sha not in by_sha:
                reject(index, declaration, "FRAME_SHA256_NOT_IN_SOURCE_MANIFEST")
                continue
            sha_candidates = by_sha[declared_sha]
            if declared_file is not None:
                matching_file = [item for item in sha_candidates if str(declared_file) == item["file"]]
                if len(matching_file) != 1:
                    reject(index, declaration, "FRAME_FILE_SHA256_MISMATCH")
                    continue
                selected = matching_file[0]
            elif len(sha_candidates) == 1:
                selected = sha_candidates[0]
            else:
                interval_matches = [item for item in sha_candidates if start <= item["time"] <= end]
                if len(interval_matches) != 1:
                    reject(index, declaration, "FRAME_SHA256_AMBIGUOUS")
                    continue
                selected = interval_matches[0]
            if not start <= selected["time"] <= end:
                reject(index, declaration, "FRAME_OUTSIDE_SPEECH_INTERVAL")
                continue
            method = "EXPLICIT_FRAME_SHA256"
        elif declared_file is not None:
            reject(index, declaration, "FRAME_FILE_WITHOUT_SHA256")
            continue
        else:
            candidates = [item for item in indexed if start <= item["time"] <= end]
            if not candidates:
                reject(index, declaration, "NO_FRAME_INSIDE_SPEECH_INTERVAL")
                continue
            midpoint = (start + end) / 2.0
            distances = [(abs(item["time"] - midpoint), item) for item in candidates]
            minimum = min(distance for distance, _ in distances)
            nearest = [item for distance, item in distances if abs(distance - minimum) <= 1e-9]
            if len(nearest) != 1:
                reject(index, declaration, "AMBIGUOUS_NEAREST_FRAME")
                continue
            selected = nearest[0]
            method = "NEAREST_FRAME_INSIDE_SPEECH_INTERVAL"
        assert selected is not None
        enriched = {
            **dict(declaration),
            "frame_file": selected["file"],
            "frame_sha256": selected["sha256"],
            "source_fingerprint": source_id,
            "frame_binding_evidence": {
                "schema": SPEECH_FRAME_BINDING_SCHEMA,
                "method": method,
                "frame_sha256": selected["sha256"],
                "frame_file": selected["file"],
                "frame_time": selected["time"],
                "speech_start": start,
                "speech_end": end,
                "transcript_locator": str(declaration.get("evidence_locator") or ""),
                "distance_to_midpoint_seconds": round(
                    abs(selected["time"] - (start + end) / 2.0), 6
                ),
                "source_fingerprint": source_id,
                "single_frame_binding": True,
            },
        }
        bound.setdefault(selected["file"], []).append((index, enriched))
    return bound, unbound


def _layout_suggestions(result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    suggestions: list[Mapping[str, Any]] = []
    sources = list(result.get("candidates") or []) + list(result.get("diagnostics") or [])
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        evidence = source.get("evidence") or {}
        if not isinstance(evidence, Mapping):
            continue
        raw_suggestions = evidence.get("layout_suggestions") or []
        if not isinstance(raw_suggestions, list):
            continue
        suggestions.extend(item for item in raw_suggestions if isinstance(item, Mapping))
    return suggestions


def _observed_hands(result: Mapping[str, Any]) -> dict[str, list[str]]:
    deal = result.get("deal") or {}
    provenance = deal.get("card_provenance") if isinstance(deal, Mapping) else None
    if not isinstance(provenance, Mapping):
        return {}
    return {
        seat: list(entry.get("observed_cards") or [])
        for seat, entry in provenance.items()
        if isinstance(entry, Mapping) and entry.get("observed_cards")
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_frame_path(job_dir: Path, file_name: Any) -> Path:
    if not isinstance(file_name, str) or not file_name.strip():
        raise ValueError("frame file is missing")
    name = file_name.strip()
    if Path(name).name != name:
        raise ValueError("frame file must be a basename")
    frame = (job_dir / "frames" / name).resolve()
    frames_root = (job_dir / "frames").resolve()
    try:
        frame.relative_to(frames_root)
    except ValueError as exc:
        raise ValueError("frame path escapes frames directory") from exc
    if not frame.is_file():
        raise ValueError(f"frame does not exist: {name}")
    return frame


def _frame_evidence_index(
    manifest: Mapping[str, Any],
    frame_times: Mapping[str, float],
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], int]:
    """Validate optional media-worker packet metadata and index it by frame."""

    raw = manifest.get("frame_evidence")
    if raw is None:
        return {}, {}, 0
    if not isinstance(raw, Mapping) or raw.get("schema") != FRAME_EVIDENCE_SCHEMA:
        raise ValueError("unsupported frame evidence contract")
    strategy = str(raw.get("strategy") or "")
    if strategy not in {"anchor-only-v1", "anchor-neighbors-v1"}:
        raise ValueError("unsupported frame evidence strategy")
    regions = raw.get("regions") or {}
    if not isinstance(regions, Mapping):
        raise ValueError("frame evidence regions must be an object")
    for name, region in regions.items():
        if name not in {"N", "E", "S", "W", "CENTER"} or not isinstance(region, Mapping):
            raise ValueError("invalid frame evidence region")
        values = [region.get(key) for key in ("x", "y", "width", "height")]
        try:
            x, y, width, height = (float(value) for value in values)
        except (TypeError, ValueError) as exc:
            raise ValueError("frame evidence region must be numeric") from exc
        if min(x, y, width, height) < 0 or width <= 0 or height <= 0 or x + width > 1 or y + height > 1:
            raise ValueError("frame evidence region is outside normalized bounds")
    expected_regions = {"N", "E", "S", "W", "CENTER"} if strategy == "anchor-neighbors-v1" else set()
    if set(regions) != expected_regions:
        raise ValueError("frame evidence regions do not match strategy")

    bundles = raw.get("bundles")
    if not isinstance(bundles, list):
        raise ValueError("frame evidence bundles must be an array")
    index: dict[str, list[dict[str, Any]]] = {}
    seen_bundle_ids: set[str] = set()
    for bundle in bundles:
        if not isinstance(bundle, Mapping):
            raise ValueError("frame evidence bundle must be an object")
        bundle_id = str(bundle.get("bundle_id") or "").strip()
        if not bundle_id or bundle_id in seen_bundle_ids:
            raise ValueError("unsafe or duplicate frame evidence bundle id")
        seen_bundle_ids.add(bundle_id)
        try:
            anchor_time = float(bundle.get("anchor_time"))
        except (TypeError, ValueError) as exc:
            raise ValueError("frame evidence anchor time must be numeric") from exc
        if not math.isfinite(anchor_time) or anchor_time < 0:
            raise ValueError("frame evidence anchor time must be non-negative")
        members = bundle.get("members")
        if not isinstance(members, list) or not members:
            raise ValueError("frame evidence bundle must contain members")
        roles: set[str] = set()
        for member in members:
            if not isinstance(member, Mapping):
                raise ValueError("frame evidence member must be an object")
            role = str(member.get("role") or "").upper()
            file_name = str(member.get("file") or "")
            if role not in {"BEFORE", "CENTER", "AFTER"} or role in roles:
                raise ValueError("invalid or duplicate frame evidence role")
            if file_name not in frame_times:
                raise ValueError("frame evidence references an unknown frame")
            try:
                member_time = float(member.get("time"))
                offset = float(member.get("offset_seconds"))
            except (TypeError, ValueError) as exc:
                raise ValueError("frame evidence member time and offset must be numeric") from exc
            if (
                not math.isfinite(member_time)
                or not math.isfinite(offset)
                or member_time < 0
                or abs(float(frame_times[file_name]) - member_time) > 0.001
                or abs((member_time - anchor_time) - offset) > 0.001
            ):
                raise ValueError("frame evidence member time or offset mismatch")
            roles.add(role)
            index.setdefault(file_name, []).append({
                "bundle_id": bundle_id,
                "role": role,
                "anchor_time": anchor_time,
                "offset_seconds": member.get("offset_seconds"),
            })
    return index, dict(regions), len(bundles)


def _wrap_injected_parser(parser: LegacyParserInjection):
    """Compatibility shim for explicit callers/tests; never selected implicitly."""
    def detector(frame: Path) -> dict[str, Any]:
        raw = parser(frame)
        hands = raw.get("hands") or {}
        count = sum(len(cards) for cards in hands.values())
        status = str(raw.get("status") or "").upper()
        confidence = 1.0 if hands and status not in {"CONFLICT", "UNAVAILABLE"} else 0.0
        return {
            "hands": hands,
            "confidence": confidence,
            "evidence": {
                "adapter": "explicit-injected-parser",
                "parser_status": status,
                "recognized_card_count": raw.get("recognized_card_count", count),
                "state_fingerprint": raw.get("state_fingerprint"),
            },
        }
    return detector


def build_engine(
    *,
    allow_legacy_old_bbo: bool = False,
    profiled_challenger: NativeDetectorInjection | None = None,
) -> BridgeVisionEngine:
    engine = BridgeVisionEngine()
    # Native detector families are registered here as they graduate from their
    # gold-set gates. Until then, native analysis fails closed rather than
    # pretending the legacy BBO parser is universal.
    if allow_legacy_old_bbo:
        from bridge_vision.legacy import old_bbo_report_parser

        engine.register("old-bbo-compat", old_bbo_report_parser)
    if profiled_challenger is not None:
        engine.register("profiled-interface-challenger", profiled_challenger)
    return engine


def process_job_frames(
    job_dir: Path,
    *,
    engine: BridgeVisionEngine | None = None,
    parser: LegacyParserInjection | None = None,
    allow_legacy_old_bbo: bool = False,
    profiled_challenger: NativeDetectorInjection | None = None,
    speech_declarations: Iterable[Mapping[str, Any]] | None = None,
    video_title: str | None = None,
    pbn_provenance_by_record_sha256: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    selected = sum(value is not None for value in (engine, parser, profiled_challenger))
    if selected > 1:
        raise ValueError("pass only one of engine, parser or profiled_challenger")
    if allow_legacy_old_bbo and selected:
        raise ValueError("legacy old BBO mode cannot be combined with an injected detector")
    compatibility_mode = parser is not None
    root = job_dir.resolve()
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    frames = manifest.get("frames")
    if not isinstance(frames, list):
        raise TypeError("manifest frames must be an array")
    frame_times = {
        str(item.get("file")): float(item.get("time"))
        for item in frames
        if isinstance(item, Mapping) and item.get("file") is not None and item.get("time") is not None
    }
    evidence_index, crop_regions, evidence_bundle_count = _frame_evidence_index(manifest, frame_times)

    if parser is not None:
        vision = BridgeVisionEngine({"explicit-injected-parser": _wrap_injected_parser(parser)})
    else:
        vision = engine or build_engine(
            allow_legacy_old_bbo=allow_legacy_old_bbo,
            profiled_challenger=profiled_challenger,
        )
    profiled_shadow = vision.shadow_only
    speech = _bounded_speech_declarations(speech_declarations)
    if speech and not profiled_shadow:
        raise ValueError("speech evidence fusion is limited to the profiled shadow challenger")
    speech_by_frame, unbound_speech = (
        _bind_speech_declarations(
            speech,
            frames=frames,
            source_fingerprint=manifest.get("source_fingerprint"),
        )
        if speech
        else ({}, [])
    )
    records: list[dict[str, Any]] = []
    recognized_frames = 0
    conflict_frames = 0
    derived_fourth_hand_frames = 0
    speech_fusion_records = 0
    speech_review_frames = 0
    speech_conflict_frames = 0
    speech_frame_associations = 0
    matched_speech_indices: set[int] = set()

    for frame_meta in frames:
        if not isinstance(frame_meta, dict):
            raise TypeError("manifest frame entry must be an object")
        frame = _safe_frame_path(root, frame_meta.get("file"))
        actual_frame_sha = _sha256(frame) if profiled_shadow else None
        if profiled_shadow and frame_meta.get("sha256") != actual_frame_sha:
            raise ValueError("profiled shadow frame hash mismatch")
        result = vision.analyze_frame(frame).to_dict()
        if compatibility_mode:
            candidates = result.get("candidates") or []
            evidence = candidates[0].get("evidence", {}) if candidates else {}
            result["parser_status"] = evidence.get("parser_status", result["status"])
            result["recognized_card_count"] = evidence.get(
                "recognized_card_count",
                sum(len(hand["cards"]) for hand in (result.get("deal") or {}).get("hands", {}).values()),
            )
            result["state_fingerprint"] = evidence.get("state_fingerprint")
        result["time"] = frame_meta.get("time")
        result["frame_file"] = frame.name
        result["frame_sha256"] = actual_frame_sha or frame_meta.get("sha256")
        result["frame_evidence"] = {
            "schema": FRAME_EVIDENCE_SCHEMA,
            "memberships": evidence_index.get(frame.name, []),
            "crop_regions": crop_regions,
        }
        if speech:
            selected_speech_rows = speech_by_frame.get(frame.name, [])
            if selected_speech_rows:
                matched_speech_indices.update(index for index, _ in selected_speech_rows)
                speech_frame_associations += len(selected_speech_rows)
                result["speech_frame_bindings"] = [
                    dict(declaration["frame_binding_evidence"])
                    for _, declaration in selected_speech_rows
                ]
                fusion = fuse_card_evidence(
                    _observed_hands(result),
                    [declaration for _, declaration in selected_speech_rows],
                    layout_suggestions=_layout_suggestions(result),
                )
                result["speech_fusion"] = fusion
                result["fused_deal"] = fusion["deal"]
                speech_fusion_records += 1
                if fusion["status"] == "CONFLICT":
                    speech_conflict_frames += 1
                elif fusion["status"] == "REVIEW":
                    speech_review_frames += 1
        records.append(result)
        if result["deal"] is not None:
            recognized_frames += 1
            if (result["deal"].get("derivations") or []):
                derived_fourth_hand_frames += 1
        if result["status"] == "CONFLICT":
            conflict_frames += 1

    output_path = root / (
        "bridge_positions_profiled_shadow.jsonl" if profiled_shadow else "bridge_positions.jsonl"
    )
    output_path.write_text(
        "".join(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n" for record in records),
        encoding="utf-8",
    )
    unmatched_speech_declarations = len(unbound_speech)
    unbound_speech_reasons = dict(sorted(Counter(
        str(item.get("reason") or "UNKNOWN") for item in unbound_speech
    ).items()))
    if compatibility_mode:
        summary = {
            "status": "REVIEW" if conflict_frames else "COMPLETED",
            "job_id": manifest.get("job_id"),
            "source_fingerprint": manifest.get("source_fingerprint"),
            "input_frames": len(frames),
            "output_records": len(records),
            "recognized_frames": recognized_frames,
            "conflict_frames": conflict_frames,
            "derive_fourth_hand": False,
            "derived_fourth_hand_frames": derived_fourth_hand_frames,
            "output": output_path.name,
        }
    else:
        summary = {
            "status": (
                "SHADOW_REVIEW"
                if profiled_shadow and (
                    conflict_frames
                    or speech_conflict_frames
                    or speech_review_frames
                    or unmatched_speech_declarations
                )
                else "SHADOW_COMPLETED"
                if profiled_shadow
                else "REVIEW"
                if conflict_frames
                else "COMPLETED"
            ),
            "vision_engine": "native",
            "detectors": list(vision.detector_names),
            "legacy_old_bbo_enabled": bool(allow_legacy_old_bbo),
            "profiled_challenger_enabled": profiled_shadow,
            "result_scope": "SHADOW_ONLY" if profiled_shadow else "CANONICAL_PIPELINE_INPUT",
            "canonical_promotion_allowed": False,
            "frame_evidence_schema": FRAME_EVIDENCE_SCHEMA if evidence_bundle_count else None,
            "frame_evidence_bundle_count": evidence_bundle_count,
            "full_deal_validation_stage": "bridge_vision.multiframe",
            "job_id": manifest.get("job_id"),
            "source_fingerprint": manifest.get("source_fingerprint"),
            "input_frames": len(frames),
            "output_records": len(records),
            "recognized_frames": recognized_frames,
            "conflict_frames": conflict_frames,
            "derive_fourth_hand": False,
            "derived_fourth_hand_frames": derived_fourth_hand_frames,
            "speech_fusion_records": speech_fusion_records,
            "speech_review_frames": speech_review_frames,
            "speech_conflict_frames": speech_conflict_frames,
            "speech_declarations_input": len(speech),
            "speech_declarations_matched": len(matched_speech_indices),
            "speech_unmatched_declarations": unmatched_speech_declarations,
            "speech_unmatched_reasons": unbound_speech_reasons,
            "speech_frame_associations": speech_frame_associations,
            "speech_frame_binding_schema": SPEECH_FRAME_BINDING_SCHEMA,
            "speech_multi_frame_associations": 0,
            "output": output_path.name,
        }
    summary["pbn_outputs"] = export_frame_pbns(
        root, records, source_metadata=(
            {**manifest, "video_title": video_title} if video_title is not None else manifest
        ), diagnostics_file=output_path.name,
        provenance_by_record_sha256=pbn_provenance_by_record_sha256,
    )
    summary_path = root / (
        "bridge_positions_profiled_shadow_summary.json"
        if profiled_shadow
        else "bridge_positions_summary.json"
    )
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("job_dir", type=Path)
    parser.add_argument("--video-title", help="Actual video title; otherwise use manifest metadata or explicit UNKNOWN_TITLE")
    parser.add_argument(
        "--allow-legacy-old-bbo",
        action="store_true",
        help="explicitly enable the old layout-specific BBO compatibility parser",
    )
    parser.add_argument("--lesson-review", type=Path, metavar="JOB_JSON",
                        help="Offline linked review only. job_dir is the private output directory.")
    parser.add_argument("--panel-audit", action="store_true",
                        help="Frame-only diagnostic; requires --lesson-review and a calibrated layout")
    parser.add_argument("--sequence-audit", type=Path, metavar="JOB_JSON",
                        help="Offline table continuity and final trick checks")
    parser.add_argument("--lesson-continuation", type=Path, metavar="JOB_JSON",
                        help="Offline hypothetical play, independent of results")
    parser.add_argument("--dds-library", type=Path, help="Optional pinned local solver")
    parser.add_argument("--voice-audit", type=Path, metavar="JOB_JSON",
                        help="Local two-voice candidates, never authorship")
    args = parser.parse_args()
    if args.voice_audit:
        if any((args.sequence_audit, args.lesson_review, args.panel_audit, args.video_title,
                args.allow_legacy_old_bbo, args.lesson_continuation, args.dds_library)):
            parser.error("Use voice audit separately")
        from tools.lesson_voice_audit import run
        print(json.dumps(run(args.voice_audit, args.job_dir)))
        return
    if args.lesson_continuation:
        if args.sequence_audit or args.lesson_review or args.panel_audit or args.video_title or args.allow_legacy_old_bbo:
            parser.error("Use continuation separately")
        from bridge_contracts.lesson_continuation import run
        print(json.dumps(run(args.lesson_continuation, args.job_dir, args.dds_library)))
        return
    if args.dds_library:
        parser.error("--dds-library requires --lesson-continuation")
    if args.sequence_audit:
        if args.lesson_review or args.panel_audit or args.video_title or args.allow_legacy_old_bbo:
            parser.error("Use sequence audit separately")
        from bridge_contracts.lesson_sequence import audit
        print(json.dumps(audit(args.sequence_audit, args.job_dir), sort_keys=True))
        return
    if args.panel_audit and not args.lesson_review:
        parser.error("--panel-audit requires --lesson-review")
    if args.lesson_review:
        if args.video_title or args.allow_legacy_old_bbo:
            parser.error("Do not mix lesson review with detector overrides")
        if args.panel_audit:
            from tools.lesson_panel_audit import save_audit
            print(json.dumps(save_audit(args.lesson_review, args.job_dir), sort_keys=True))
            return
        from tools.bridge_lesson_review import publish
        print(json.dumps(publish(args.lesson_review, args.job_dir), sort_keys=True))
        return
    summary = process_job_frames(
        args.job_dir,
        allow_legacy_old_bbo=args.allow_legacy_old_bbo,
        video_title=args.video_title,
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
