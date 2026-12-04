from app.skills.base import Skill
from app.services.memory_runtime import packet_json
import asyncio
import json
from time import monotonic


class MemoryLookupSkill(Skill):
    name = "memory_lookup"
    read_only = True
    description = (
        "Retrieve source-linked evidence from Iacon, including Hisar Hall of Records documents. "
        "For an answer from a Hall of Records document, search with its topic or title and supply on_date "
        "for a specific day such as today. Use list for catalogue questions and read when you already have a document ID. "
        "Use personal memory for a specific person, past event, or exact source detail missing from the supplied context. "
        "One fresh lookup is allowed per coordination round; its evidence is shared with colleagues and return turns. "
        "A repeated lookup returns the retained evidence without performing another search. "
        "Returns attributed evidence, ambiguity and incomplete-coverage status within one shared turn budget."
    )
    input_schema = {"type": "object", "properties": {
        "query": {"type": "string", "maxLength": 2000},
        "corpus": {"type": "string", "enum": ["personal", "hall_of_records", "conversation_history"]},
        "after": {"type":"string", "maxLength":10, "description":"Inclusive owner-local YYYY-MM-DD archive date."},
        "before": {"type":"string", "maxLength":10, "description":"Inclusive owner-local YYYY-MM-DD archive date."},
        "before_message_id": {"type":"integer", "minimum":1},
        "archive_strategy": {"enum":["literal","episode"], "description":"Use episode for a thematic retrospective and literal for exact wording or pagination."},
        "limit": {"type":"integer", "minimum":1, "maximum":8},
        "operation": {"type":"string", "enum":["search","list","read"], "description":"Hall of Records search returns evidence. List returns catalogue metadata only. Read requires one known document ID. Each operation uses the single lookup batch."},
        "on_date": {"type":"string", "pattern":r"^\d{4}-\d{2}-\d{2}$",
                    "description":"Owner-local YYYY-MM-DD for a Hall of Records search of date-specific material."},
        "document_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
        "revision_id": {"type":"string", "maxLength":128},
        "page": {"type":"integer", "minimum":1},
        "record_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
        "offset": {"type": "integer", "minimum": 0},
        "source_ids": {"type": "array", "items": {"type": "integer"}, "maxItems": 8}},
        "required": ["query"], "additionalProperties": False}

    def __init__(self, runtime, library=None, catalogue=None):
        self.runtime = runtime
        self.library = library
        self.catalogue = catalogue

    def offered(self, context):
        return True

    async def execute(self, args, context):
        retained = context.memory_budget.lookup_results
        if context.memory_budget.lookup_batches >= 1:
            return json.dumps({"status": "budget_exhausted",
                "evidence": [],
                "reason": "The shared lookup has already run. Use its exact evidence below; the tool is configured.",
                "retained_lookups": retained}, ensure_ascii=False)
        result = await self._execute(args, context)
        try:
            evidence = json.loads(result)
        except (ValueError, TypeError):
            return result
        if evidence.get("evidence") or evidence.get("results") or evidence.get("record_id") or evidence.get("documents") or evidence.get('catalogue_records'):
            retained.append({"query": args.get("query", ""), "corpus": args.get("corpus", "personal"),
                "result": evidence})
        return result

    async def _execute(self, args, context):
        query = args.get("query", "")
        ids = args.get("source_ids", [])
        if not isinstance(query, str) or len(query) > 2000 or not isinstance(ids, list) or len(ids) > 8 or any(type(i) is not int for i in ids):
            return '{"status":"unavailable","reason":"Invalid bounded memory query"}'
        if args.get("record_id"):
            return await self._record(context, args["record_id"], args.get("offset", 0))
        if args.get("corpus") == "hall_of_records":
            return await self._library(context, query, args.get("document_ids"),args)
        if args.get('corpus')=='conversation_history':
            return await self._history(context,query,args)
        if args.get('operation','search')!='search':
            return '{"status":"unavailable","reason":"Personal retrieval uses search or an exact record_id"}'
        as_of = None
        if args.get("on_date") is not None:
            from datetime import date
            try:
                as_of = date.fromisoformat(str(args["on_date"]))
            except (TypeError, ValueError):
                return '{"status":"unavailable","reason":"Use a valid YYYY-MM-DD on_date"}'
        return packet_json(await self.runtime.lookup(context, query, source_ids=ids, as_of=as_of))

    async def _history(self, context, query, args):
        from app.services.history_lookup import search_archive
        from app.services.memory_query import query_terms
        from app.schemas.memory_runtime import Deadline
        budget=context.memory_budget
        if budget.lookup_batches>=1: return '{"status":"budget_exhausted"}'
        budget.lookup_batches+=1
        started=monotonic()
        remaining = min(2.5, max(0, 5 - budget.elapsed_seconds))
        options = dict(after=args.get('after'), before=args.get('before'),
                       limit=args.get('limit', 6), cursor=args.get('before_message_id'))
        is_episode = args.get('archive_strategy') == 'episode' and not options['cursor']
        can_try_recent = bool(query.strip() and context.run_id and not any(
            options[key] is not None for key in ('after', 'before', 'cursor')))

        async def read(seconds, *, recent=False):
            deadline = Deadline.after(seconds)
            async with asyncio.timeout(deadline.remaining()):
                store = self.runtime.store
                q_vec = None
                if (is_episode or recent) and query.strip() and getattr(store, 'semantic', None) and store.semantic.enabled:
                    q_vec = await store.semantic.embed_query(query)
                async with store.reader(deadline) as db:
                    anchor_mids = ()
                    if (is_episode or recent) and query.strip() and hasattr(store, 'matching_episode_anchors'):
                        _, anchor_mids = await store.matching_episode_anchors(
                            db, context.user_id, query_terms(query), query_vec=q_vec, limit=20
                        )
                    return await search_archive(db, context, query, recent=recent,
                                                episode=is_episode,
                                                anchor_message_ids=anchor_mids,
                                                **options)

        try:
            reserve = remaining / 5 if can_try_recent else 0
            try:
                result = await read(remaining - reserve)
            except (TimeoutError, OSError) as exc:
                result = {'status':'unavailable', 'reason': 'Archive retrieval exceeded its deadline'
                          if isinstance(exc, TimeoutError) else 'Archive unavailable'}
            if can_try_recent and (result.get('status') == 'unavailable' or not result.get('results')):
                time_left = remaining - (monotonic() - started)
                if time_left > 0:
                    try:
                        alternate = await read(time_left, recent=True)
                    except (TimeoutError, OSError):
                        alternate = {}
                    if alternate.get('results'):
                        result = {**alternate, 'reason': 'Full archive coverage unavailable. Recent evidence only.'}
            ceiling=min(budget.lookup_limit,budget.turn_limit-budget.used)
            while len(json.dumps(result,ensure_ascii=False).encode())>ceiling and result.get('results'):
                omitted=result['results'].pop()
                result.update(status='partial',has_more=True)
                if result.get('coverage') not in {'recent_bounded', 'ranked_bounded'}:
                    result['next_before_message_id'] = omitted['message_id'] + 1
            encoded=json.dumps(result,ensure_ascii=False)
            if len(encoded.encode())>ceiling: return '{"status":"budget_exhausted"}'
            budget.used+=len(encoded.encode())
            return encoded
        except ValueError:
            return '{"status":"unavailable","reason":"Use valid owner-local archive dates"}'
        except TimeoutError:
            return '{"status":"unavailable","reason":"Archive retrieval exceeded its deadline"}'
        except Exception: return '{"status":"unavailable","reason":"Archive unavailable within the retrieval deadline"}'
        finally: budget.elapsed_seconds+=monotonic()-started

    async def _record(self, context, identity, offset):
        budget = context.memory_budget
        if not self.catalogue or budget.lookup_batches >= 1:
            return '{"status":"unavailable","reason":"Lookup unavailable or turn batch used"}'
        if type(offset) is not int or offset < 0:
            return '{"status":"invalid_offset"}'
        budget.lookup_batches += 1
        started = monotonic()
        try:
            async with asyncio.timeout(min(2.5, max(0, 5-budget.elapsed_seconds))):
                row = await self.catalogue.get(context.user_id, identity)
            if row["status"] != "accepted" or row["evidence_status"] != "active":
                return '{"status":"withdrawn"}'
            ceiling = min(budget.lookup_limit, budget.turn_limit-budget.used)
            body = row["payload"].get("content") if row["kind"] == "document" else json.dumps(row["payload"], ensure_ascii=False)
            body = body or ""
            result = {"record_id": row["id"], "version": row["version"], "title": row["title"],
                "kind": row["kind"], "source_ids": list({e["source_id"] for e in row["evidence"]}),
                "evidence_scope": row["evidence_scope"], "warnings": [],
                "offset": offset, "text": body[offset:offset+2000], "next_offset": None,
                "warning": "Record excerpt; surrounding native structure may be omitted"}
            if row["evidence_scope"]["historical"]:
                result["warnings"].append("historical; not evidence of current status")
            if not row["evidence_scope"]["eligible_for_context"]:
                result["warnings"].append("Retained source excluded from automatic context; do not assert it as current")
            while result["text"] and len(json.dumps(result, ensure_ascii=False).encode()) + 64 > ceiling:
                result["text"] = result["text"][:-100]
            end = offset + len(result["text"])
            result["next_offset"] = end if end < len(body) else None
            encoded = json.dumps(result, ensure_ascii=False)
            if len(encoded.encode()) > ceiling:
                return '{"status":"budget_exhausted"}'
            budget.used += len(encoded.encode())
            return encoded
        except (KeyError, TimeoutError):
            return '{"status":"unavailable"}'
        finally:
            budget.elapsed_seconds += monotonic()-started

    async def _library(self, context, query, document_ids, args=None):
        args = args or {}
        budget = context.memory_budget
        if not self.library or budget.lookup_batches >= 1:
            return '{"status":"unavailable","reason":"Lookup unavailable or turn batch used"}'
        if document_ids is not None and (not isinstance(document_ids, list) or len(document_ids) > 8
                                        or any(not isinstance(i, str) or len(i) > 128 for i in document_ids)):
            return '{"status":"unavailable","reason":"Invalid document IDs"}'
        budget.lookup_batches += 1
        started = monotonic()
        try:
            async with asyncio.timeout(min(2.5, max(0, 5 - budget.elapsed_seconds))):
                operation = args.get('operation','search')
                if operation=='list':
                    result = (await self.library.list_documents(context,offset=args.get('offset',0),limit=8)).model_dump(mode='json')
                elif operation=='read':
                    if not document_ids or len(document_ids)!=1:
                        return '{"status":"unavailable","reason":"Exact reading requires one document ID"}'
                    result = (await self.library.read_passage(context,document_ids[0],page=args.get('page'),
                        revision_id=args.get('revision_id'),offset=args.get('offset',0),limit=4)).model_dump(mode='json')
                    # Evidence results already carry content and citation IDs.
                    result.pop('passages',None)
                    result.pop('citation_ids',None)
                elif operation=='search':
                    result = (await self.library.search(context, query, doc_ids=document_ids,
                        on_date=args.get('on_date'), limit=min(4, args.get('limit', 4)))).model_dump(mode="json")
                else:
                    return '{"status":"unavailable","reason":"Unknown bounded library operation"}'
            ceiling = min(budget.lookup_limit, budget.turn_limit - budget.used)
            items_key = 'documents' if operation=='list' else 'results'
            encoded = json.dumps(result, ensure_ascii=False)
            if len(encoded.encode()) > ceiling and result.get(items_key):
                result.setdefault("warnings", []).append("Additional passages omitted by the shared turn budget")
            while len(encoded.encode()) > ceiling and result.get(items_key):
                result[items_key].pop()
                if operation=='list': result['has_more']=True
                if operation=='read': result['next_offset']=args.get('offset',0)+len(result[items_key])
                encoded = json.dumps(result, ensure_ascii=False)
            if operation != 'list' and result.get('status') == 'success' and not result[items_key]:
                return '{"status":"budget_exhausted"}'
            if len(encoded.encode()) > ceiling:
                return '{"status":"budget_exhausted"}'
            budget.used += len(encoded.encode())
            return encoded
        except Exception:
            return '{"status":"unavailable","reason":"Hall of Records unavailable within retrieval deadline"}'
        finally:
            budget.elapsed_seconds += monotonic() - started
