# Linked lesson review 0.4.0

2026-12-20 · ASSURED · Offline candidate. No deployment, database, student delivery or canonical promotion. Omit the flag to use the existing Bridge Vision path. Keep the inputs, output folder and local model outside the repository. Never put recordings, names, identifiers or lesson material in fixtures or logs.

## Entry point

Use Python 3.11+ in the project environment. Paths in the local job are relative to the working directory. Choose a private, single-user filesystem supporting hard links. The input is trusted local operator metadata. No file in either archive is executed.

```sh
python -B -m tools.bridge_video_positions /private/out --lesson-review /private/job.json
python -B -m unittest discover -s tests -p 'test_linked_lesson.py'
```

Prepare a local job with these keys.

* `linked` and `linked_sha256` pin the complete upstream observation ZIP. It contains manifest.json, boards.json with source and version, position, ordered auction and timestamps per board, evidence.json with time-indexed frame hashes, and speech-index.json with the same source, audio fingerprint, transcribed segments in ms and review windows in seconds. Source includes id, rev, sha, size and title. Copy the independently checked source object and numeric version into the job. Do not let an untrusted upload choose its own pins.
* `sequence` and `sequence_sha256` pin a second ZIP when there is play evidence. Require checksums.sha256, sequence.json with exact source, drive_version, package_sha256, speech_sha256, observations, boundaries_ms and frames. Each referenced table image is bound by timestamp, name and SHA. See the synthetic fixture for a complete working example including all required fields.
* `attempts` maps opaque attempt IDs to board, start_ms, kind (first, replay, demonstration, changed or unknown), basis and counter_axis. Only enter NS_EW if confirmed. The optional panel_review field must match the independently reviewed sequence ZIP SHA. It records existing human checks of the prior trick and counter. It has no authorization effect. A confirmed rollback uses the attempt ID plus _rollback in boundaries_ms. Unknown attempts have no calculated outcome. A claim requires two separate frames, recorded acceptance and a consistent final scoreboard for this attempt. continuous_checked requires independent continuous coverage. Do not set it for a spot check.
* Optional annotations on each play carry controller, decider and player_view with frame_ms, basis and value. Speech annotations reference a segment ID with value, optional speaker and speaker_basis. links reference board, attempt, trick, seat, segment, kind and basis. All remain review-only. Keep screen observations separate from the player's actual knowledge. Temporal proximity alone never proves attribution or coaching.
* Optional layout reference-1500x888 plus profile and profile_sha256 enables local NumPy/Pillow cross-checks for the calibrated table only. The numeric glyph bank must match the sequence fingerprint. An unresolved rank is retained, with separately computed legal alternatives from the prior hand and any confirmed hand change. This is conditional reconstruction, not independent recognition of the full deck.
* Optional retry with task (zero-based index in checks.json speech), media, local model directory and model_sha256 for model.bin needs ffmpeg and faster-whisper already installed. Reads at most 12 seconds of a single marked audible interval for recognition, after checking the full local source digest. Two CPU threads, pitch-preserving tempo 0.85, beam 8, no downloads. Never joins damaged audio. The candidate never replaces the existing transcript. A gap in ASR timestamps does not prove missing audio.

The extractor and ASR stay upstream. No unattended capture, speaker identification, prior-trick OCR or claim detector is enabled. Candidate center changes identify repeated/vanishing cards but cannot authorize a completed trick. Verified prefix reconstruction uses the project's video contracts and legal replay, not estimated odds. If options diverge, record the time interval and stop scoring that branch. Retain later raw candidates. A separate attempt can proceed. Bounds describe possible trick counts only. A reported contract result cannot certify the scoreboard.

## Result and assurance

An atomic, content-addressed ZIP contains index.md, school.json, student.md, speech.txt, frame evidence, review-map.json, checks.json, skills-review.json, code fingerprints and member hashes. The whole ZIP is private, including the student draft. Review it before any distribution. The checkpoint saves the joined result before packaging. A restart checks the pins and checkpoint. Existing archives are checked and never overwritten. Input corrections get a different run ID. All files are local. A local checksum does not establish identity or permission.

Statuses are audio_only, partial_visual and linked_review_ready. A completed play line alone cannot establish audio completeness or teaching quality. Audio coverage remains unverified. Independent human review and a real continuous positive control are required before any promotion. Synthetic checks include a known thirteen-trick deal, uncertain cards, communication, accepted and insufficient claim evidence, rollback, corrupt inputs, duplicates and recovery. No live integration, paid service, real ASR retry or real continuous completion is claimed. Roll back by omitting the flag and retaining the original immutable packets.
