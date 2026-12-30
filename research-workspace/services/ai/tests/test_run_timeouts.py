"""Timeouts and cancel for evidence runs (pure Python; no database).

The live run is bounded four ways: each paper gets its own deadline inside the store phase (counted
from when its store starts, not from queueing), the whole store phase gets one budget, the whole
guarded run gets one deadline, and a running run can be cancelled. These tests prove each bound fires
quickly, with a tiny timeout or a hanging fake — never by waiting out the real 600s / 1800s / 7200s values.
The LIST_CHATS failed-inclusion change is covered by the database tests in test_chats_list_db.py.
"""
import asyncio
import time
from functools import partial
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app import evidence
from app.ingest import service as ingest_service
from app.ingest.download import PdfDownloadError
from app.ingest.embeddings import HashEmbedder
from app.ingest.service import IngestConfig, build_session_sources
from app.ingest.tokenizer import RegexTokenizer
from app.retrieval.models import Paper

CFG = IngestConfig(embedder=HashEmbedder(), tokenizer=RegexTokenizer())


class FakePool:
    """A pool that records statements; the source INSERT answers with a fresh id."""

    def __init__(self, row=None, conflict=False):
        self.row = row            # what fetchrow returns (a dict-like row, or None)
        self.conflict = conflict  # INSERT answers None: the DOI is already in the project
        self.executed = []        # (sql, args) in order

    async def fetchval(self, sql, *args):
        if "INSERT INTO sources" in sql:
            return None if self.conflict else uuid4()
        return None

    async def fetchrow(self, sql, *args):
        return self.row

    async def execute(self, sql, *args):
        self.executed.append((sql, args))
        return "UPDATE 1"

    def acquire(self):
        pool = self

        class _Conn:
            async def fetchval(self, sql, *args):
                return None

            async def executemany(self, sql, rows):
                pool.executed.append((sql, tuple(rows)))

            async def execute(self, sql, *args):
                pool.executed.append((sql, args))
                return "UPDATE 1"

            def transaction(self):
                class _Tx:
                    async def __aenter__(self):
                        return None

                    async def __aexit__(self, *exc):
                        return False

                return _Tx()

        class _Acquire:
            async def __aenter__(self):
                return _Conn()

            async def __aexit__(self, *exc):
                return False

        return _Acquire()


def run_updates(pool):
    """The evidence_runs UPDATEs _finish wrote: (status, error) per call."""
    return [(args[1], args[5]) for sql, args in pool.executed if "UPDATE evidence_runs" in sql]


async def hanging_download(*args, **kwargs):
    await asyncio.sleep(3600)


# ---- per-paper timeout in the store phase ------------------------------------------------------

def test_stalled_paper_times_out_and_the_phase_completes(monkeypatch):
    """A paper whose download never returns is recorded failed after its deadline, and the batch still
    returns results for the other papers instead of freezing on 'Stored N of M'."""
    monkeypatch.setattr(ingest_service, "download_pdf", hanging_download)
    pool = FakePool()
    papers = [
        Paper(title="Stalled", doi="10.1/stalled", abstract="Stalled abstract.",
              pdf_url="https://x.test/stalled.pdf"),
        Paper(title="Nothing", doi="10.1/none"),     # no PDF, no abstract: fails fast on its own
    ]

    async def go():
        return await build_session_sources(pool, uuid4(), papers, CFG, client=None, per_paper_timeout_s=0.05)

    started = time.monotonic()
    results = asyncio.run(go())
    assert time.monotonic() - started < 5
    by = {r.doi: r for r in results}
    assert by["10.1/stalled"].fulltext == "failed" and "timed out" in by["10.1/stalled"].note
    assert by["10.1/none"].fulltext == "failed"
    # the timed-out source was marked failed in the store, like any other paper failure
    assert any("UPDATE sources SET fulltext='failed'" in sql for sql, _ in pool.executed)


def test_paper_waiting_for_a_slot_times_out_and_the_phase_completes(monkeypatch):
    """A paper queued behind a stalled one still gets its own deadline once its store starts, and is
    recorded failed when that passes — it must not raise and kill the whole phase with a bare
    TimeoutError, which is what left the chat showing just "TimeoutError" with nothing stored."""
    monkeypatch.setattr(ingest_service, "download_pdf", hanging_download)
    pool = FakePool()
    papers = [
        Paper(title="Stalled", doi="10.1/stalled", abstract="Stalled abstract.",
              pdf_url="https://x.test/stalled.pdf"),
        Paper(title="Queued", doi="10.1/queued", abstract="Queued abstract.",
              pdf_url="https://x.test/queued.pdf"),
    ]

    async def go():
        return await build_session_sources(pool, uuid4(), papers, CFG, client=None,
                                           concurrency=1, per_paper_timeout_s=0.05)

    started = time.monotonic()
    results = asyncio.run(go())
    assert time.monotonic() - started < 5
    by = {r.doi: r for r in results}
    assert by["10.1/stalled"].fulltext == "failed" and "timed out" in by["10.1/stalled"].note
    assert by["10.1/queued"].fulltext == "failed" and "timed out" in by["10.1/queued"].note
    # the queued paper got a failed source row of its own, like any other paper failure
    assert any("UPDATE sources SET fulltext='failed'" in sql for sql, _ in pool.executed)


def test_ingest_budget_returns_with_what_stored_and_records_the_rest_failed(monkeypatch):
    """Papers still storing when the batch budget runs out are cut off and recorded failed, papers
    that already finished keep their results, and the batch returns promptly — the run reaches the
    models with whatever stored instead of dying at the 900s run cap with nothing read."""
    monkeypatch.setattr(ingest_service, "download_pdf", hanging_download)
    pool = FakePool()
    papers = [
        Paper(title="Nothing", doi="10.1/none"),     # no PDF, no abstract: finishes fast on its own
        Paper(title="Hung A", doi="10.1/hung-a", abstract="Hung abstract.",
              pdf_url="https://x.test/hung-a.pdf"),
        Paper(title="Hung B", doi="10.1/hung-b", abstract="Hung abstract.",
              pdf_url="https://x.test/hung-b.pdf"),
    ]

    async def go():
        return await build_session_sources(pool, uuid4(), papers, CFG, client=None,
                                           per_paper_timeout_s=60, ingest_budget_s=0.2)

    started = time.monotonic()
    results = asyncio.run(go())
    assert time.monotonic() - started < 5
    by = {r.doi: r for r in results}
    assert by["10.1/none"].fulltext == "failed" and "no text available" in by["10.1/none"].note
    for doi in ("10.1/hung-a", "10.1/hung-b"):
        assert by[doi].fulltext == "failed" and "ingest budget" in by[doi].note
    # the cut-off sources were marked failed in the store, like any other paper failure
    assert any("UPDATE sources SET fulltext='failed'" in sql for sql, _ in pool.executed)


def test_queue_wait_does_not_consume_the_paper_budget(monkeypatch):
    """The per-paper deadline starts when the store starts, not when the paper queues: with one slot,
    a slow first paper must not leave the second paper no budget of its own. Both papers here need
    most of their deadline for the download alone, so the second only finishes if its clock starts
    after the first releases the slot."""
    async def slow_failing_download(client, url, max_bytes):
        await asyncio.sleep(0.25 if "first" in url else 0.2)
        raise PdfDownloadError("HTTP 403")

    monkeypatch.setattr(ingest_service, "download_pdf", slow_failing_download)
    pool = FakePool()
    papers = [
        Paper(title="First", doi="10.1/first", pdf_url="https://x.test/first.pdf"),
        Paper(title="Second", doi="10.1/second", pdf_url="https://x.test/second.pdf"),
    ]

    async def go():
        return await build_session_sources(pool, uuid4(), papers, CFG, client=None,
                                           concurrency=1, per_paper_timeout_s=0.3, ingest_budget_s=10)

    started = time.monotonic()
    results = asyncio.run(go())
    assert time.monotonic() - started < 5
    by = {r.doi: r for r in results}
    # both downloads failed within their own budget, so both end as ordinary pdf failures with no
    # abstract to fall back on — neither is a timeout
    for doi in ("10.1/first", "10.1/second"):
        assert by[doi].fulltext == "failed" and "no text available" in by[doi].note
        assert "timed out" not in by[doi].note


def test_outer_cancellation_is_not_swallowed_as_a_paper_failure(monkeypatch):
    """Cancelling the run (the cancel endpoint, or the run timeout) must still cancel the store phase:
    the per-paper handler catches only its own timeout, never an outer cancellation."""
    monkeypatch.setattr(ingest_service, "download_pdf", hanging_download)
    pool = FakePool()
    papers = [Paper(title="Stalled", doi="10.1/stalled", abstract="Stalled abstract.",
                    pdf_url="https://x.test/stalled.pdf")]

    async def go():
        task = asyncio.create_task(
            build_session_sources(pool, uuid4(), papers, CFG, client=None, per_paper_timeout_s=60))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())


# ---- overall run timeout -----------------------------------------------------------------------

def test_run_guard_times_out_a_hung_run_and_frees_its_slot(monkeypatch):
    """A run whose research never returns is marked failed with the plain timeout message, quickly,
    and its semaphore slot is released (both slots free again afterwards)."""
    pool = FakePool()

    async def hanging(task_id, requested_by, prior_context=None):
        await asyncio.sleep(3600)

    async def fake_pool():
        return pool

    monkeypatch.setattr(evidence, "run_evidence", hanging)
    monkeypatch.setattr(evidence, "get_pool", fake_pool)
    monkeypatch.setattr(evidence, "RUN_TIMEOUT_S", 0.05)

    started = time.monotonic()
    asyncio.run(evidence._run_guarded(uuid4(), None))
    assert time.monotonic() - started < 5
    assert run_updates(pool) == [("failed", "The research timed out. Run it again.")]
    assert evidence._limit()._value == 2      # the slot the timed-out run held was released


def test_bare_timeout_error_is_shown_as_a_plain_reason(monkeypatch):
    """A TimeoutError escaping the research (e.g. from the store phase) must be stored as the plain
    timeout message, never as the raw class name "TimeoutError" the chat used to show."""
    pool = FakePool()

    async def raising(task_id, requested_by, prior_context=None):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(evidence, "run_evidence", raising)
    asyncio.run(evidence._run_with_retries(uuid4(), None, pool))
    assert run_updates(pool) == [("failed", "The research timed out. Run it again.")]


# ---- cancel ------------------------------------------------------------------------------------

def test_cancel_marks_the_live_run_failed():
    """Cancelling a live job marks its run failed with the cancelled message, and the job itself ends
    cancelled (it never finishes the row a second time)."""
    pool = FakePool()
    tid = uuid4()

    async def go():
        job = asyncio.create_task(asyncio.sleep(3600))
        evidence._background[tid] = job
        try:
            result = await evidence._cancel_live_run(tid, pool)
        finally:
            evidence._background.pop(tid, None)
        await asyncio.sleep(0)               # let the cancellation land
        return result, job

    result, job = asyncio.run(go())
    assert result == {"task_id": str(tid), "status": "failed"}
    assert run_updates(pool) == [("failed", "The research was cancelled.")]
    assert job.cancelled()


def test_cancel_of_a_finished_job_is_a_409():
    """A job that already finished cannot be cancelled: the run is over, and the chat shows its result."""

    async def go():
        job = asyncio.create_task(asyncio.sleep(0))
        await job                            # done before the cancel arrives
        tid = uuid4()
        evidence._background[tid] = job
        try:
            with pytest.raises(HTTPException) as exc:
                await evidence._cancel_live_run(tid, FakePool(row={"status": "complete"}))
        finally:
            evidence._background.pop(tid, None)
        assert exc.value.status_code == 409
        assert "already finished" in exc.value.detail

    asyncio.run(go())


def test_cancel_without_a_live_run_is_a_409():
    """No live job: a finished run reports 'already finished', a task that never ran reports that
    nothing is being researched. Neither is a cancel."""
    with pytest.raises(HTTPException) as exc:
        asyncio.run(evidence._cancel_live_run(uuid4(), FakePool(row={"status": "failed"})))
    assert exc.value.status_code == 409 and "already finished" in exc.value.detail

    with pytest.raises(HTTPException) as exc:
        asyncio.run(evidence._cancel_live_run(uuid4(), FakePool(row=None)))
    assert exc.value.status_code == 409 and "not being researched" in exc.value.detail


def test_finished_job_is_forgotten_by_the_registry():
    """The done callback removes a finished job, so a later cancel finds no live run for the task."""

    async def go():
        tid = uuid4()
        job = asyncio.create_task(asyncio.sleep(0))
        evidence._background[tid] = job
        job.add_done_callback(partial(evidence._forget_job, tid))
        await job
        await asyncio.sleep(0)               # let the done callback run
        return tid

    tid = asyncio.run(go())
    assert tid not in evidence._background


def test_failed_source_is_healed_on_the_next_run(monkeypatch):
    """A source marked failed by an earlier stall (no chunks) must be re-ingested when the paper is
    picked again, not reused as failed forever — that poisoning left runs reading 1-3 papers."""
    async def broken_download(*args, **kwargs):
        raise PdfDownloadError("response is not a PDF")

    monkeypatch.setattr(ingest_service, "download_pdf", broken_download)
    sid = uuid4()
    pool = FakePool(
        row={"id": sid, "fulltext": "failed", "n": 0,
             "abstract": "Stored abstract text.", "pdf_url": "https://x.test/p.pdf"},
        conflict=True,
    )
    papers = [Paper(title="Poisoned", doi="10.1/poisoned", pdf_url="https://x.test/p.pdf")]

    async def go():
        return await build_session_sources(pool, uuid4(), papers, CFG, client=None)

    results = asyncio.run(go())
    assert len(results) == 1
    # PDF still broken, so the stored abstract carries it: healed, not failed
    assert results[0].source_id == sid
    assert results[0].fulltext == "abstract_only" and results[0].chunks >= 1


# ---- parallel pre-download ---------------------------------------------------------------------

def test_downloads_run_in_parallel_not_behind_each_other(monkeypatch):
    """All picked papers' PDFs download together before the store phase: three 0.3s downloads finish
    in about 0.3s of wall time, not 0.9s queued one behind another. Each then falls back to its
    abstract and stores."""
    async def slow_broken_download(client, url, max_bytes):
        await asyncio.sleep(0.3)
        raise PdfDownloadError("HTTP 403")

    monkeypatch.setattr(ingest_service, "download_pdf", slow_broken_download)
    pool = FakePool()
    papers = [
        Paper(title=f"P{i}", doi=f"10.1/p{i}", abstract=f"Abstract {i}.",
              pdf_url=f"https://x.test/p{i}.pdf")
        for i in range(3)
    ]

    async def go():
        return await build_session_sources(pool, uuid4(), papers, CFG, client=None)

    started = time.monotonic()
    results = asyncio.run(go())
    assert time.monotonic() - started < 0.75
    assert len(results) == 3
    assert all(r.fulltext == "abstract_only" and r.chunks >= 1 for r in results)


def test_prefetched_download_error_still_falls_back_to_abstract(monkeypatch):
    """A download that fails in the parallel prefetch is delivered to the paper's store exactly like
    an inline failure: same note, same abstract fallback, paper stored."""
    async def broken_download(client, url, max_bytes):
        raise PdfDownloadError("response is not a PDF")

    monkeypatch.setattr(ingest_service, "download_pdf", broken_download)
    pool = FakePool()
    papers = [Paper(title="Broken", doi="10.1/broken", abstract="Usable abstract.",
                    pdf_url="https://x.test/broken.pdf")]

    async def go():
        return await build_session_sources(pool, uuid4(), papers, CFG, client=None)

    results = asyncio.run(go())
    assert len(results) == 1
    assert results[0].fulltext == "abstract_only" and results[0].chunks >= 1
    assert "pdf failed" in results[0].note


# ---- research must complete --------------------------------------------------------------------

def test_search_failure_fallback_uses_existing_project_sources():
    """When the online search raises, the run continues from evidence already in the project: every
    source holding text, plus the uploads already selected, deduplicated in order."""
    upload, stored_a, stored_b = uuid4(), uuid4(), uuid4()

    class Pool(FakePool):
        async def fetch(self, sql, *args):
            assert "EXISTS" in sql and "chunks" in sql     # only sources that actually hold text
            return [{"id": stored_a}, {"id": upload}, {"id": stored_b}]

    async def go():
        return await evidence._existing_source_ids(Pool(), uuid4(), [upload])

    assert asyncio.run(go()) == [upload, stored_a, stored_b]


def test_model_retry_pauses_give_five_attempts():
    """Busy models are retried through four pauses (five attempts), still inside the run cap."""
    assert evidence.RETRY_PAUSES_S == (60, 180, 300, 600)
    assert sum(evidence.RETRY_PAUSES_S) < evidence.RUN_TIMEOUT_S
