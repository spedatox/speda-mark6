# IACON memory consolidation, continuity and recall

Proposed architecture for CITADEL Mark VI. Source baseline is local main at `e171c68`. The December 2026 research report supplies behavioral goals. Its observations leave ChatGPT's implementation and latency unknown. This design makes no production performance assumptions.

## Decision

Extend the existing IACON worker, serving store and runtime. Give durable knowledge and ongoing work different publication lifecycles over the same source evidence. Give automatic recall and agent-directed research different budgets over the same evidence reader. These are four behaviors within the existing application. They can be introduced independently.

The first new capability should be continuity across chats. If an owner postpones a decision, changes subject for several sessions, then returns to the project, IACON should recover what is still open, what changed, and which messages establish that. Improving nearest-neighbor ranking alone cannot tell the answering agent whether the decision was subsequently closed.

## Starting point

| Behavior | Existing code | Design change |
|---|---|---|
| Durable knowledge | `app/services/memory_prepare.py` selects exact source spans. `app/models/iacon.py` has versioned records, links, retirements and narratives. | Add claim-level support and explicit relationships between corrections, scoped exceptions and unresolved alternatives. |
| Continuity | `MemoryRuntime.prepare` already reads recent conversation alongside memory. It also serves current states and autobiographical context. | Publish a compact, revisable view of active work across sessions. Recent messages can cover the interval since publication. |
| Automatic recall | `MemoryRuntime._recent` uses archive anchors. `memory_query.py` also interprets referents, dates and relationship language through handwritten heuristics. | Resolve references from the conversation, source-linked entities and typed time constraints. Keep broad retrieval available when interpretation is uncertain. |
| Explicit research | `app/skills/memory_lookup.py` accepts natural language, dates, source IDs and corpus selections. Peers share one fresh lookup per round. | Let the agent express the missing fact, distinguish tentative clues from constraints and receive an execution receipt with its evidence. |

## Write path

1. **Capture a change.** Use the existing owner-scoped source identity, role, content hash and original span. Assign a monotonically ordered change position per owner in the same transaction as each insertion, correction, retirement or visibility change. An insertion ID alone misses edits to older rows. Reuse existing revision events wherever they provide this ordering and coverage.
2. **Propose an interpretation.** An Orion maintenance job reads the changed sources and relevant prior claims. A schema-constrained extractor proposes subject, relationship, value, qualifiers, evidence spans and an optional reference to an earlier claim. Names, projects, relationship labels and languages come from the evidence. Uncertain identity yields competing candidates. All dates retain precision, timezone when known, and the source phrase. Missing event dates stay unknown.
3. **Validate support.** Check owner, visibility, role, source revision, exact span and eligibility in code. Verify each proposed proposition against the cited passage, including negation, speaker and qualifiers. An exact quote establishes text integrity only. On uncertain interpretation, retain the attributed passage and withhold the asserted claim. Assistant proposals can support “the assistant suggested X.” Owner adoption requires separate evidence. Summaries carry references through to original sources, and repeated summaries of the same span count as one origin.
4. **Publish two views.** Durable claims use existing catalogue revision and acceptance policies. Continuity items use stable owner-scoped IDs and link the topic, latest supported change, open question or next action, lifecycle state, and evidence. A temporary plan can appear in continuity after one statement. Promotion to a standing preference needs evidence that the preference generalizes. Closure, cancellation, reopening and supersession each require supporting evidence. Silence can lower display priority while leaving the last known state intact.
5. **Commit atomically.** Extend serving units with versioned, typed payloads and dependency references. Publish the affected revisions, advance the contiguous processed position and bump the serving epoch in one transaction. Identify work by owner, change position, projection and compiler version. Use expiring leases and compare-and-swap publication against the expected revision. On conflict reload newer evidence and recompute. Persist failed work for retry and expose lag. A failed item cannot silently advance the completeness watermark.

Each claim records when the statement was made, when the described event occurred if known, when the claim applied, and when IACON learned or revised it. Keep retrieval time on the request receipt. A later correction can revise what IACON now believes about an earlier date. Preserve the prior revision for questions about what was known at the time, subject to withdrawal and access rules.

## Read path

**Ordinary turns.** Extend `MemoryRuntime.prepare` to select scoped durable claims, continuity items and historical candidates under its existing request budget. Reuse lexical, semantic and graph retrieval as candidate sources. Merge by original evidence identity so that a quote, its summary and a graph hit cannot crowd out independent evidence. Rank by the information requested, temporal fit and support. Pack the evidence needed to understand a correction together. If the budget cannot carry both accounts, mark the conflict unresolved. Keep detailed support behind a handle.

**Freshness.** Read the publication position and current source boundary from a consistent snapshot. Overlay eligible changes after publication. A pending correction touching a dependency suppresses its old current-state claim until reconciliation. If a new change cannot yet be associated safely and the relevant interval exceeds the overlay budget, mark the affected view stale and omit unverified current assertions. Revocation and visibility restrictions apply on every resolution, including cached packets, retained tool output, graph neighbors and narrative handles. Recheck before handing retained evidence to a resumed turn.

**Indirect references.** Use the current utterance, reply target, conversation turns and candidate entities to form alternative interpretations. The raw query remains an independent retrieval input. Structured interpretation may narrow by verified entity or an explicit date. Guessed associations can reorder candidates only. If ambiguity affects the answer, present the supported alternatives or ask a focused question. The normal automatic path can reuse precomputed representations and reply metadata without waiting for a remote interpreter.

**Agent-directed research.** Extend the existing lookup request compatibly with optional fields for the missing fact, evidence handles already seen, tentative clues and temporal intent. Keep the original question available. A request such as “When did we do that?” can identify the referenced activity from an earlier turn and supply a possible venue as a clue. The existing shared lookup can search for the episode and then inspect its neighboring turns within one bounded operation. Return the event date only if a source supports it. A message timestamp alone supports when the activity was discussed. If two episodes fit, return both with the evidence needed to distinguish them.

**Execution receipt.** Extend `MemoryPacket` diagnostics with request ID, authorized corpus, projection position, candidate providers actually run, completion status, elapsed time and selected source revisions. Report an empty completed search, a withheld result, an exhausted budget and an unavailable index distinctly, without revealing inaccessible records. Record counts at execution boundaries. The answering agent can describe a lookup only when a receipt records execution. Operational logs can use opaque references and aggregate counts.

## Removing hard-coded semantics and regex

Replace the language-dependent branches in `memory_query.py` and inspect their downstream callers in `episodic_cortex.py` and `history_lookup.py` before enabling the replacement path. Use structured reply metadata for quoted turns, tokenizer-backed lexical search for words, source-derived aliases for entities and typed calendar operations for resolved dates. Use schema-validated structured output for interpretation and capture. Replace fenced-text regex cleanup in capture with a structured provider adapter or strict JSON decoding. Replace regex date and ID patterns on the lookup interface with typed parsers that preserve the existing wire representations. Invalid model output returns an explicit failure and the original query can still run.

Do not relocate trigger words, relationship dictionaries, language-specific prototypes or project exceptions into prompts or configuration. Put operational limits, model selection, enabled providers and ranking parameters in versioned deployment policy. Select values by replay on held-out data and measured resource use. Enforce ownership, revision integrity, permissions and transaction rules as deterministic contracts. Adding a person, project, language or activity must require no application-code or prompt edit.

## Failure and recovery

| Condition | Observable behavior |
|---|---|
| Extractor unavailable or invalid output | Source stays durable and eligible for direct retrieval. Queue work for retry and expose the last supported projection position. |
| Embedding service unavailable | Search available lexical and structured candidates. Mark semantic coverage unavailable. A search with incomplete coverage cannot establish that an event never happened. |
| Worker crashes before or after commit | Retry by work identity. Transactional publication prevents half-updated continuity and repeated revisions. |
| Two sessions disagree | Keep both sources. A later message supersedes an earlier one only when subject, scope and effective interval support that reading. Otherwise expose disagreement. |
| Source withdrawn during rebuild | Advance the access or retirement fence immediately. Revalidate dependencies before publication and again on read. Replaying an old snapshot cannot restore withdrawn material. |
| Compiler or model changes | Build a separate projection generation from eligible sources, catch it up to the live change position, then switch the active pointer atomically. Rollback selects a compatible generation caught up through current changes and retirements. |

## Delivery and acceptance

1. **Establish a baseline.** Extend the existing IACON evaluation harness with cross-session timelines. Capture existing answer support, open-item recall, stale assertions, latency distributions, context bytes and provider calls. Evaluate on held-out entities, paraphrases and languages. Keep fixtures separate from runtime configuration.
2. **Ship the evidence contract and continuity view in shadow.** Start with existing active states and original messages. Compare projected items with source-labelled timelines. Replay duplicate, reordered and corrected events and kill workers on either side of commit. Require equivalent final state on SQLite and PostgreSQL. Verify historical imports lacking temporal precision remain readable.
3. **Switch automatic reads by policy.** Compare the old and proposed paths on the same turns, including ordinary turns where memory adds no value. Gate on better supported continuity with acceptable measured latency and context cost. Require zero observed cross-owner disclosures, withdrawn evidence or assistant-only assertions presented as owner facts in the release suite. Keep the previous reader available during rollout.
4. **Enable structured research and retire legacy interpretation.** Verify existing callers, peer budget sharing, paraphrased episode recovery, ambiguity and accurate incomplete-search receipts. Remove superseded rules after parity on their covered cases. Record measured quality and resource thresholds in the release policy before promotion.

One end-to-end acceptance case should span all four behaviors. An owner prefers evening sessions, provisionally books a morning climb, then reports from another chat that it moved to Friday. A later unrelated conversation should receive neither scheduling detail unless relevant. Returning to the outing should surface Friday with its source, preserve the standing evening preference, and leave the actual attendance unknown. When asked when the climb happened, explicit research must distinguish the booking from evidence of attendance. Withdrawing the correction must invalidate every derived Friday assertion, including a lookup retained before withdrawal.
