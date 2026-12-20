"""Diagnostic only. No launch tickets, queue claims or production connections."""
import json
import os
import sys
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from bridge_worker_3_1_free import stable_job_id
from database import run_checkpoint_persistence as cp
from test_video_staging_postgres import dsn
from test_shared_source_registration_postgres import TABLES


def test_worker_start_before_ingestion(dsn, monkeypatch, capsys):
    # Only the transport seam changes. Use the existing migration principal.
    def connect(target, **kwargs):
        assert target == dsn
        conn = psycopg.connect(dsn, **kwargs)
        conn.execute("SET SESSION AUTHORIZATION bridge_school_worker_principal")
        assert conn.execute("SELECT session_user=current_user AND current_user="
                            "'bridge_school_worker_principal'").fetchone() == (True,)
        conn.commit()
        return conn

    def normalize(raw):
        assert raw == "disposable-only"
        return dsn

    def snapshot():
        with psycopg.connect(dsn) as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return {t: c.execute(f"SELECT to_jsonb(r)::text FROM public.{t} r ORDER BY 1").fetchall()
                    for t in TABLES + ("run_checkpoint_event",)}

    for key in list(os.environ):
        if key.startswith(("BRIDGE_", "GITHUB_")):
            monkeypatch.delenv(key)
    file_id = "Synthetic_" + uuid4().hex
    job = stable_job_id("drive", file_id)
    assert len(job) == 32
    monkeypatch.setenv("BRIDGE_JOB_ID", job)
    monkeypatch.setenv("BRIDGE_ORIGINAL_SOURCE_DRIVE_ID", file_id)
    monkeypatch.setenv("BRIDGE_REQUESTED_ALGORITHM_REVISION", "3.1-free-r26.3")
    monkeypatch.setenv("BRIDGE_PERSIST_DATABASE", "true")
    monkeypatch.setenv("BRIDGE_WORKER_DATABASE_URL", "disposable-only")
    monkeypatch.setattr(cp, "normalize_dsn", normalize)
    monkeypatch.setattr(cp, "psycopg", SimpleNamespace(connect=connect))
    before = snapshot()
    with connect(dsn) as c:
        privileges = c.execute("""
          SELECT has_table_privilege('public.ingestion_run','INSERT'),
                 has_table_privilege('public.ingestion_run','UPDATE'),
                 has_table_privilege('public.run_checkpoint_event','INSERT'),
                 has_function_privilege('public.record_run_checkpoint(text,uuid,text,text,jsonb,text,jsonb)','EXECUTE'),
                 has_function_privilege('video_queue.claim_job(text,integer,text,text)','EXECUTE')
        """).fetchone()
        assert privileges[:4] == (True, True, False, True)
        assert c.execute("SELECT count(*) FROM public.ingestion_run WHERE ingestion_run_id=%s",
                         (cp.ingestion_run_id(job),)).fetchone() == (0,)
        with pytest.raises(psycopg.errors.RaiseException, match="checkpoint target run does not exist"):
            c.execute("SELECT public.record_run_checkpoint('ingestion',%s,'worker_start','started')",
                      (cp.ingestion_run_id(job),))
        c.rollback()
    observations = []
    for stage in ("worker_start", "process_job"):
        monkeypatch.setattr(sys, "argv", ["database/run_checkpoint_persistence.py",
                                         "--stage", stage, "--state", "started"])
        monkeypatch.delenv("BRIDGE_CHECKPOINT_STRICT", raising=False)
        assert cp.main() is None
        message = json.loads(capsys.readouterr().out)
        assert message == dict(stage="RUN_CHECKPOINT", status="FAILED", error_class="RuntimeError")
        monkeypatch.setenv("BRIDGE_CHECKPOINT_STRICT", "true")
        with pytest.raises(RuntimeError, match="^CHECKPOINT_TARGET_MISSING$"):
            cp.main()
        assert json.loads(capsys.readouterr().out) == message
        assert snapshot() == before
        observations.append(stage)
    print("worker privileges (insert run, update run, insert event, RPC, claim)", privileges)
    print("no target", observations, "default FAILED/normal return, strict CHECKPOINT_TARGET_MISSING",
          "unchanged tables", len(before))
