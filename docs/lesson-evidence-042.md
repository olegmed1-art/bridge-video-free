# Lesson decision review 0.4.2

Opt-in, offline evidence export on top of the 0.4.1 panel branch.
The base lesson format stays at 0.4.0. No recognizer, panel thresholds,
queue, student view, corpus or grading rules change.

Run `python -m tools.bridge_video_positions OUT --lesson-review JOB.json`.
Omit `decision_review` to retain the legacy schema. An empty array emits
the validated actions only. The graph appears in school.json and in the
checksummed decision-graph.json. The run digest covers the inputs,
annotations and graph code. To roll back use the previous branch and job
without the optional key, in a separate output directory.

Each item identifies board, attempt, trick, seat and segment. Supply
about_board, about_attempt and relation (advice, alternative, explanation,
agreement or comment). proposed_card is rank first. For reviewed links,
see the synthetic fixture in tests/test_lesson_decisions.py. The review
binds the linked and sequence ZIP hashes, the exact quote, meaning_basis,
played_card, seat, trick, public_sequence, position_basis, visibility and
two table frames before_ms and played_ms. The annotated player_view in
the sequence must point to the before frame. A pair agreement also
requires pair_scope. The view is an observation with its own scope.
The full deal is never copied into that field by inference.

The three edge levels are frame_and_meaning (human-reviewed evidence),
temporal_candidate (within five seconds only) and unconfirmed. A positive
link needs a matching quote and reviewer assessment. The code checks
binding and timing but cannot establish the truth of a review or identify
a speaker. A card window is an interval, not a timestamp of a click.
Unknown, partial or overlapping evidence never proves independent choice.
A discard means playing off suit in a legal sequence. A proposed card,
a recorded card and a replay are distinct.

An optional replay object binds a later action on the same board with
the same decision prefix, the exact return_ms boundary, played_ms,
played_card and a separate quoted reference with meaning_basis. Without
verified timing, or across a speech gap, the replay stays unconfirmed.
Scores and ranges are separate. Vulnerability and scoring format remain
null because the current adapter has no validated source for them.

Run `python -B -m unittest discover -s tests -p 'test_*lesson*.py'`.
Use only synthetic inputs in the repository. Independent acceptance on
private evidence is required before any operational promotion.
