# Source registration order • PostgreSQL 18.4 • review only

Base `dda4b8368ebb216f4f44e126d0bcab039b82b4af`. The shared protocol and book writer already exist there. Reused the three writer diffs, API packaging entries and unmodified 90-case suite from PR #2170 at `f8f87f318d5a4582829354aab04fa7dff9ee56fc`. Added a school check for standalone identity writes and a separate two-order race probe. Book-only PostgreSQL tests and fixture delta come from `1ce8841640f82728c4a9437cbc0c2f8f031f48c8`. No migrations, production workflow edits, access changes or retry loop.

## Protocol

Use READ COMMITTED. Lock public.source in SHARE ROW EXCLUSIVE mode before writing application data or acquiring advisory or row locks. Validate the Drive ID without coercion. Validate UUID, active source, school, applicable type and known aliases including provider keys. Leave the stored locator and owner intact. An already writing outer transaction must have acquired the source barrier first. Book reconciliation still needs an idle connection. The video wrapper's result and native identity steps remain separate transactions. Each checks identity under the barrier. A later failure cannot roll back an earlier commit.

## Measured on synthetic data

Two writers on distinct backend PIDs and a read-only observer of blocking and table counts. Pause after the first contested SQL succeeds. Wait for pg_blocking_pids and Lock in pg_stat_activity, then release. No injected SQL errors. Before the change, book held source and needed asset while video held asset and needed source. PostgreSQL reported these waits in both directions.

| First writer | Before, holder/waiter | First lock | SQLSTATE | Same final probe on base |
|---|---|---|---|---|
| book | 5272/5274 | source | 40P01 | 5269/5271, 40P01 |
| video | 5283/5285 | asset | 40P01 | 5280/5282, 40P01 |

After the change both reach source first. All 40 trials passed, ten per order and outcome. Twenty commit pairs, twenty rollback/commit pairs. Longest measured concurrent portion 0.180 s, bound 12 s, suite process limit 120 s. Zero deadlocks in the candidate PostgreSQL log. Rollback uses actual book dry_run or video rollback. Compare count deltas across 33 tables to a standalone survivor, require zero aliases for the aborted writer and one per commit, repeat each committed input and check no growth. Counts do not prove byte equality of every field. Separate tests check retained identities, title and locator, interruption and rollback. The 41st probe rejects an exact UUID and locator owned by a different school.

The same 90 test IDs ran before and after. All 41 previous passes stayed green. Of the 49 failures, zero required changing a test or retiring an interface.

| Group | Count | Breakdown |
|---|---:|---|
| Locking | 9 | one deadlock, two missing serialization checkpoints or waits, four prior application/advisory locks, one prior DDL, one stale isolation level |
| Drive key syntax | 15 | fourteen video/tournament inputs and one standalone file-prefix ambiguity |
| Source identity | 25 | six other UUID aliases, four expected UUID with wrong school or locator, four retired/duplicate aliases, four provider-key collisions, four video/tournament meaning conflicts, two book/tournament conflicts, one standalone locator mismatch |

Two cross-school tests on base already failed late with trigger errors. The patch rejects them at registration. A red test does not necessarily mean a committed wrong owner. The companion TSV records each previously failing node and each race. Values are observations from local disposable clusters.

## Rehearsal

Use separate disposable loopback clusters with no product credentials, Python 3.12, psycopg 3 and the repository test dependencies. Never reuse a working database. Set BOOK_WORLD_PG_TEST=1 only for the book and shared suites.

1. On a fresh book_world_test at 127.0.0.1 port 5432 as postgres apply all 144 unchanged migrations with database/scripts/migrate.sh using only the temporary database URL. Unset DATABASE_URL before pytest. Run `timeout 120 python -m pytest -q -s tests/test_order_probe.py` and `timeout 120 python -m pytest -q tests/test_shared_source_registration_postgres.py`. Results 41 and 90 passed. To reproduce the old cycle copy just these two tests onto base and select `-k 0-commit` on the order probe.
2. On a separate empty book_world_test use the synthetic fixture instead of migrations. Run pytest on tests/test_book_{source_registration_postgres,world_postgres,source_operator,source_registration,source_identity,runtime_identity}.py in Bash. 179 passed including the interruption test also run separately. On another empty instance both canonical_v2 and canonical_v2_postgres passed all five tests.
3. On a separately migrated video_rehearsal at 127.0.0.1 port 55433 as rehearsal_owner use BRIDGE_VIDEO_REHEARSAL_DSN per tests/test_video_staging_postgres.py. All 37 passed including real writes, new-connection readback, repeated rollback, idempotent retry, lineage checks and blocked unregistered revision.
4. Video checkpoint, ASR, replay, evidence, staging, API packaging and publication tests gave 122 passes, two blocked hash checks and one skip. The private retained-fixture SHA, exact quote and PARTIAL assertions were not run. No real media was accessed. Extra persistence, resume and idempotency tests gave 28 passes with the same two obsolete r25.9 failures on both revisions. The old expectations require knowledge_status_matches_revision and the r25.9 adapter. Current production_evidence_contract instead checks CLEANUP_ACK, revision, output scope and the r26 adapter. All six current evidence tests passed. Running them together with r26_candidate_integration and NumPy 2.3.5 gives 31 passes and one selector failure on both revisions. The older selector returns WATCHDOG_STABLE_STATE at 3000 ms after a runtime patch. The candidate selector returns None. In isolation all 26 candidate tests passed.

## Release remains blocked

The existing outbox and semantic preflights reject the new video_result_persistence.py digest `1591ce5473bade885927b82b73dad09084f2251ef3eb10a0dea54c2644b30e68`. Keep this block pending independent review of the writer, source_identity_persistence and source_registration dependency pins and the protected checkpoint baseline. The book CLI still rejects missing-source creation. The migration worker can reconcile an existing reviewed source but cannot take the school row lock for creation. The expected privilege error and complete rollback were verified. No live worker login, book admission or publication was tested.

Before promotion check all external writers and existing conflicts, pause admissions, drain legacy writers, then rehearse the reviewed set together. The transaction-wide table barrier serializes participating writers across unrelated sources. Sustained throughput and mixed-version safety are unproven. To withdraw this candidate discard the review branch. For any future rollback drain writes first, restore the reviewed set together, and keep conflicting paths paused. Never reverse identity data or resume competing old writers automatically.
