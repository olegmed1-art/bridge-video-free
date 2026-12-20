# Optional offline voice review 0.4.5

Run python -B -m tools.bridge_video_positions NEW_DIR --voice-audit clips.json.
The clips manifest is a JSON object with source_sha256 and an ordered clips array.
Each item has a unique id, sha256, start_ms, end_ms. Use a sibling id.wav file
(PCM16, mono, 16 kHz, 0.25–60 s). Check source/clip provenance separately.
Original ASR and gameplay remain immutable. No full transcription is run.

This is a triage pass for recordings with two acoustically distinct registers.
Every 250 ms it marks pitched evidence in one of two bands. Low-energy,
ambiguous and mixed frames can be withheld. A phonetic or intonation change
can look like a speaker change. Two simultaneous voices may sound like one.
Mixed evidence does not establish overlap. Neither cluster implies an identity
or a role. Labels are recording-local and are not reusable voice profiles.
The code never identifies people, stores voice templates or assigns actions.

For evaluation, keep a separate human transcript. On each independently
reviewed turn sum candidate band durations by intersection with the turn.
Require at least 350 ms and 25% of the turn to be assigned, and 75% agreement
among assigned durations. Count abstentions separately. Exclude overlaps,
interjections without reliable assignment and unknown speakers from binary
agreement; report them separately. These are turn-level comparisons on
selected windows, not end-to-end diarization accuracy or a test of identity.
A role requires conversational evidence and review. Never turn the complement
of one known speaker into another person or assign a click from the audio.
Only carry reviewed quotes into lesson notes. Keep candidate data separate.

Optional segments array contains index, start and end (integer milliseconds).
Each time window links all intersecting segment IDs, including a shared
segment across multiple turns. This establishes timing only. No text is copied.
