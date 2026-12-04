"""Read-only local retrieval replay or deterministic 5-category regression benchmark.

No providers, credentials, or private source text in output.
"""
import argparse
import asyncio
import json
from pathlib import Path
import statistics
import sys
from uuid import uuid4


async def run_offline_snapshot(args):
    from sqlalchemy import event, select, func
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.core.context import AgentContext
    from app.models.iacon import IaconRecord, IaconFollowup
    from app.models.memory_serving import MemoryChange, MemoryEmbedding, MemoryServingUnit
    from app.services.memory_store import MemoryStore
    from app.services.memory_runtime import MemoryRuntime

    path = Path(args.database).resolve(strict=True)
    engine = create_async_engine("sqlite+aiosqlite:///" + path.as_posix())

    @event.listens_for(engine.sync_engine, "connect")
    def readonly(conn, _):
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=100")

    sessions = async_sessionmaker(engine, expire_on_commit=False)
    runtime = MemoryRuntime(MemoryStore(sessions))
    results = {"scope": "Offline retrieval only; no answering-model accuracy claim", "cases": [], "counts": {}}
    try:
        async with sessions() as db:
            for name, table in (
                ("sources", MemoryChange),
                ("units", MemoryServingUnit),
                ("embeddings", MemoryEmbedding),
                ("records", IaconRecord),
                ("followups", IaconFollowup),
            ):
                results["counts"][name] = await db.scalar(select(func.count()).select_from(table))
        for label, query in (
            ("named_person", "İlayda"),
            ("past_event", "Tuesday"),
            ("current_states", "What is still waiting?"),
            ("preferences", "preferences"),
        ):
            timings, lookups, failures = [], [], 0
            for _ in range(25):
                ctx = AgentContext(
                    user_id=1, session_id=0, request_id=uuid4().hex, triggered_by="user",
                    trigger_payload={}, output_mode="silent", model="unused", system_prompt="",
                    conversation_history=[{"role": "user", "content": query}], db=None, timezone="Europe/Istanbul",
                )
                packet = await runtime.prepare(ctx)
                timings.append(packet.elapsed_ms)
                failures += packet.status in {"unavailable", "deadline"}
                extra = await runtime.lookup(ctx, query)
                lookups.append(extra.elapsed_ms)
                failures += extra.status in {"unavailable", "deadline"}
                assert ctx.memory_budget.used <= ctx.memory_budget.turn_limit
            results["cases"].append({
                "case": label,
                "prepare_p50_ms": round(statistics.median(timings), 2),
                "prepare_p95_ms": round(sorted(timings)[23], 2),
                "lookup_p95_ms": round(sorted(lookups)[23], 2),
                "failures": failures,
                "last_packet_evidence_count": len(packet.evidence_handles),
            })
        if args.report:
            Path(args.report).write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2))
    finally:
        await engine.dispose()


async def main(args):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if args.database:
        await run_offline_snapshot(args)
        return
    from app.evals.iacon_benchmark import run_synthetic_benchmark
    report_path = Path(args.report) if args.report else None
    summary = await run_synthetic_benchmark(report_path=report_path)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.enforce_gates:
        ov = summary["overall"]
        if ov["accuracy"] < 0.94 or ov["superseded_leak_rate"] > 0.0 or not ov["readonly_semantic_ok"]:
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", help="Optional path to offline SQLite snapshot (runs read-only replay)")
    parser.add_argument("--report", help="Optional JSON output path")
    parser.add_argument("--enforce-gates", action="store_true", help="Fail with exit code 1 on benchmark regression")
    asyncio.run(main(parser.parse_args()))
