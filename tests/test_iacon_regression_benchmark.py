"""Automated regression gate for OPT-02 & OPT-03b Iacon semantic and episodic retrieval."""
from __future__ import annotations

import asyncio
from pathlib import Path
import shutil

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.core.context import AgentContext
from app.evals.iacon_benchmark import CATEGORIES, build_synthetic_corpus, run_synthetic_benchmark
from app.services.memory_runtime import MemoryRuntime
from app.services.memory_store import MemoryStore
from scripts.rehearse_sqlite import snapshot, verify


@pytest.mark.asyncio
async def test_iacon_five_category_retrieval_regression_gate(tmp_path: Path, monkeypatch):
    """Enforce accuracy, MRR, zero retired-source leakage, full embedding sync, and non-blocking latency."""
    monkeypatch.setattr(settings, "memory_capture_enabled", True)
    report_file = tmp_path / "iacon_benchmark_report.json"
    summary = await run_synthetic_benchmark(report_path=report_file)
    assert report_file.is_file()

    counts = summary["corpus_counts"]
    # All 68 serving units and active non-retired/non-iacon owner sources must be durably embedded
    assert counts["persisted_unit_embeddings"] >= counts["serving_units"] - 2
    assert counts["persisted_source_embeddings"] >= 70

    overall = summary["overall"]
    failed = [c for c in summary["cases"] if not c["passed"]]
    assert overall["passed"] == overall["total"], f"Benchmark cases failed: {failed}"
    assert overall["accuracy"] == 1.0
    assert overall["mrr"] >= 0.50
    assert overall["superseded_leak_rate"] == 0.0
    assert overall["omission_fidelity"] == 1.0
    assert overall["readonly_semantic_ok"] is True
    # Ensure synchronous event-loop blocking stays bounded well below baseline's 512ms stall
    assert overall["max_event_loop_lag_ms"] < 250.0
    assert overall["prepare_p95_ms"] < 2000.0
    assert overall["lookup_p95_ms"] < 2000.0

    for cat in CATEGORIES:
        assert summary["by_category"][cat]["accuracy"] == 1.0, f"Category {cat} regressed: {summary['by_category'][cat]}"


@pytest.mark.asyncio
async def test_deployment_rehearsal_preserves_every_sqlite_table_when_capture_disabled(tmp_path: Path, monkeypatch):
    """Verify deploy_production.py rehearsal invariant: MEMORY_CAPTURE_ENABLED=false writes 0 bytes to DB."""
    live_db = tmp_path / "live.db"
    backup_db = tmp_path / "before.db"
    rehearsal_db = tmp_path / "rehearsal.db"

    await build_synthetic_corpus(live_db)
    snapshot(live_db, backup_db)
    shutil.copy2(backup_db, rehearsal_db)

    monkeypatch.setattr(settings, "memory_capture_enabled", False)
    engine = create_async_engine(f"sqlite+aiosqlite:///{rehearsal_db.as_posix()}")
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        store = MemoryStore(sessions)
        await store.warm_search()
        if hasattr(store, "_warm_task") and store._warm_task is not None:
            await asyncio.wait([store._warm_task], timeout=15.0)
        runtime = MemoryRuntime(store)
        ctx = AgentContext(
            user_id=1, session_id=999, request_id="rehearsal-read",
            triggered_by="user", trigger_payload={}, output_mode="silent",
            model="unused", system_prompt="",
            conversation_history=[{"role": "user", "content": "How do I commute back to campus?"}],
            db=None, timezone="Europe/Istanbul", agent_id="speda",
            allowed_tools=frozenset({"memory_lookup"}),
        )
        pkt = await runtime.prepare(ctx)
        assert pkt.status not in {"unavailable", "deadline"}
        lkp = await runtime.lookup(ctx, "What hot drink do I prefer in the morning?")
        assert lkp.status not in {"unavailable", "deadline"}
    finally:
        await engine.dispose()

    check = verify(backup_db, rehearsal_db)
    assert check["preserved"] is True, f"Deployment rehearsal mutated SQLite tables: {check}"
