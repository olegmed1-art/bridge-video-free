# Offline continuation 0.4.4

Run `python -B -m tools.bridge_video_positions NEW_OUTPUT --lesson-continuation job.json`.
No frame reader, ASR, claim detection, skill publication or database access here.
The caller authenticates input and identifies the last stable state *before*
a boundary. Only use verified prefixes, never a proposed line or a highlight.
Use a different id and a separate prefix for every rewind, including a fork.

JSON lines array, one row per id. Fields: hands (13 rank-first cards per seat),
contract, declarer, prefix (chronological cards from opening lead including any
unfinished trick), next, axis NS_EW, score_ns_ew for completed tricks,
position_ms, boundary_ms, stop (undo/switch/cut/accepted/unknown).
Optional statement: line id in line, source reference in source, and numerical
declarer total in total. It is supplied by a reviewer, not inferred from time.
An agreement is numerical only. Even accepted is just boundary context.
Preserve the evidence and the job file alongside the resulting sidecar.
See tests/test_lesson_continuation.py for a synthetic example.

For <=3 tricks left, enumerate every legal outcome (no frequencies as odds).
For longer endings, an explicit --dds-library PATH enables the pinned Linux
x86-64 libdds.so from endplay 0.5.12, no auto-download. Otherwise abstain.
first_move_totals_optimal_after assumes best play by both sides thereafter.
optimal is a minimax total for declarer's side with all four hands visible.
The variation contains one such legal example. The first fixed cards of its
first trick have already appeared in the prefix. Replay checks winners and
score through trick thirteen. Exhaustive and solver values must agree where
both are used. Missing evidence, solver errors or contradictions do not create
a result. actual_result is always null, including after a verified claim.
Never import examples of possible play into an observed play log.
