# Worker start boundary • diagnostic only

Parent `4d6c6066de4227b44286f9b17dd82410fb8d5f4b`. No product code, migration, grant, workflow or pin changes. This branch does not admit a job or start a pipeline.

## Reproduction

Use a fresh, otherwise idle PostgreSQL 18 video_rehearsal on loopback port 55433 with the unchanged migrations, rehearsal_owner and explicit BRIDGE_VIDEO_REHEARSAL_DSN from tests/test_video_staging_postgres.py. Run from the repository root with the test dependencies including PyMuPDF.

```sh
python -m pytest -q -s tests/test_worker_start_boundary_pg.py tests/test_completed_drive_recovery_pg.py
```

On PostgreSQL 18.4 with 144 migrations both diagnostics passed in 2.21 s. Transport only was adapted to loopback. Writer connections used the migration principal bridge_school_worker_principal. No production login, real file, job claim or approval. The synthetic identifier matches the Drive ID derivation. No existing ingestion target was supplied.

* Actual privileges were INSERT and UPDATE on ingestion_run, no INSERT on run_checkpoint_event, EXECUTE on record_run_checkpoint and video_queue.claim_job. The checkpoint RPC rejected the missing target. The claim function was never invoked.
* database/run_checkpoint_persistence.main() with the worker_start and process_job started arguments printed FAILED and returned normally by default. With BRIDGE_CHECKPOINT_STRICT=true both raised CHECKPOINT_TARGET_MISSING. New read-only connections found 34 application tables unchanged. This diagnoses missing targets, not rejection by a working authorization gate.
* Separate completed-job regression used synthetic job synthetic-shared-video-da74fc767e274f779e5bb05c235a9362. Source UUID 0e09aecd-9407-5740-b352-ec482f6e3f0a and event bb4ebe63-28b5-5890-8cb4-a421f958957b stayed fixed. Interruption left one technical result and one pending event, zero links and zero completion receipts. Recovery added one native link and one completion. Exact replay changed zero tables. This is not a fresh admitted start.

## Why a local INSERT would be unsafe

1. .github/workflows/bridge-video-3.1-free.yml lines 90–185, 224–259 and 305 resolve a request and optionally check the source-derived job ID. check_completed_job.py checks a terminal receipt. The first checkpoint is worker_start at 259, before Drive OAuth preflight and the free guard. process_job is later. No independent authorization for the current source revision, attempt and public persistence is passed to the CLI. The publication digest guard at 196–222 remains an independent earlier release blocker. This diagnostic calls the checkpoint entry directly and does not run or bypass that workflow.
2. database/run_checkpoint_persistence.py lines 33–50, 99–110 and 223–249 derive the run UUID from job ID, require an existing row, and default to non-strict error reporting. database/migrations/0046_meta_reliability_core.sql lines 194–268 require that target even for started. The RPC updates its checkpoint projection only. The general table grants in 0005_runtime_roles.sql do not identify an admitted job.
3. database/video_result_persistence.py lines 397–435 checks algorithm registration at result time and inserts completed ON CONFLICT DO NOTHING. Pre-creating a running row alone would leave it running. Revisions of one Drive ID share a job ID. An earlier completed row cannot establish permission for a new revision.
4. database/migrations/0056_universal_video_queue.sql lines 49–62 and 305–386 enforce SHADOW_REVIEW_ONLY and false database_persistence_allowed. claim_job can mutate queue state and select a different job. The proposal in database/video_one_job_staging_admission.py is for staging. universal_video/private_one_job_entrypoint.py explicitly separates private queue processing from these public writers. Do not use either as a public-run authorization.

## Minimal reversible design for review only

Identify an existing trusted issuer for an exact public technical run. Require independent evidence binding school, Drive ID, immutable source revision and digest, job ID, processing revision, generation, allowed operation, active attempt and expiry. If no such verifiable source exists, define a separate reviewed admission interface before implementing any writes. Do not grant public write authority to the shadow queue.

For a proven authorization only, a bounded begin operation must revalidate it under a per-run transaction lock, check the registered algorithm and school, create only a running ingestion target and call the existing checkpoint RPC atomically. Never create a source at start. Reject mismatches or prior terminal results. Preserve exact retries, record failures without publishing, and require a newly authorized attempt for restart. At actual result commit, use the existing source-first lock order, recheck binding and conditionally move the same running row to completed in the result transaction. Reject stale attempts. A test must cover concurrent starters and successful and failed replay across revisions. Use strict failure reporting before any work. If an enforceable DB boundary is needed, review narrow functions and the existing broad DML capability together. No role expansion is indicated by the missing target itself.

Keep this path disabled until reviewed. Drain outstanding attempts before rollback. Retain immutable history and reconcile in-flight rows without manufacturing a terminal result. No schema migration was applied beyond the unchanged disposable test baseline.
