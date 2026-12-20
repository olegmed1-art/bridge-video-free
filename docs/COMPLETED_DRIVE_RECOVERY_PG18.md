# Completed Drive job recovery • review only

Parent a42ad48bbe99c81b1861cd35936054a44e74c7b8. No changes to pinned delivery code, workflows, schema, credentials, grants or production state.

## Evidence

On disposable PostgreSQL 18.4 with 144 unchanged migrations, use the isolated video_rehearsal owner DSN required by tests/test_video_staging_postgres.py. Supply PyMuPDF and the test dependencies. From the repository root run `python -m pytest -q -s tests/test_completed_drive_recovery_pg.py`. Do not point this test at any shared instance. Use an otherwise idle test database. The DSN fixture requires a loopback host, port 55433, database video_rehearsal and user rehearsal_owner. Only the test redirects the production-only DSN validator to that connection and assumes the actual migration worker principal for all three writer sessions. The normal worker login is untested. Synthetic Drive search/download returns a real in-memory PDF with embedded JSON and checked hashes. The fault replaces only the first invocation of the identity function with an exception after the real result helper has returned. No mocks for SQL, commits, rollback, publication decision or checkpoint. No external Drive traffic, optional knowledge staging, ASR or private data.

The original retry failed with SQLSTATE 42501 on direct checkpoint INSERT. Migration 0046 explicitly revokes it. Its authorized record_run_checkpoint function also updates ingestion_run.checkpoint, so preserve the technical report locator and validate job and source before calling. An RPC-only rehearsal produced two checkpoints and changed source_identity.last_seen_at on the second retry. The candidate retains the existing binding for identical non-null job metadata. It reuses only an exact latest database_persist completion under the same transaction advisory lock as the RPC. Progress and failures remain append-only. A new workflow attempt with changed runtime evidence can add a new observation.

Final synthetic job synthetic-shared-video-6560bed6e7024a5ca352ef3ca5d42e03. Source UUID 91c4f9bb-5876-5a87-bf88-ce7da9133336. Event UUID ee8a8469-9175-58e9-8349-3c80e3feb3a1.

| Observation via new read-only connection | Writer PIDs | Result | Native link | Event | Completion | Published |
|---|---|---:|---:|---:|---:|---:|
| fault after T1 | 5600 | 1 | 0 | 1 | 0 | 0 |
| first replay T1/T2/T3 | 5602/5603/5604 | 1 | 1 | 1 | 1 | 0 |
| exact replay T1/T2/T3 | 5606/5607/5608 | 1 | 1 | 1 | 1 | 0 |

T1 commits result, technical ingestion_run status completed, domain event and pending outbox. That status is distinct from a completed database_persist receipt. T2 commits native identity. Publication authorization is blocked by the producer. No publisher call or delivery. T3 commits the procedure result and its projection. After the second replay all rows observed in 34 tables and the returned result were equal, including timestamps and the original locator. This compares row values, not PostgreSQL physical tuple versions or sequences. The test additionally checks repeated progress, failure readback, wrong source rejection and missing run rejection. One recovery test passed. On fresh independent clusters 90 shared writer tests and 46 video staging, resume and generation tests passed.

## Potential writers to drain

Static inventory of tracked SQL, Python, shell and Actions calls, not a list of live processes. Before any rollout freeze new admission and retries, drain all in-flight writers against the same database and check deployed versions, old worktrees, schedules and actual sessions independently.

* database/book_source_operator.py calls database/book_source_reconciliation.py for source, asset and source_asset. Include direct reconciliation callers. Book world publication reads identity evidence. Missing-source registration remains unavailable through the operator.
* database/video_result_persistence.py uses database/source_registration.py and writes asset and source_asset. bridge_neon_persistence.py subsequently calls database/source_identity_persistence.py. Include direct helper clients and database/backfill_video_results.py (database-backfill-ai-done.yml), database/runtime_worker_persistence_smoke.py (database-worker-runtime-smoke.yml).
* Direct job routes include bridge-video-3.1-free.yml, bridge-video-3.1-server.yml through ops/run_bridge_video_oracle_legacy_remote.sh, video-r25-{3,4}-sunday-good-e2e.yml, video-r25-6-two-lesson-e2e.yml and video-r25-{12,13}-production-candidate.yml. Include run_master_3_1_free_semantic.py and its _v2 variant and bridge_runtime_hardening_r25_{3,8,9,10,11}.py call or wrapper chains, including pinned copies on other releases.
* database/tournament_facts_importer.py registers source and native identities via tournament-facts-import.yml or CLI. tools/tournament_pilot/rehearsal.py inserts a synthetic source directly and must remain isolated.
* Keep test fixtures, administrative SQL, migrations, dynamic importers, backups being restored and ad hoc writers outside the release window. In particular verify targets of ops/oracle_light_{candidate,fresh_candidate}_restore.py. Static inspection cannot exclude external SQL or establish which clients are running. No production inspection was performed.

## Still blocked

The protected workflow bridge-video-3.1-free.yml calls process_job started before ingestion_run exists on a fresh job. The procedure requires an existing target. This test reproduces CHECKPOINT_TARGET_MISSING there. A separate design must place pre-ingestion observations in an approved lifecycle or create a validated run before the first checkpoint and explicitly transition it at T1. Do not synthesize an empty completed run or ignore the exception. This branch covers the completed-job entry only. Separate review is required for release pins, mixed versions, barrier load, the private r25.13 fixture and the real login. Revert as a unit with writers drained. No data rewrites.
