"""Existing knowledge editor contracts, backed exclusively by Catalogue.apply."""
import json
from pathlib import PurePosixPath
from uuid import uuid4
from sqlalchemy import select
from app.models.client_memory import ClientMemoryPath
from app.models.iacon import IaconNarrative, IaconRecord, IaconRevision, IaconLink, IaconSourceRetirement
from app.models.memory_serving import MemoryChange
from app.schemas.iacon import Command
from app.services.coordination_budget import CoordinationError, insert_for
from app.services.iacon_catalogue import Conflict, evidence_scope, record_scope
from app.services.memory_store import capture_source


def checked_path(path):
    if (not path.startswith("/memories/") or len(path) > 256 or "\\" in path or
            any(p in {".", ".."} or p.startswith(".") for p in path.split("/")[2:]) or
            str(PurePosixPath(path)) != path or not path.endswith((".md", ".json"))):
        raise ValueError("Use a visible .md or .json path under /memories/")
    return path


def content(record):
    return record.payload["content"] if record.kind == "document" else json.dumps(
        record.payload, ensure_ascii=False, indent=2, sort_keys=True)


# Where each kind of record keeps the words a person reads and corrects.
TEXT_FIELD = {"entity": "description", "claim": "text", "preference": "text", "pattern": "text",
              "episode": "description", "state": "summary", "document": "content"}
BANKS = ("person", "organization", "place", "project", "course", "event", "open", "fact",
         "preference", "pattern", "closed", "original")


def bank(record):
    if record.kind == "entity":
        return record.payload["entity_type"]
    if record.kind == "state":
        return "closed" if record.payload.get("closed_on") else "open"
    return {"claim": "fact", "episode": "event", "document": "original"}.get(record.kind, record.kind)


class ClientMemory:
    def __init__(self, catalogue):
        self.catalogue, self.sessions = catalogue, catalogue.sessions

    async def _bind(self, db, owner, record):
        old = await db.get(ClientMemoryPath, (owner, record.id))
        if old:
            return old
        fallback = f"/memories/iacon/{record.kind}/{record.id}." + ("md" if record.kind == "document" else "json")
        path = record.title if record.kind == "document" else fallback
        try:
            checked_path(path)
        except ValueError:
            path = fallback
        for candidate in dict.fromkeys([path, fallback]):
            await db.execute(insert_for(db, ClientMemoryPath).values(user_id=owner,
                record_id=record.id, path=candidate).on_conflict_do_nothing())
            bound = await db.get(ClientMemoryPath, (owner, record.id))
            if bound:
                return bound
        raise Conflict("Memory path is already in use")

    async def _sources(self, db, owner, record):
        return {s.id: s for s in (await db.execute(select(MemoryChange).where(
            MemoryChange.user_id == owner, MemoryChange.id.in_([e["source_id"] for e in record.evidence]),
            MemoryChange.revoked.is_(False)))).scalars()}

    async def _view(self, db, owner, record, binding=None):
        binding = binding or await self._bind(db, owner, record)
        sources = await self._sources(db, owner, record)
        return self._present(record, binding.path, sources,
                             await self.catalogue.scope(db, owner, record, sources))

    @staticmethod
    def _present(record, path, sources, scope):
        active = len(sources) == len({e["source_id"] for e in record.evidence})
        # Imported state/ledger projections remain visible, never another state writer.
        editable = active and scope["eligible_for_context"] and not any(
            s.provenance.get("historical", False) for s in sources.values())
        return {"path": path, "content": content(record),
                "display_title": None if record.title.startswith("/memories/") else record.title,
                "updated_at": record.updated_at.isoformat(), "editable": editable,
                "record_id": record.id, "kind": record.kind, "version": record.version,
                "authority": "iacon", "evidence_scope": scope}

    async def files(self, owner):
        async with self.sessions() as db, db.begin():
            return sorted((view for _, view in await self._listing(db, owner)), key=lambda r: r["path"])

    async def board(self, owner):
        """The whole memory as its banks: every record readable, with what it is connected to."""
        async with self.sessions() as db, db.begin():
            listing = await self._listing(db, owner)
            shown = {record.id for record, _ in listing}
            related = {i: {} for i in shown}
            for source, target, relation in (await db.execute(select(IaconLink.source_id, IaconLink.target_id,
                    IaconLink.relation).where(IaconLink.user_id == owner).order_by(IaconLink.id))).all():
                if source in shown and target in shown and source != target:
                    related[source].setdefault(target, relation)
                    related[target].setdefault(source, relation)
            chapters = (await db.execute(select(IaconNarrative).where(IaconNarrative.user_id == owner,
                IaconNarrative.tier == "chapter", IaconNarrative.status == "accepted").order_by(
                    IaconNarrative.updated_at.desc(), IaconNarrative.id))).scalars().all()
            records = []
            for record, view in listing:
                p = record.payload
                records.append({**view, "bank": bank(record),
                    # Only the state and document editors work on the stored form.
                    "content": view["content"] if record.kind in {"state", "document"} else "",
                    "title": record.title.rsplit("/", 1)[-1].removesuffix(".md")
                             if record.title.startswith("/memories/") else record.title,
                    # Originals are fetched in full only through their own content.
                    "text": "" if record.kind == "document" else str(p.get(TEXT_FIELD[record.kind]) or ""),
                    "aliases": p.get("aliases") or [],
                    "date": p.get("occurred_on") or p.get("starts_on") or p.get("valid_from"),
                    "until": p.get("occurred_until") or p.get("ends_on") or p.get("valid_until"),
                    "status": p.get("status"), "salience": p.get("salience"), "review_on": p.get("review_on"),
                    "question": p.get("question"), "ends_when": p.get("ends_when"),
                    "countermeasure": p.get("countermeasure"),
                    "related": [{"record_id": i, "relation": r} for i, r in related[record.id].items()]})
            records.sort(key=lambda r: (r["title"].casefold(), r["record_id"]))
            return {"banks": [{"id": b, "count": sum(r["bank"] == b for r in records)} for b in BANKS],
                    "records": records,
                    "chapters": [{"id": c.id, "title": c.title, "summary": c.summary_markdown,
                                  "updated_at": c.updated_at.isoformat(),
                                  "record_ids": [i for i in c.source_record_ids if i in shown]} for c in chapters]}

    async def origin(self, owner, record_id):
        """Where one record came from, in the words that were said, and how it has changed."""
        async with self.sessions() as db:
            record = await db.get(IaconRecord, record_id)
            if not record or record.user_id != owner:
                raise KeyError("Memory record not found")
            rows = (await db.execute(select(IaconRevision).where(IaconRevision.record_id == record.id)
                .order_by(IaconRevision.version.desc()).limit(50))).scalars().all()
            # An edit replaces the evidence, so the first words are in the earlier versions.
            evidence = {(e["source_id"], e["quote"]): e
                        for e in [e for r in reversed(rows) for e in r.snapshot["evidence"]] + record.evidence}
            sources = {s.id: s for s in (await db.execute(select(MemoryChange).where(
                MemoryChange.user_id == owner, MemoryChange.revoked.is_(False),
                MemoryChange.id.in_({e["source_id"] for e in evidence.values()})))).scalars()}
            said = []
            for e in evidence.values():
                source = sources.get(e["source_id"])
                # The owner's own edits are the history below, not something that was said.
                if source and not source.source_key.startswith(("owner-editor:", "owner-state:")):
                    said.append({"quote": e["quote"], "by": source.source_role,
                                 "at": source.created_at.isoformat()})
            return {"said": said, "history": [{"id": r.id, "by": r.actor, "at": r.created_at.isoformat(),
                "title": r.snapshot["title"], "removed": r.snapshot["status"] == "retracted",
                "text": str(r.snapshot["payload"].get(TEXT_FIELD[r.snapshot["kind"]]) or "")[:8000]} for r in rows]}

    async def edit(self, owner, record_id, body):
        """The owner's correction of one record, in plain words rather than stored JSON."""
        async with self.sessions() as db, db.begin():
            record = await db.get(IaconRecord, record_id)
            if not record or record.user_id != owner or record.status != "accepted":
                raise KeyError("Memory record not found")
            if record.version != body.expected_version:
                raise Conflict("Memory record changed")
            if record.kind in {"document", "state"}:
                raise ValueError("Use this record's own editor")
            payload = {**record.payload, TEXT_FIELD[record.kind]: body.text.strip()}
            if record.kind == "entity" and body.aliases is not None:
                payload["aliases"] = list(dict.fromkeys(a.strip() for a in body.aliases if a.strip()))
            await self._write(db, owner, record, text=json.dumps(payload, ensure_ascii=False), title=body.title)
            return await self._view(db, owner, record)

    async def _listing(self, db, owner):
        """Every visible record with its editor view, loaded in a few queries."""
        records = (await db.execute(select(IaconRecord).where(IaconRecord.user_id == owner,
            IaconRecord.status == "accepted").order_by(IaconRecord.id).limit(10001))).scalars().all()
        if len(records) > 10000:
            raise CoordinationError("editor_limit", "Use the paginated Iacon catalogue for this collection", 413)
        records = [r for r in records if not (
            r.kind == "document" and any(p.startswith(".") for p in r.title.split("/")))]
        # Load the whole listing's paths and evidence in a few queries. Per-record
        # queries held the event loop for over a minute on a full catalogue.
        paths = dict((await db.execute(select(ClientMemoryPath.record_id, ClientMemoryPath.path)
            .where(ClientMemoryPath.user_id == owner))).tuples().all())
        ids = sorted({e["source_id"] for r in records for e in r.evidence})
        sources, retired = {}, set()
        for start in range(0, len(ids), 5000):
            chunk = ids[start:start + 5000]
            sources.update({s.id: s for s in await db.execute(select(MemoryChange.id,
                MemoryChange.provenance, MemoryChange.source_role).where(
                MemoryChange.user_id == owner, MemoryChange.id.in_(chunk),
                MemoryChange.revoked.is_(False)))})
            retired.update(await db.scalars(select(IaconSourceRetirement.source_id).where(
                IaconSourceRetirement.user_id == owner, IaconSourceRetirement.source_id.in_(chunk))))
        result = []
        for record in records:
            path = paths.get(record.id) or (await self._bind(db, owner, record)).path
            own = {e["source_id"]: sources[e["source_id"]] for e in record.evidence
                   if e["source_id"] in sources}
            result.append((record, self._present(record, path, own,
                record_scope(record, own, retired=not retired.isdisjoint(own)))))
        return result

    async def _resolve(self, db, owner, path):
        binding = (await db.execute(select(ClientMemoryPath).where(
            ClientMemoryPath.user_id == owner, ClientMemoryPath.path == checked_path(path)))).scalar_one_or_none()
        if binding:
            return await db.get(IaconRecord, binding.record_id), binding
        # Paths can be used directly before the first editor listing after import.
        record = (await db.execute(select(IaconRecord).where(IaconRecord.user_id == owner,
            IaconRecord.kind == "document", IaconRecord.title == path).order_by(IaconRecord.id).limit(1))).scalar_one_or_none()
        if record:
            return record, await self._bind(db, owner, record)
        raise KeyError("Memory record not found")

    async def _write(self, db, owner, record, *, text=None, retract=False, title=None, restore=None):
        view = await self._view(db, owner, record)
        if not view["editable"]:
            raise ValueError("This retained source is read-only; correct its governed Iacon record instead")
        chosen = restore or {"kind": record.kind, "title": record.title, "payload": record.payload}
        payload = dict(chosen["payload"])
        if text is not None:
            payload = {**payload, "content": text} if record.kind == "document" else json.loads(text)
        links = [{"target_id": l.target_id, "relation": l.relation} for l in (await db.execute(
            select(IaconLink).where(IaconLink.source_id == record.id))).scalars()]
        if restore is not None:
            links = restore.get("links", links)
        assertion = json.dumps({"action": "owner_retract" if retract else "owner_correction",
            "record_id": record.id, "payload": payload, "title": title or chosen["title"]}, ensure_ascii=False)
        scope = {}
        if restore:
            original_ids = [e["source_id"] for e in restore["evidence"]]
            originals = {s.id: s for s in (await db.execute(select(MemoryChange).where(
                MemoryChange.user_id == owner, MemoryChange.id.in_(original_ids),
                MemoryChange.revoked.is_(False)))).scalars()}
            if set(originals) != set(original_ids):
                raise ValueError("The revision's evidence has been withdrawn")
            from types import SimpleNamespace
            # Explicit restoration is a new owner act, but preserves the selected
            # edition's original date/archive qualifiers. Serving retirement alone
            # does not prevent intentionally restoring that edition.
            scope = evidence_scope(SimpleNamespace(payload=payload), originals)
        if title is not None and text is None and restore is None and not retract:
            evidence = record.evidence  # Moving a label does not renew its knowledge.
        else:
            source = await capture_source(db, user_id=owner, source_key="owner-editor:" + uuid4().hex,
                content=assertion, source_role='quoted' if record.kind == 'document' else 'owner',
                provenance={"writer": "knowledge_editor", "record_id": record.id,
                    **scope})
            evidence = [{"source_id": source.id, "start": 0, "end": min(len(assertion), 8000),
                         "quote": assertion[:8000]}]
        await self.catalogue.apply(owner, Command(command_id="editor:" + uuid4().hex,
            record_id=record.id, expected_version=record.version, kind=record.kind,
            title=title or chosen["title"], payload=payload,
            evidence=evidence, links=links, retract=retract), db=db)
        await db.refresh(record)

    async def commit(self, owner, path, text, expected):
        async with self.sessions() as db, db.begin():
            try:
                record, binding = await self._resolve(db, owner, path)
            except KeyError:
                if expected is not None:
                    raise Conflict("Memory record disappeared; reload before saving")
                source = await capture_source(db, user_id=owner, source_key="owner-editor:" + uuid4().hex,
                    content=text, source_role='quoted', provenance={"writer": "knowledge_editor"})
                created = await self.catalogue.apply(owner, Command(command_id="editor:" + uuid4().hex,
                    kind="document", title=checked_path(path), payload={"content": text},
                    evidence=[{"source_id": source.id, "start": 0, "end": min(len(text), 8000), "quote": text[:8000]}]), db=db)
                record = await db.get(IaconRecord, created["id"])
                binding = await self._bind(db, owner, record)
                if binding.path != path:
                    raise Conflict("Memory path is already in use")
            else:
                current = await self._view(db, owner, record, binding)
                if record.status != "accepted" or expected != current["updated_at"]:
                    raise CoordinationError("memory_conflict", {"message": "Reload before saving.", "current": current}, 409)
                await self._write(db, owner, record, text=text)
            return await self._view(db, owner, record, binding)

    async def save_state(self, owner, body):
        async with self.sessions() as db, db.begin():
            links = []
            if body.record_id:
                record = await db.get(IaconRecord, body.record_id)
                if not record or record.user_id != owner or record.kind != "state" or record.status != "accepted":
                    raise KeyError("State not found")
                links = [{"target_id": row.target_id, "relation": row.relation} for row in await db.scalars(
                    select(IaconLink).where(IaconLink.source_id == record.id)
                    .order_by(IaconLink.target_id, IaconLink.relation))]
            payload = body.state.model_dump(mode="json")
            assertion = json.dumps({"title": body.title, "state": payload}, ensure_ascii=False)
            source = await capture_source(db, user_id=owner, source_key="owner-state:" + body.request_id,
                content=assertion, provenance={"writer": "state_editor"})
            source.outcome = "iacon_interpreted"
            result = await self.catalogue.apply(owner, Command(command_id="owner-state:" + body.request_id,
                record_id=body.record_id, expected_version=body.expected_version, kind="state",
                title=body.title, payload=payload, links=links,
                evidence=[{"source_id": source.id, "start": 0, "end": min(len(assertion), 8000),
                           "quote": assertion[:8000]}]), db=db)
            return await self._view(db, owner, await db.get(IaconRecord, result["id"]))

    async def retire(self, owner, path):
        async with self.sessions() as db, db.begin():
            record, _ = await self._resolve(db, owner, path)
            if record.status == "retracted":
                return {"deleted": path, "bytes": len(content(record)), "recoverable": True}
            size = len(content(record))
            await self._write(db, owner, record, retract=True)
            return {"deleted": path, "bytes": size, "recoverable": True}

    async def rename(self, owner, old, new):
        checked_path(new)
        async with self.sessions() as db, db.begin():
            record, binding = await self._resolve(db, owner, old)
            exists = await db.scalar(select(ClientMemoryPath.record_id).where(
                ClientMemoryPath.user_id == owner, ClientMemoryPath.path == new))
            if exists and exists != record.id:
                raise Conflict("Memory path is already in use")
            await self._write(db, owner, record, title=new)
            binding.path = new
            await db.flush()
            return await self._view(db, owner, record, binding)

    async def revisions(self, owner, path):
        async with self.sessions() as db, db.begin():
            record, _ = await self._resolve(db, owner, path)
            rows = (await db.execute(select(IaconRevision).where(IaconRevision.record_id == record.id)
                .order_by(IaconRevision.version).limit(10001))).scalars().all()
            if len(rows) > 10000:
                raise ValueError("Use the Iacon catalogue for this revision history")
            result, previous = [], None
            for rev in rows:
                data = rev.snapshot
                after = data["payload"]["content"] if data["kind"] == "document" else json.dumps(
                    data["payload"], ensure_ascii=False, indent=2, sort_keys=True)
                result.append({"id": rev.id, "path": path, "author": rev.actor,
                    "action": "delete" if data["status"] == "retracted" else "commit",
                    "created_at": rev.created_at.isoformat(), "before": previous,
                    "after": None if data["status"] == "retracted" else after})
                previous = after
            return list(reversed(result))

    async def restore(self, owner, revision_id):
        async with self.sessions() as db, db.begin():
            rev = (await db.execute(select(IaconRevision).join(IaconRecord,
                IaconRevision.record_id == IaconRecord.id).where(IaconRecord.user_id == owner,
                IaconRevision.id == revision_id))).scalar_one_or_none()
            if not rev:
                raise KeyError("Revision not found")
            record = await db.get(IaconRecord, rev.record_id)
            await self._write(db, owner, record, restore=rev.snapshot)
            return await self._view(db, owner, record)
