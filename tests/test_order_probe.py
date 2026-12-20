"""Run in a disposable, fully migrated book_world_test. No live connector."""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
import time

import psycopg
import pytest

import test_shared_source_registration_postgres as shared
from test_shared_source_registration_postgres import local_dsn


pytestmark = shared.pytestmark


def rollback_writer(conn, kind, value):
    if kind == "book":
        bundle, receipt, args = value
        shared.reconcile_book_source_asset(conn, bundle, receipt, dry_run=True, **args)
    else:
        shared.persist_video_result_on_connection(conn, *value, rollback=True)
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def run_order(dsn, first, abort):
    """Pause the first actual writer at its first contested table."""
    book, video = shared._book(dsn), shared._video(dsn)
    writers = {"book": (shared._book_call, book), "video": (shared._video_call, video)}
    second = "video" if first == "book" else "book"
    ids = {k: Queue() for k in writers}
    ready, release = Event(), Event()
    before = shared._snapshot(dsn)
    held = []

    def pause(query):
        sql = " ".join(query.lower().split())
        if held or not sql.startswith(("lock table public.source in share row exclusive mode",
                                       "insert into public.asset ")):
            return
        held.append("source" if sql.startswith("lock") else "asset")
        ready.set()
        assert release.wait(8)

    def execute(kind):
        writer, value = writers[kind]
        try:
            with shared._connect(dsn, pause if kind == first else None) as conn:
                ids[kind].put(conn.info.backend_pid)
                if kind == first and abort:
                    rollback_writer(conn, kind, value)
                    return "rollback"
                writer(conn, value)
            return "commit"
        except psycopg.errors.DeadlockDetected as exc:
            return exc.sqlstate

    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(execute, first)
        try:
            holder = ids[first].get(timeout=3)
            assert ready.wait(4)
            b = pool.submit(execute, second)
            waiter = ids[second].get(timeout=3)
            assert holder != waiter
            shared._wait_blocked(dsn, waiter, holder)
            assert shared._snapshot(dsn) == before
        finally:
            release.set()
        result = [a.result(timeout=15), b.result(timeout=15)]
    elapsed = time.monotonic() - start
    after = shared._snapshot(dsn)
    print("pair", first, held[0], holder, waiter, result, round(elapsed, 3), flush=True)
    assert elapsed < 12
    assert result == ["rollback" if abort else "commit", "commit"]
    assert after["source"] - before["source"] == (1 if abort else 2)
    keys = {"book": book[0]["source"]["locator"].split("/")[-2],
            "video": video[0]["source"]["driveId"]}
    for kind in writers:
        rows = shared._aliases(dsn, keys[kind])
        assert len(rows) == (0 if abort and kind == first else 1)
    if abort:
        # Compare all tracked table counts to a lone survivor with fresh IDs.
        alone = shared._book(dsn) if second == "book" else shared._video(dsn)
        before_alone = shared._snapshot(dsn)
        shared._run(dsn, writers[second][0], alone)
        after_alone = shared._snapshot(dsn)
        for table in after:
            assert after[table] - before[table] == after_alone[table] - before_alone[table], table
        with shared._connect(dsn) as conn:
            rollback_writer(conn, first, writers[first][1])
        assert shared._snapshot(dsn) == after_alone
        after = after_alone
    for kind in writers:
        if not (abort and kind == first):
            shared._run(dsn, *writers[kind])
    assert shared._snapshot(dsn) == after


@pytest.mark.parametrize("first", ["book", "video"])
@pytest.mark.parametrize("abort", [False, True], ids=["commit", "rollback"])
@pytest.mark.parametrize("iteration", range(10))
def test_order(local_dsn, first, abort, iteration):
    run_order(local_dsn, first, abort)


def test_standalone_rejects_same_uuid_and_locator_in_other_school(local_dsn):
    other, file_id = shared.uuid4(), "SyntheticOwner_" + shared.uuid4().hex
    source_id = shared._expected_source_id(file_id)
    with psycopg.connect(local_dsn) as conn:
        conn.execute("INSERT INTO public.school(school_id,stable_name) VALUES(%s,%s)",
                     (other, "synthetic-school-" + other.hex))
    shared._seed_source(local_dsn, source_id=source_id, school_id=other,
                        locator="gdrive:file:" + file_id, source_type="lesson_video",
                        title="Synthetic foreign source")
    before = shared._snapshot(local_dsn)
    with pytest.raises(ValueError, match="^SOURCE_REGISTRATION_CONFLICT$"):
        shared._run(local_dsn, shared._drive_identity_call, file_id)
    assert shared._snapshot(local_dsn) == before
    with psycopg.connect(local_dsn) as conn:
        assert conn.execute("SELECT school_id FROM public.source WHERE source_id=%s",
                            (source_id,)).fetchone() == (other,)
