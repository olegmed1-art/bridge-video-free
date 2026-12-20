# Offline continuity audit 0.4.3

Run `python -B -m tools.bridge_video_positions OUT --sequence-audit observations.json`.
The additional, mutually exclusive CLI path consumes sampled observations
before the old count filters. Never feed it only prefiltered complete tricks.
It supersedes the isolated prototype's raw-count reset and minimum four
cards filter for this review. The existing lesson export is unchanged.

Input consists of source_sha256, revision and lines. Each line has a unique
context (board and attempt), declarer, contract, full hands and time-ordered
frames. Frames carry the same context, ms, hash, hands, center, previous,
counter in NS/EW order and axis. Cards are rank first. See the synthetic CLI
fixture. The caller verifies the archive and frame identities. A supplied hash
alone is not authentication. Only pass independent, checked external panel
annotations via reviewed_panel and review_basis. A reviewed_center annotation
requires three preceding center cards, complete hand deltas and exact score.
It cannot supply the last trick. Keep original readings intact.

A recovery of two or more hand labels remains ambiguous until supported by a
stable partial center, compatible counter, previous panel, short time span,
no return of played cards and an exact subsequent legal settlement. Conflicts
stop the line. After twelve legal tricks, empty hands are allowed only with
an observed final lead, four legal remaining cards and a separate matching
panel and oriented counter. The verification concerns the displayed sequence,
not acceptance of a claim or attribution of a score to a person. Partial
rewinds inside an unfinished trick must still be reviewed separately.
The caller selects attempt boundaries. This module neither detects every
boundary nor certifies a gapless video. Run the synthetic regression suite
before promotion. Roll back by using the 0.4.2 entry without this option.
