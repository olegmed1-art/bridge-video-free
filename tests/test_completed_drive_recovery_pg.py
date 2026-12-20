"""Disposable loopback only. Real producer and PostgreSQL, synthetic Drive transport."""
from hashlib import sha256
import json
import os
from types import SimpleNamespace

import psycopg
import pytest

import bridge_neon_persistence as entry
from database import run_checkpoint_persistence as checkpoints
from database import source_identity_persistence as identity
from database import video_result_persistence as video
from test_shared_source_registration_postgres import _video, TABLES
from test_video_staging_postgres import dsn


class InterruptedAtIdentity(Exception):
    pass


def test_drive_job_interrupted_after_result(dsn, monkeypatch):
    import fitz
    master, done = _video(dsn)
    job = master["job_id"]
    file_id = master["source"]["driveId"]
    master["transcript"] = [dict(start=0.0, end=1.0, text="Synthetic speech")]
    raw = json.dumps(master).encode()
    with fitz.open() as doc:
        doc.new_page()
        doc.embfile_add("master_analysis.json", raw)
        pdf = doc.tobytes()
    done.update(job_id=job, status="AI_DONE", algorithmRevision=master["algorithmRevision"])
    done["masterPdf"].update(sha256=sha256(pdf).hexdigest(), sizeBytes=len(pdf),
                             masterJsonSha256=sha256(raw).hexdigest())
    files = {"done": json.dumps(done).encode(), done["masterPdf"]["driveId"]: pdf}
    monkeypatch.setattr(entry.io, "search", lambda token, query: [{"id": "done"}])
    monkeypatch.setattr(entry.io, "download", lambda token, key, path: path.write_bytes(files[key]))
    for k in list(os.environ):
        if k.startswith(("BRIDGE_", "GITHUB_")):
            monkeypatch.delenv(k)
    monkeypatch.setenv("BRIDGE_JOB_ID", job)
    monkeypatch.setenv("BRIDGE_REQUESTED_ALGORITHM_REVISION", master["algorithmRevision"])
    monkeypatch.setenv("BRIDGE_ORIGINAL_SOURCE_DRIVE_ID", file_id)
    monkeypatch.setenv("BRIDGE_WORKER_DATABASE_URL", "loopback-rehearsal-only")
    sessions = []

    def normalize(value):
        assert value == "loopback-rehearsal-only"
        return dsn

    def connect(target, **kwargs):
        assert target == dsn
        conn = psycopg.connect(dsn, **kwargs)
        conn.execute("SET SESSION AUTHORIZATION bridge_school_worker_principal")
        assert conn.execute("SELECT current_user").fetchone() == ("bridge_school_worker_principal",)
        conn.commit()
        sessions.append((conn.info.backend_pid, kwargs["application_name"]))
        return conn

    for module in (video, identity, checkpoints):
        monkeypatch.setattr(module, "normalize_dsn", normalize)
        monkeypatch.setattr(module, "psycopg", SimpleNamespace(connect=connect))

    tables = TABLES + ("run_checkpoint_event",)
    def snapshot():
        with psycopg.connect(dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return {t: conn.execute(
                f"SELECT to_jsonb(t)::text FROM public.{t} t ORDER BY 1").fetchall()
                    for t in tables}

    def stop(*args, **kwargs):
        raise InterruptedAtIdentity()

    before = snapshot()
    # The migration RPC refuses a pre-ingestion checkpoint. Keep this
    # workflow limitation observable instead of fabricating a target run.
    with pytest.raises(RuntimeError, match="^CHECKPOINT_TARGET_MISSING$"):
        checkpoints.record_checkpoint("loopback-rehearsal-only", job_id=job,
                                      stage_key="process_job", checkpoint_state="started")
    assert snapshot() == before
    sessions.clear()
    def delta(label):
        current = snapshot()
        change = {t: [json.loads(row[0]) for row in current[t] if row not in before[t]]
                  for t in tables}
        assert all(set(before[t]) <= set(current[t]) for t in tables)
        for table in ("source", "source_asset", "analysis_run", "analysis_run_output",
                      "transcript", "domain_event", "outbox_message", "changeset"):
            assert len(change[table]) == 1, table
        event, outbox = change["domain_event"][0], change["outbox_message"][0]
        assert outbox["event_id"] == event["event_id"]
        assert outbox["published_at"] is None and outbox["status"] == "pending"
        assert event["event_position"] is None
        assert event["payload"]["publication_authorization_status"] == "blocked"
        assert change["changeset"][0]["status"] == "committed"
        source = change["source"][0]
        assert source["source_id"] == str(identity.drive_source_id(file_id))
        assert source["canonical_locator"] == "gdrive:file:" + file_id
        print(label, source["source_id"], event["event_id"],
              {t: len(change[t]) for t in ("analysis_run", "source_identity",
               "domain_event", "run_checkpoint_event")}, outbox["status"])
        return change

    with monkeypatch.context() as fault:
        fault.setattr(entry, "ensure_drive_source_identity", stop)
        with pytest.raises(InterruptedAtIdentity):
            entry.persist_completed_drive_job("synthetic")
    interrupted = delta("interrupted")
    assert len(sessions) == 1
    assert not interrupted["source_identity"] and not interrupted["run_checkpoint_event"]
    result = entry.persist_completed_drive_job("synthetic")
    recovered = delta("recovered")
    for t in tables:
        if t == "ingestion_run":
            old, = interrupted[t]
            new, = recovered[t]
            assert old["checkpoint"].items() <= new["checkpoint"].items()
            assert {**old, "checkpoint": new["checkpoint"]} == new
        elif t not in ("source_identity", "run_checkpoint_event"):
            assert interrupted[t] == recovered[t], t
    binding, = recovered["source_identity"]
    point, = recovered["run_checkpoint_event"]
    assert binding["source_id"] == result["source_id"] == interrupted["source"][0]["source_id"]
    assert binding["source_native_key"] == "google-drive:" + file_id
    assert binding["source_identity_id"] == point["details"]["source_identity_id"]
    assert point["details"]["changeset_id"] == result["changeset_id"]
    assert point["checkpoint_state"] == "completed" and point["stage_key"] == "database_persist"
    assert point["run_id"] == str(checkpoints.ingestion_run_id(job))
    assert result["outbox"]["publication_state"] == "BLOCKED_PENDING"
    repeat = entry.persist_completed_drive_job("synthetic")
    replayed = delta("replayed")
    print("sessions", sessions)
    print("changed", [t for t in tables if recovered[t] != replayed[t]])
    assert recovered == replayed
    assert result == repeat
    assert len(sessions) == 7 and len({pid for pid, _ in sessions}) == 7
    # The replay condition is scoped. Preserve subsequent progress and failure history.
    for n, state in enumerate(("progress", "progress", "failed"), start=2):
        receipt = checkpoints.record_checkpoint(
            "loopback-rehearsal-only", job_id=job, stage_key="process_job",
            checkpoint_state=state)
        assert receipt["sequence_no"] == n
    assert checkpoints.latest_checkpoint("loopback-rehearsal-only", job)["checkpoint_state"] == "failed"
    final = snapshot()
    monkeypatch.setenv("BRIDGE_ORIGINAL_SOURCE_DRIVE_ID", "OtherSource")
    with pytest.raises(RuntimeError, match="^CHECKPOINT_SOURCE_MISMATCH$"):
        checkpoints.record_checkpoint("loopback-rehearsal-only", job_id=job,
                                      stage_key="process_job", checkpoint_state="progress")
    assert snapshot() == final
