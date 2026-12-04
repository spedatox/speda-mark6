"""Deterministic, provider-free Iacon memory retrieval regression benchmark (OPT-03a / OPT-03b).

Covers all five required evaluation categories:
1. autobiographical_facts — bilingual EN/TR personal facts, family relations, preferences, and >32-unit / >16-source scale
2. historical_events      — multi-hop associative arcs and paraphrased historical episodes
3. project_decisions      — active vs. superseded architectural/engineering decisions
4. temporal_reasoning     — bi-temporal valid_from/valid_until, point-in-time as_of, future-span withholding, PPR retirement fencing
5. episodic_recall        — cross-session chat recall beyond the 72/80-message window (foreground prepare._recent + archive episode search)
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import statistics
import tempfile
from time import perf_counter
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
from sqlalchemy import delete, event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.context import AgentContext
from app.database import Base
import app.models  # noqa: F401
from app.models.coordination import CoordinationRun, Room, RoomEvent
from app.models.iacon import IaconFollowup, IaconRecord, IaconSourceRetirement
from app.models.memory_serving import MemoryChange, MemoryEmbedding, MemoryServingUnit
from app.models.message import Message
from app.models.session import Session
from app.models.user import User
from app.schemas.iacon import Command
from app.schemas.memory_runtime import EvidenceSection, MemoryBudget
from app.services.iacon_catalogue import Catalogue
from app.services.iacon_dreaming import OrionDreamer
from app.services.iacon_worker import Orion
from app.services.memory_runtime import MemoryRuntime, packet_json
from app.services.memory_store import MemoryStore, capture_source, init_indexes
from app.skills.memory_lookup import MemoryLookupSkill

BENCHMARK_VERSION = "1.0"
BENCHMARK_TODAY = date(2026, 12, 5)
CATEGORIES: tuple[str, ...] = (
    "autobiographical_facts",
    "historical_events",
    "project_decisions",
    "temporal_reasoning",
    "episodic_recall",
)


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    category: str
    mode: str  # "prepare" | "lookup" | "prepare_room_episodic" | "archive_episode"
    query: str
    expected_any: tuple[str, ...] = ()
    expected_all: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()
    as_of: date | None = None
    expect_omission_substr: str | None = None


BENCHMARK_CASES: tuple[BenchmarkCase, ...] = (
    # ── 1. Autobiographical facts (>32-unit & >16-source scale + bilingual paraphrases) ──
    BenchmarkCase(
        case_id="auto_01_bilingual_transport_tail",
        category="autobiographical_facts",
        mode="prepare",
        query="How do I commute back to campus since I don't own a car?",
        expected_all=("Bursa Intercity Terminal",),
        forbidden=("Superseded Old Car Note",),
    ),
    BenchmarkCase(
        case_id="auto_02_siblings_tr",
        category="autobiographical_facts",
        mode="lookup",
        query="kardeşlerimin isimleri neler?",
        expected_all=("Alper Kaan", "İlayda"),
    ),
    BenchmarkCase(
        case_id="auto_03_allergy_raw_source_tail",
        category="autobiographical_facts",
        mode="prepare",
        query="Are there any medications or antibiotics I have an adverse reaction to?",
        expected_any=("penicillin", "amoxicillin"),
    ),
    BenchmarkCase(
        case_id="auto_04_coffee_preference_tr_to_en",
        category="autobiographical_facts",
        mode="prepare",
        query="What hot drink do I prefer in the morning?",
        expected_any=("şekersiz filtre kahve",),
    ),
    # ── 2. Historical events (paraphrased historical records + multi-hop chains) ──
    BenchmarkCase(
        case_id="hist_01_multihop_robotics",
        category="historical_events",
        mode="prepare",
        query="What chain of events led me to qualify for the Teknofest Finals?",
        expected_all=("Summer Robotics Workshop", "Prof Kerem", "Autonomous Drone Lab", "Teknofest Finals"),
    ),
    BenchmarkCase(
        case_id="hist_02_paraphrased_past_incident",
        category="historical_events",
        mode="lookup",
        query="What happened during the municipal water outage in our neighborhood?",
        expected_any=("36-hour main pipe burst", "Çalışkanlar water main"),
    ),
    BenchmarkCase(
        case_id="hist_03_bilingual_book_club_chain",
        category="historical_events",
        mode="prepare",
        query="How did my reading club in Ankara connect to our statistics preprint?",
        expected_all=("Ankara Kitap Kulubu", "Selin", "Bayesian Study Group", "Causal Inference Preprint"),
    ),
    # ── 3. Project decisions (active vs superseded architectural decisions) ──
    BenchmarkCase(
        case_id="proj_01_vector_storage_decision",
        category="project_decisions",
        mode="prepare",
        query="Why did we reject running an external vector database server for Mark VI?",
        expected_any=("in-process float16 NumPy", "zero external vector daemon"),
        forbidden=("Deploy standalone Qdrant cluster",),
    ),
    BenchmarkCase(
        case_id="proj_02_cell_network_isolation",
        category="project_decisions",
        mode="lookup",
        query="Forge işçi konteynerlerinde ağ erişimi ve GitHub kimlik bilgileri nasıl korunuyor?",
        expected_any=("network-disabled Docker Cells", "host-brokered GitHub"),
    ),
    BenchmarkCase(
        case_id="proj_03_scheduler_authority",
        category="project_decisions",
        mode="prepare",
        query="Which component is allowed to execute recurring cron schedules in Mark VI?",
        expected_any=("n8n remains the sole external scheduler",),
    ),
    # ── 4. Temporal & bi-temporal reasoning (as_of, future withholding, PPR retirement, dated state) ──
    BenchmarkCase(
        case_id="temp_01_point_in_time_2024_internship",
        category="temporal_reasoning",
        mode="lookup",
        query="Which embedded systems company am I interning at?",
        as_of=date(2024, 7, 15),
        expected_any=("Anatolia Embedded Labs",),
    ),
    BenchmarkCase(
        case_id="temp_02_current_excludes_future_span",
        category="temporal_reasoning",
        mode="lookup",
        query="Munich TU Exchange Dormitory relocation",
        as_of=BENCHMARK_TODAY,
        forbidden=("Munich TU Exchange Dormitory",),
        expect_omission_substr="not valid at requested date",
    ),
    BenchmarkCase(
        case_id="temp_03_ppr_retired_document_fenced",
        category="temporal_reasoning",
        mode="prepare",
        query="Tell me about the CloudCore Internship onboarding architecture.",
        expected_all=("CloudCore Internship", "Updated Zero-Trust Onboarding Spec"),
        forbidden=("Legacy SSH Password Onboarding Draft",),
    ),
    BenchmarkCase(
        case_id="temp_04_dated_active_state",
        category="temporal_reasoning",
        mode="prepare",
        query="What active exam period commitments are open right now?",
        expected_any=("Fall Midterm Assessment Window",),
    ),
    # ── 5. Episodic recall (>100 messages across sessions, foreground _recent + archive episode) ──
    BenchmarkCase(
        case_id="epis_01_deep_session_seismic_prepare",
        category="episodic_recall",
        mode="prepare_room_episodic",
        query="Remember what we discussed earlier about liquefaction in the Nilüfer soil survey?",
        expected_any=("groundwater table at 3.2 meters", "alluvial clay layer"),
    ),
    BenchmarkCase(
        case_id="epis_02_cross_lingual_episode_lookup",
        category="episodic_recall",
        mode="archive_episode",
        query="How did I feel right after finishing that tough linear algebra exam?",
        expected_any=("lineer cebir sınavından çıktım", "üstünden büyük bir yük kalktı"),
    ),
    BenchmarkCase(
        case_id="epis_03_hardware_troubleshooting_episode",
        category="episodic_recall",
        mode="archive_episode",
        query="How did we stop my laptop NVMe SSD from vanishing after waking from sleep?",
        expected_any=("PCIe ASPM L1.2", "VMD controller"),
    ),
)


class _ZeroCallBudget:
    async def policy(self, user_id: int):
        return 1, SimpleNamespace(paused=False, run_seconds=5.0, units_per_run=0)


async def _measure_with_loop_lag(coro) -> tuple[object, float, float]:
    """Execute `coro` while sampling 5ms event-loop ticks to detect synchronous CPU blocking."""
    done = False
    max_lag_ms = 0.0
    interval = 0.005

    async def _ticker():
        nonlocal max_lag_ms
        last = perf_counter()
        while not done:
            await asyncio.sleep(interval)
            now = perf_counter()
            lag_ms = max(0.0, (now - last - interval) * 1000.0)
            if lag_ms > max_lag_ms:
                max_lag_ms = lag_ms
            last = now

    monitor = asyncio.create_task(_ticker())
    await asyncio.sleep(0)
    t0 = perf_counter()
    try:
        result = await coro
    finally:
        elapsed_ms = (perf_counter() - t0) * 1000.0
        done = True
        await monitor
    return result, elapsed_ms, max_lag_ms


async def _seed_unit(store: MemoryStore, sessions, *, key: str, title: str, kind: str, text: str,
                     aliases=(), provenance: dict | None = None, valid_from=None, valid_until=None,
                     historical: bool = False) -> tuple[int, str]:
    async with sessions() as db, db.begin():
        src = await capture_source(
            db,
            user_id=1,
            source_key=f"src:{key}",
            content=text,
            source_role="owner",
            provenance=provenance or {},
        )
        sid = src.id
    sec = EvidenceSection(
        source_id=sid,
        start=0,
        end=len(text),
        text=text,
        attribution="owner_statement",
        valid_from=valid_from,
        valid_until=valid_until,
        historical=historical,
    )
    await store.publish(
        SimpleNamespace(user_id=1),
        stable_key=key,
        kind=kind,
        title=title,
        sections=[sec],
        aliases=aliases,
    )
    return sid, key


async def _seed_iacon_record(catalogue: Catalogue, sessions, *, key: str, title: str, kind: str,
                             payload: dict, quote: str, provenance: dict | None = None,
                             actor: str = "orion_review") -> dict:
    async with sessions() as db, db.begin():
        src = await capture_source(
            db,
            user_id=1,
            source_key=f"iacon-src:{key}",
            content=quote,
            source_role="owner",
            provenance=provenance or {},
        )
        sid = src.id
    return await catalogue.apply(
        1,
        Command(
            command_id=f"cmd:{key}",
            kind=kind,
            title=title,
            payload=payload,
            evidence=[{"source_id": sid, "start": 0, "end": len(quote), "quote": quote}],
        ),
        actor=actor,
    )


async def _append_chat_exchange(sessions, *, session_id: int, user_text: str, assistant_text: str,
                                created_at: datetime) -> tuple[int, int]:
    async with sessions() as db, db.begin():
        u_msg = Message(
            session_id=session_id,
            role="user",
            content=[{"type": "text", "text": user_text}],
            created_at=created_at,
        )
        db.add(u_msg)
        await db.flush()
        a_msg = Message(
            session_id=session_id,
            role="assistant",
            content=[{"type": "text", "text": assistant_text}, {"type": "_speaker", "agent_id": "speda"}],
            created_at=created_at + timedelta(seconds=12),
        )
        db.add(a_msg)
        await db.flush()
        await capture_source(
            db,
            user_id=1,
            source_key=f"message:{u_msg.id}",
            content=user_text,
            source_role="owner",
            session_id=session_id,
            message_id=u_msg.id,
            provenance={"prior_context": {"text": assistant_text[:600], "role": "assistant"}},
        )
        return u_msg.id, a_msg.id


async def build_synthetic_corpus(db_path: Path) -> dict:
    """Populate a realistic multi-hundred-row Iacon + episodic chat database."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    try:
        return await _populate_synthetic_corpus(engine)
    finally:
        await engine.dispose()


async def _populate_synthetic_corpus(engine) -> dict:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await init_indexes(conn)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db, db.begin():
        db.add(User(id=1, name="Ahmet Erol Bayrak", timezone="Europe/Istanbul"))

    store = MemoryStore(sessions)
    catalogue = Catalogue(store)
    dreamer = OrionDreamer(catalogue)

    # Core identity & family
    await _seed_unit(
        store, sessions,
        key="core:owner", title="Owner Profile", kind="core",
        text="# Owner Profile\n\n## DOSSIER: Ahmet Erol Bayrak — Complete Personal History\nBorn in Bursa, studies Management Information Systems in Ankara.",
    )
    await _seed_unit(
        store, sessions,
        key="person:alper", title="Alper Kaan Bayrak", kind="person", aliases=("Alper",),
        text="# Alper Kaan Bayrak\n\n**Who:** Ahmet Erol Bayrak'ın kardeşi; aile içinden yakını.",
    )
    await _seed_unit(
        store, sessions,
        key="person:ilayda", title="İlayda Bayrak", kind="person", aliases=("İlayda",),
        text="# İlayda Bayrak\n\n**Who:** Ahmet Erol Bayrak'ın kız kardeşi (sister).",
    )
    await _seed_unit(
        store, sessions,
        key="pref:coffee", title="Sabah Kahvesi Tercihi", kind="core",
        text="Sabahları uyanınca her zaman sade, şekersiz filtre kahve içmeyi tercih ederim.",
    )

    # Seed 40 distractor units & 22 distractor owner sources so target items sit well past >32 units & >16 sources
    for idx in range(40):
        await _seed_unit(
            store, sessions,
            key=f"dist:unit:{idx:02d}",
            title=f"Routine Household Note {idx:02d}",
            kind="episode",
            text=f"Purchased standard kitchen pantry supplies and paper towels during errand batch {idx:02d}.",
        )
    async with sessions() as db, db.begin():
        for idx in range(22):
            await capture_source(
                db, user_id=1, source_key=f"dist:raw:{idx:02d}",
                content=f"Checked local weather forecast for routine walk number {idx:02d}; mild breeze.",
                source_role="owner",
            )

    # Tail autobiographical unit (#45+) & tail raw owner source (#25+)
    superseded_car_sid, _ = await _seed_unit(
        store, sessions,
        key="retired:old_car", title="Old Transport Note", kind="episode",
        text="Superseded Old Car Note: considered borrowing a sedan.",
    )
    async with sessions() as db, db.begin():
        ret_rec = IaconRecord(
            id=uuid4().hex, user_id=1, kind="claim", title="Retired Car Claim",
            payload={"mode": "owner_report", "text": "retired"}, evidence=[], status="retracted", version=1,
        )
        db.add(ret_rec)
        await db.flush()
        db.add(IaconSourceRetirement(user_id=1, source_id=superseded_car_sid, record_id=ret_rec.id, version=1))

    await _seed_unit(
        store, sessions,
        key="tail:bursa_transport", title="Bursa Campus Return", kind="episode",
        text="Üniversiteye dönerken şahsi otomobilim yok; Bursa Intercity Terminal üzerinden şehirlerarası otobüs bileti alıp dönüyorum.",
    )
    async with sessions() as db, db.begin():
        await capture_source(
            db, user_id=1, source_key="tail:raw:allergy",
            content="Tıbbi not: penicillin ve amoxicillin türevi antibiyotik ilaçlara karşı alerjik döküntü reaksiyonum var.",
            source_role="owner",
        )

    # Historical events: multi-hop arcs + paraphrased historical incident
    r_ws = await _seed_iacon_record(catalogue, sessions, key="ws", title="Summer Robotics Workshop", kind="entity",
        payload={"entity_type": "project", "description": "Embedded control workshop."}, quote="Joined the Summer Robotics Workshop.")
    r_kerem = await _seed_iacon_record(catalogue, sessions, key="kerem", title="Prof Kerem", kind="entity",
        payload={"entity_type": "person", "description": "Robotics faculty advisor."}, quote="Met Prof Kerem at the workshop.")
    r_lab = await _seed_iacon_record(catalogue, sessions, key="lab", title="Autonomous Drone Lab", kind="entity",
        payload={"entity_type": "organization", "description": "UAV flight control lab."}, quote="Joined Autonomous Drone Lab.")
    r_tek = await _seed_iacon_record(catalogue, sessions, key="tek", title="Teknofest Finals", kind="entity",
        payload={"entity_type": "project", "description": "Qualified for national finals."}, quote="Qualified for Teknofest Finals.")
    await catalogue.upsert_edge(1, source_id=r_ws["id"], target_id=r_kerem["id"], relation="met_at", valid_from="2025-07-12")
    await catalogue.upsert_edge(1, source_id=r_kerem["id"], target_id=r_lab["id"], relation="invited_to", valid_from="2025-09-05")
    await catalogue.upsert_edge(1, source_id=r_lab["id"], target_id=r_tek["id"], relation="qualified_for", valid_from="2026-04-20")

    r_bk = await _seed_iacon_record(catalogue, sessions, key="bk", title="Ankara Kitap Kulubu", kind="entity",
        payload={"entity_type": "organization", "description": "Haftalik okuma grubu."}, quote="Ankara Kitap Kulubu etkinliklerine katildim.")
    r_sel = await _seed_iacon_record(catalogue, sessions, key="sel", title="Selin", kind="entity",
        payload={"entity_type": "person", "description": "Istatistik yuksek lisans ogrencisi."}, quote="Kulubde Selin ile tanistim.")
    r_ml = await _seed_iacon_record(catalogue, sessions, key="ml", title="Bayesian Study Group", kind="entity",
        payload={"entity_type": "organization", "description": "Weekly probability seminar."}, quote="Selin invited me to the Bayesian Study Group.")
    r_pap = await _seed_iacon_record(catalogue, sessions, key="pap", title="Causal Inference Preprint", kind="entity",
        payload={"entity_type": "project", "description": "Co-authored statistics preprint."}, quote="We co-authored the Causal Inference Preprint.")
    await catalogue.upsert_edge(1, source_id=r_bk["id"], target_id=r_sel["id"], relation="met_at", valid_from="2025-06-15")
    await catalogue.upsert_edge(1, source_id=r_sel["id"], target_id=r_ml["id"], relation="invited_to", valid_from="2025-10-01")
    await catalogue.upsert_edge(1, source_id=r_ml["id"], target_id=r_pap["id"], relation="coauthored", valid_from="2026-03-10")

    # Historical incident (marked historical=True, queried via paraphrase with zero literal term overlap)
    await _seed_unit(
        store, sessions,
        key="hist:water_burst", title="Ocak Altyapı Arızası", kind="episode",
        text="[2026-01-18] Çalışkanlar water main rupture caused a 36-hour main pipe burst and frozen tap supply.",
        provenance={"historical": True, "valid_from": "2026-01-18", "valid_until": "2026-01-20"},
        valid_from=date(2026, 1, 18), valid_until=date(2026, 1, 20), historical=True,
    )

    # Project decisions (superseded vs active)
    old_qdrant = await _seed_iacon_record(
        catalogue, sessions, key="proj_qdrant_old", title="Initial Vector Store Proposal", kind="claim",
        payload={"mode": "owner_report", "text": "Deploy standalone Qdrant cluster"},
        quote="Deploy standalone Qdrant cluster",
    )
    await catalogue.apply(
        1,
        Command(
            command_id="cmd:retract_qdrant", record_id=old_qdrant["id"], expected_version=old_qdrant["version"],
            kind="claim", title="Initial Vector Store Proposal",
            payload={"mode": "owner_report", "text": "Deploy standalone Qdrant cluster"},
            evidence=old_qdrant["evidence"], retract=True,
        ),
        actor="owner",
    )
    # Also retire its underlying raw source so only active decisions survive
    async with sessions() as db, db.begin():
        db.add(IaconSourceRetirement(
            user_id=1, source_id=old_qdrant["evidence"][0]["source_id"],
            record_id=old_qdrant["id"], version=2,
        ))

    await _seed_iacon_record(
        catalogue, sessions, key="proj_vec_active", title="Mark VI Vector Search Architecture Decision", kind="claim",
        payload={"mode": "owner_report", "text": "Use in-process float16 NumPy matrices in SQLite/PostgreSQL with zero external vector daemon."},
        quote="Architecture decision: use in-process float16 NumPy matrices in SQLite/PostgreSQL with zero external vector daemon.",
    )
    await _seed_iacon_record(
        catalogue, sessions, key="proj_forge_cells", title="Forge Cell Security Boundary Decision", kind="claim",
        payload={"mode": "owner_report", "text": "Run coding tasks in network-disabled Docker Cells with host-brokered GitHub operations."},
        quote="Engineering decision: execute coding tasks inside network-disabled Docker Cells with host-brokered GitHub operations.",
    )
    await _seed_iacon_record(
        catalogue, sessions, key="proj_scheduler", title="Mark VI Scheduler Authority Decision", kind="claim",
        payload={"mode": "owner_report", "text": "n8n remains the sole external scheduler; never run cron loops inside the backend."},
        quote="Operational decision: n8n remains the sole external scheduler; never embed cron loops inside Mark VI.",
    )

    # Temporal & bi-temporal reasoning
    await _seed_unit(
        store, sessions,
        key="temp:internship_2024", title="2024 Yaz Stajı", kind="episode",
        text="Worked as summer embedded firmware intern at Anatolia Embedded Labs.",
        provenance={"historical": True, "valid_from": "2024-06-01", "valid_until": "2024-09-01"},
        valid_from=date(2024, 6, 1), valid_until=date(2024, 9, 1), historical=True,
    )
    await _seed_unit(
        store, sessions,
        key="temp:future_exchange", title="Planned 2027 Exchange Dorm", kind="episode",
        text="Scheduled move into Munich TU Exchange Dormitory for Spring 2027 semester.",
        provenance={"valid_from": "2027-02-15"},
        valid_from=date(2027, 2, 15),
    )

    # PPR + Retired Document trap: CloudCore Internship linked to both active spec and retired draft
    r_cc = await _seed_iacon_record(
        catalogue, sessions, key="cloudcore", title="CloudCore Internship", kind="entity",
        payload={"entity_type": "organization", "description": "Infrastructure engineering internship."},
        quote="Accepted offer for CloudCore Internship.",
    )
    r_spec_new = await _seed_iacon_record(
        catalogue, sessions, key="cc_spec_new", title="Updated Zero-Trust Onboarding Spec", kind="document",
        payload={"content": "Updated Zero-Trust Onboarding Spec using short-lived mTLS certificates."},
        quote="Updated Zero-Trust Onboarding Spec using short-lived mTLS certificates.",
        actor="owner",
    )
    r_spec_old = await _seed_iacon_record(
        catalogue, sessions, key="cc_spec_old", title="Legacy SSH Password Onboarding Draft", kind="document",
        payload={"content": "Legacy SSH Password Onboarding Draft with shared static passwords."},
        quote="Legacy SSH Password Onboarding Draft with shared static passwords.",
        actor="owner",
    )
    await catalogue.upsert_edge(1, source_id=r_cc["id"], target_id=r_spec_new["id"], relation="uses_spec", valid_from="2026-06-01")
    await catalogue.upsert_edge(1, source_id=r_cc["id"], target_id=r_spec_old["id"], relation="drafted_spec", valid_from="2026-05-01")
    # Retire r_spec_old's underlying source while its serving unit row still exists (imported/stale view scenario)
    async with sessions() as db, db.begin():
        for ev in r_spec_old["evidence"]:
            db.add(IaconSourceRetirement(user_id=1, source_id=ev["source_id"], record_id=r_spec_old["id"], version=2))

    # Active dated state covering BENCHMARK_TODAY (2026-12-05)
    await _seed_iacon_record(
        catalogue, sessions, key="state_midterms", title="Fall Midterm Assessment Window", kind="state",
        payload={
            "summary": "Fall Midterm Assessment Window across MIS courses with lab deliverables.",
            "status": "active", "salience": "high",
            "starts_on": "2026-12-01", "ends_on": "2026-12-10",
            "verified_on": "2026-12-01", "review_on": "2026-12-10",
            "question": "Have all midterm lab deliverables been submitted?",
        },
        quote="My Fall Midterm Assessment Window runs from 2026-12-01 through 2026-12-10.",
    )

    await dreamer.dream_user(1, use_llm=False)

    # Episodic chat history: 112 messages across 12 sessions (deep sessions sit >95 messages back!)
    base_ts = datetime(2026, 11, 5, 10, 0, tzinfo=timezone.utc)
    deep_sessions: list[int] = []
    for idx in range(12):
        async with sessions() as db, db.begin():
            sess = Session(
                user_id=1, agent_id="speda", triggered_by="user",
                model_used="fixture", title=f"Conversation {idx + 1}",
                started_at=base_ts + timedelta(days=idx * 2),
            )
            db.add(sess)
            await db.flush()
            room = Room(
                id=f"room-{idx + 1:02d}", user_id=1, session_id=sess.id,
                title=sess.title, lead="speda", members=["speda"],
            )
            db.add(room)
            deep_sessions.append(sess.id)

    # Session 1 (oldest — 110 messages from end): Nilüfer seismic soil survey
    await _append_chat_exchange(
        sessions, session_id=deep_sessions[0],
        user_text="Nilüfer arsasındaki zemin etüdü raporunu inceledik; groundwater table at 3.2 meters ve yumuşak alluvial clay layer ciddi sıvılaşma riski gösteriyor.",
        assistant_text="Noted: groundwater table at 3.2 meters over soft alluvial clay layer indicates elevated liquefaction risk requiring jet-grout piles.",
        created_at=base_ts + timedelta(minutes=5),
    )
    # Session 2: Post-linear algebra exam emotional relief (Turkish only, queried in English!)
    await _append_chat_exchange(
        sessions, session_id=deep_sessions[1],
        user_text="Sonunda o çok zorlu lineer cebir sınavından çıktım, üstünden büyük bir yük kalktı resmen çok rahatladım!",
        assistant_text="Geçmiş olsun, yoğun çalışmanın ardından sınavın bitip rahatlaman harika.",
        created_at=base_ts + timedelta(days=2, minutes=10),
    )
    # Session 3: Laptop NVMe disappearing after sleep
    await _append_chat_exchange(
        sessions, session_id=deep_sessions[2],
        user_text="Disabling PCIe ASPM L1.2 power management and the Intel VMD controller in BIOS finally stopped my laptop SSD from disappearing on resume.",
        assistant_text="Recorded: disabling PCIe ASPM L1.2 and Intel VMD controller resolved the NVMe wake drop.",
        created_at=base_ts + timedelta(days=4, minutes=15),
    )
    # Sessions 4..11: 48 filler exchanges = 96 messages pushing Sessions 1..3 past the 72/80-message window!
    for s_offset in range(3, 11):
        sid = deep_sessions[s_offset]
        for turn_idx in range(6):
            await _append_chat_exchange(
                sessions, session_id=sid,
                user_text=f"Routine daily check-in note {s_offset}-{turn_idx} about desk lamp brightness and stationery.",
                assistant_text=f"Logged routine stationery check {s_offset}-{turn_idx}.",
                created_at=base_ts + timedelta(days=s_offset * 2, minutes=turn_idx * 5),
            )
    # Session 12 (recent sticky session within 24h of BENCHMARK_TODAY): 2 exchanges = 4 messages
    recent_ts = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
    for turn_idx in range(2):
        await _append_chat_exchange(
            sessions, session_id=deep_sessions[11],
            user_text=f"Quick morning check {turn_idx}: tea kettle is boiling.",
            assistant_text="Good morning! Standing by whenever you're ready.",
            created_at=recent_ts + timedelta(minutes=turn_idx * 3),
        )

    # Active room + run for foreground `prepare_room_episodic` evaluation
    async with sessions() as db, db.begin():
        active_sess = Session(
            user_id=1, agent_id="speda", triggered_by="user",
            model_used="fixture", title="Active Room Turn",
            started_at=datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc),
        )
        db.add(active_sess)
        await db.flush()
        active_room = Room(
            id="room-active-eval", user_id=1, session_id=active_sess.id,
            title="Active Evaluation Room", lead="speda", members=["speda"],
        )
        db.add(active_room)
        cur_msg = Message(
            session_id=active_sess.id, role="user",
            content=[{"type": "text", "text": "Remember what we discussed earlier about liquefaction in the Nilüfer soil survey?"}],
            created_at=datetime(2026, 12, 5, 12, 1, tzinfo=timezone.utc),
        )
        db.add(cur_msg)
        await db.flush()
        run = CoordinationRun(
            id="run-active-eval", room_id=active_room.id, user_id=1,
            status="running", input_id="in-1", input_hash="h1",
            profiles={}, policy={}, limits={}, deadline=0.0,
        )
        db.add(run)
        db.add(RoomEvent(
            room_id=active_room.id, sequence=1, run_id=run.id,
            kind="user_message", speaker="owner",
            payload={"message_id": cur_msg.id, "text": "Remember what we discussed earlier about liquefaction in the Nilüfer soil survey?"},
        ))
        active_info = {"session_id": active_sess.id, "room_id": active_room.id, "run_id": run.id, "message_id": cur_msg.id}

    # Simulate production post-import / partial-index state before maintenance runs:
    # keep only first 4 unit embeddings and first 2 source embeddings so `matrix.shape[0] > 0`
    # exposes whether `Orion.drain()` / `warm_search()` / `SemanticIndex` syncs the remaining corpus!
    async with sessions() as db, db.begin():
        u_keep = list((await db.scalars(
            select(MemoryEmbedding.id).where(MemoryEmbedding.target_kind == "unit").order_by(MemoryEmbedding.id).limit(4)
        )).all())
        s_keep = list((await db.scalars(
            select(MemoryEmbedding.id).where(MemoryEmbedding.target_kind == "source").order_by(MemoryEmbedding.id).limit(2)
        )).all())
        keep_ids = set(u_keep) | set(s_keep)
        if keep_ids:
            await db.execute(delete(MemoryEmbedding).where(MemoryEmbedding.id.notin_(keep_ids)))
        else:
            await db.execute(delete(MemoryEmbedding))

    return active_info


def _score_items_and_rank(items: list[str], case: BenchmarkCase) -> tuple[bool, float, bool]:
    """Return (passed_recall, reciprocal_rank, leaked_forbidden)."""
    full_blob = "\n".join(items)
    leaked = any(forb.lower() in full_blob.lower() for forb in case.forbidden)
    all_ok = all(req.lower() in full_blob.lower() for req in case.expected_all)
    any_ok = (not case.expected_any) or any(req.lower() in full_blob.lower() for req in case.expected_any)
    targets = (*case.expected_all, *case.expected_any)
    rr = 0.0
    if targets:
        for idx, item in enumerate(items, start=1):
            low = item.lower()
            if any(t.lower() in low for t in targets):
                rr = 1.0 / idx
                break
    else:
        rr = 1.0 if not leaked else 0.0
    passed = all_ok and any_ok and not leaked
    return passed, rr, leaked


async def run_synthetic_benchmark(*, report_path: Path | None = None) -> dict:
    """Execute the deterministic 5-category Iacon retrieval benchmark and return full metrics."""
    with tempfile.TemporaryDirectory(prefix="speda-iacon-bench-", ignore_cleanup_errors=True) as tmp:
        db_path = Path(tmp) / "iacon_bench.sqlite3"
        active_info = await build_synthetic_corpus(db_path)

        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        store = MemoryStore(sessions)
        catalogue = Catalogue(store)
        orion = Orion(catalogue, _ZeroCallBudget(), model_policy=None, prompts=lambda _: "")

        # Run standard startup warm + provider-free Orion maintenance cycle
        await store.warm_search()
        if hasattr(store, "_warm_task") and store._warm_task is not None:
            await asyncio.wait([store._warm_task], timeout=15.0)
        maint_ctx = AgentContext(
            user_id=1, session_id=0, request_id="bench-drain", triggered_by="n8n",
            trigger_payload={}, output_mode="silent", model="unused", system_prompt="",
            conversation_history=[], db=None, timezone="Europe/Istanbul", agent_id="orion", task_role="background",
        )
        await orion.drain(maint_ctx, limit=0)

        async with sessions() as db:
            unit_count = await db.scalar(select(func.count()).select_from(MemoryServingUnit)) or 0
            owner_source_count = await db.scalar(
                select(func.count()).select_from(MemoryChange).where(
                    MemoryChange.user_id == 1, MemoryChange.source_role == "owner", MemoryChange.revoked.is_(False)
                )
            ) or 0
            unit_emb_count = await db.scalar(
                select(func.count()).select_from(MemoryEmbedding).where(MemoryEmbedding.target_kind == "unit")
            ) or 0
            source_emb_count = await db.scalar(
                select(func.count()).select_from(MemoryEmbedding).where(MemoryEmbedding.target_kind == "source")
            ) or 0
            msg_count = await db.scalar(select(func.count()).select_from(Message)) or 0

        runtime = MemoryRuntime(store)
        lookup_skill = MemoryLookupSkill(runtime, catalogue=catalogue)

        case_results: list[dict] = []
        prepare_ms_list: list[float] = []
        lookup_ms_list: list[float] = []
        loop_lags_ms: list[float] = []

        for case in BENCHMARK_CASES:
            prompt_iso = datetime(2026, 12, 5, 12, 5, tzinfo=timezone.utc).isoformat()
            if case.mode == "prepare":
                ctx = AgentContext(
                    user_id=1, session_id=999, request_id=f"bench-{case.case_id}",
                    triggered_by="user", trigger_payload={}, output_mode="respond",
                    model="unused", system_prompt="",
                    conversation_history=[{"role": "user", "content": case.query}],
                    db=None, timezone="Europe/Istanbul", agent_id="speda",
                    allowed_tools=frozenset({"memory_lookup"}),
                    prompt_datetime=prompt_iso,
                )
                pkt, elapsed_ms, lag_ms = await _measure_with_loop_lag(runtime.prepare(ctx))
                prepare_ms_list.append(elapsed_ms)
                loop_lags_ms.append(lag_ms)
                items = list(pkt.blocks)
                omissions = list(pkt.omissions)
                status = pkt.status
            elif case.mode == "prepare_room_episodic":
                ctx = AgentContext(
                    user_id=1, session_id=active_info["session_id"], request_id=f"bench-{case.case_id}",
                    triggered_by="user", trigger_payload={}, output_mode="respond",
                    model="unused", system_prompt="",
                    conversation_history=[{"role": "user", "content": f"[Owner message, room event 1]\n{case.query}"}],
                    db=None, timezone="Europe/Istanbul", agent_id="speda",
                    room_id=active_info["room_id"], run_id=active_info["run_id"],
                    allowed_tools=frozenset({"memory_lookup"}),
                    prompt_datetime=prompt_iso,
                )
                pkt, elapsed_ms, lag_ms = await _measure_with_loop_lag(runtime.prepare(ctx))
                prepare_ms_list.append(elapsed_ms)
                loop_lags_ms.append(lag_ms)
                items = [json.dumps(r, ensure_ascii=False) for r in pkt.recent_conversation] + list(pkt.blocks)
                omissions = list(pkt.omissions)
                status = pkt.status
            elif case.mode == "lookup":
                ctx = AgentContext(
                    user_id=1, session_id=999, request_id=f"bench-{case.case_id}",
                    triggered_by="user", trigger_payload={}, output_mode="respond",
                    model="unused", system_prompt="",
                    conversation_history=[{"role": "user", "content": case.query}],
                    db=None, timezone="Europe/Istanbul", agent_id="speda",
                    allowed_tools=frozenset({"memory_lookup"}),
                    prompt_datetime=prompt_iso,
                )
                if case.as_of is not None:
                    args = {"query": case.query, "corpus": "personal", "on_date": case.as_of.isoformat()}
                    raw, elapsed_ms, lag_ms = await _measure_with_loop_lag(lookup_skill.execute(args, ctx))
                    parsed = json.loads(raw)
                    items = [json.dumps(e, ensure_ascii=False) for e in parsed.get("evidence", [])]
                    omissions = list(parsed.get("limitations", []))
                    status = parsed.get("status", "unknown")
                else:
                    pkt, elapsed_ms, lag_ms = await _measure_with_loop_lag(runtime.lookup(ctx, case.query))
                    items = list(pkt.blocks)
                    omissions = list(pkt.omissions)
                    status = pkt.status
                lookup_ms_list.append(elapsed_ms)
                loop_lags_ms.append(lag_ms)
            elif case.mode == "archive_episode":
                ctx = AgentContext(
                    user_id=1, session_id=active_info["session_id"], request_id=f"bench-{case.case_id}",
                    triggered_by="user", trigger_payload={}, output_mode="respond",
                    model="unused", system_prompt="",
                    conversation_history=[{"role": "user", "content": case.query}],
                    db=None, timezone="Europe/Istanbul", agent_id="speda",
                    room_id=active_info["room_id"], run_id=active_info["run_id"],
                    allowed_tools=frozenset({"memory_lookup"}),
                    prompt_datetime=prompt_iso,
                )
                raw, elapsed_ms, lag_ms = await _measure_with_loop_lag(
                    lookup_skill.execute(
                        {"query": case.query, "corpus": "conversation_history", "archive_strategy": "episode", "limit": 6},
                        ctx,
                    )
                )
                lookup_ms_list.append(elapsed_ms)
                loop_lags_ms.append(lag_ms)
                parsed = json.loads(raw)
                items = [json.dumps(r, ensure_ascii=False) for r in parsed.get("results", [])]
                omissions = [parsed.get("reason", "")] if parsed.get("reason") else []
                status = parsed.get("status", "unknown")
            else:
                raise ValueError(f"Unknown benchmark mode: {case.mode}")

            passed, rr, leaked = _score_items_and_rank(items, case)
            omission_ok = True
            if case.expect_omission_substr:
                omission_ok = any(case.expect_omission_substr.lower() in om.lower() for om in omissions)
                passed = passed and omission_ok

            case_results.append({
                "case_id": case.case_id,
                "category": case.category,
                "mode": case.mode,
                "passed": passed,
                "reciprocal_rank": round(rr, 4),
                "leaked_forbidden": leaked,
                "omission_ok": omission_ok,
                "status": status,
                "elapsed_ms": round(elapsed_ms, 2),
                "max_loop_lag_ms": round(lag_ms, 2),
                "returned_count": len(items),
            })

        await engine.dispose()

        # Read-only snapshot verification (PRAGMA query_only=ON on cold MemoryStore)
        ro_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")

        @event.listens_for(ro_engine.sync_engine, "connect")
        def _set_readonly(conn, _):
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA busy_timeout=100")

        ro_sessions = async_sessionmaker(ro_engine, expire_on_commit=False)
        ro_store = MemoryStore(ro_sessions)
        ro_runtime = MemoryRuntime(ro_store)
        ro_ctx = AgentContext(
            user_id=1, session_id=999, request_id="bench-readonly",
            triggered_by="user", trigger_payload={}, output_mode="silent",
            model="unused", system_prompt="",
            conversation_history=[{"role": "user", "content": "What hot drink do I prefer in the morning?"}],
            db=None, timezone="Europe/Istanbul", agent_id="speda",
            allowed_tools=frozenset({"memory_lookup"}),
        )
        ro_pkt = await ro_runtime.prepare(ro_ctx)
        ro_blob = packet_json(ro_pkt)
        readonly_semantic_ok = (ro_pkt.status not in {"unavailable", "deadline"}) and ("şekersiz filtre kahve" in ro_blob)
        await ro_engine.dispose()

    by_category = {}
    for cat in CATEGORIES:
        cat_rows = [r for r in case_results if r["category"] == cat]
        by_category[cat] = {
            "passed": sum(1 for r in cat_rows if r["passed"]),
            "total": len(cat_rows),
            "accuracy": round(sum(1 for r in cat_rows if r["passed"]) / max(1, len(cat_rows)), 4),
            "mrr": round(float(np.mean([r["reciprocal_rank"] for r in cat_rows])) if cat_rows else 0.0, 4),
        }

    forbidden_cases = [r for r, c in zip(case_results, BENCHMARK_CASES) if c.forbidden]
    omission_cases = [r for r, c in zip(case_results, BENCHMARK_CASES) if c.expect_omission_substr]

    summary = {
        "benchmark_version": BENCHMARK_VERSION,
        "corpus_counts": {
            "serving_units": unit_count,
            "owner_sources": owner_source_count,
            "messages": msg_count,
            "persisted_unit_embeddings": unit_emb_count,
            "persisted_source_embeddings": source_emb_count,
        },
        "overall": {
            "passed": sum(1 for r in case_results if r["passed"]),
            "total": len(case_results),
            "accuracy": round(sum(1 for r in case_results if r["passed"]) / len(case_results), 4),
            "mrr": round(float(np.mean([r["reciprocal_rank"] for r in case_results])), 4),
            "superseded_leak_rate": round(
                sum(1 for r in forbidden_cases if r["leaked_forbidden"]) / max(1, len(forbidden_cases)), 4
            ),
            "omission_fidelity": round(
                sum(1 for r in omission_cases if r["omission_ok"]) / max(1, len(omission_cases)), 4
            ),
            "prepare_p50_ms": round(statistics.median(prepare_ms_list), 2) if prepare_ms_list else 0.0,
            "prepare_p95_ms": round(float(np.percentile(prepare_ms_list, 95)), 2) if prepare_ms_list else 0.0,
            "lookup_p50_ms": round(statistics.median(lookup_ms_list), 2) if lookup_ms_list else 0.0,
            "lookup_p95_ms": round(float(np.percentile(lookup_ms_list, 95)), 2) if lookup_ms_list else 0.0,
            "max_event_loop_lag_ms": round(max(loop_lags_ms, default=0.0), 2),
            "readonly_semantic_ok": readonly_semantic_ok,
        },
        "by_category": by_category,
        "cases": case_results,
    }
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary
