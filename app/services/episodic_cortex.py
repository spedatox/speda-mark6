"""Local multilingual semantic interpretation and evidence-field ranking."""
from __future__ import annotations

import asyncio
from collections import Counter, OrderedDict
import os
import threading
from typing import Iterable

import numpy as np

from app.services.lexical import fold

# Clean, general domain descriptions embedded once by the neural model for
# zero-regex tool preloading & semantic domain routing (no hardcoded personal names/places).
_DOMAIN_PROTOTYPES: dict[str, str] = {
    "travel_mobility": "travel, trip, bus, flight, train, ticket, departure, arrival, commute, route, distance, traffic, destination, heading somewhere",
    "home_family_location": "home, family, city, dorm, address, location, visiting family, staying home, weekend away",
    "academic_exam_grade": "university exam, midterm, final, quiz, grade, score, course, lecture, study, professor, syllabus, class",
    "schedule_time_commitment": "calendar, schedule, plan, appointment, meeting, deadline, reminder, rescheduling, time change, overlap, conflict",
    "personal_emotional_social": "feelings, relationships, friends, family emotions, tired, lonely, personal conversation, venting",
    "health_wellbeing": "health, gym, workout, exercise, sleep, medication, nutrition, steps, wellbeing",
    "system_memory_infra": "software engineering, memory retrieval, database, server, logs, debugging, deployment, container, timeout",
    "security_network": "cybersecurity, firewall, ssh, network attack, intrusion, watchdog, vulnerability, security audit",
}

_VEC_CACHE_LOCK = threading.Lock()
_QUERY_VEC_CACHE: OrderedDict[str, np.ndarray] = OrderedDict()
_PASSAGE_VEC_CACHE: OrderedDict[str, np.ndarray] = OrderedDict()
_PROTOTYPE_MATRIX: tuple[list[str], np.ndarray] | None = None
_INTENT_PROTOTYPES: dict[str, np.ndarray] | None = None

# Calibrated on multilingual (EN/TR/mixed/paraphrase) evaluation pairs against
# intfloat/multilingual-e5-small (see evaluation report):
# - Dated states: max_neg=0.316, min_pos=0.410 -> midpoint 0.36
CALIBRATED_DATED_STATE_THRESHOLD = 0.36
# - Direct owner-relation phrases: max_neg=0.338, min_pos=0.498 (clean phrases) -> floor 0.44, band 0.21
CALIBRATED_RELATION_FLOOR = 0.44
CALIBRATED_RELATION_BAND = 0.21
# - Travel disruption / schedule change (combined with travel_mobility domain)
CALIBRATED_JOURNEY_CHANGE_THRESHOLD = 0.45
# - Contrastive owner enrollment intent: min_pos=0.505, contrastive margin=0.02
CALIBRATED_ENROLLMENT_FLOOR = 0.48
CALIBRATED_CONTRAST_MARGIN = 0.02

_INTENT_TEXTS: dict[str, str] = {
    "enroll_current": "Which university, college, major, or degree program am I currently enrolled in or studying right now?",
    "enroll_past": "Where did I previously study, attend school in the past, or graduate from earlier?",
    "enroll_other": "Which university, college, or school does my sister, brother, friend, or another person attend?",
    "enroll_referent": "You are currently at your university, college, or school.",
    "enroll_referent_past": "That was your old, former, or previous school or college.",
    "enroll_referent_other": "Your sister, brother, or friend attends a university or school.",
    "enroll_institution": "Which university, college, or institution do I attend?",
    "enroll_program": "What is my academic major, degree program, department, or field of study?",
    "journey_change": "My bus, flight, train, or travel itinerary was changed, delayed, moved, rescheduled, booked, or confirmed.",
    "journey_non_travel": "My office meeting, call, or work appointment was rescheduled or moved.",
    "sec_institution": "Current university or college enrollment or academic placement of the owner",
    "sec_program": "Academic major, degree program, or department field of study",
    "sec_past": "Previously completed or former graduated degree or old school",
    "sec_student_id": "Student identification number or registration ID code",
}


def _intent_prototypes(*, cache_only=False) -> dict[str, np.ndarray] | None:
    global _INTENT_PROTOTYPES
    if _INTENT_PROTOTYPES is not None:
        return _INTENT_PROTOTYPES
    if cache_only or not _semantic_enabled():
        return None
    try:
        from app.services.semantic_index import NeuralEmbedder
        keys = list(_INTENT_TEXTS.keys())
        mat = NeuralEmbedder.shared().embed_passages_sync([_INTENT_TEXTS[k] for k in keys])
        _INTENT_PROTOTYPES = {keys[i]: mat[i] for i in range(len(keys))}
        return _INTENT_PROTOTYPES
    except Exception:
        return None


def classify_enrollment_intent(query: str, *, cache_only=False) -> list[str]:
    """Contrastive multilingual neural classification for current owner enrollment queries.

    Returns a non-empty subset of ['institution', 'program'] when the query asks about
    the owner's own current university/program (rejecting past education and other people's
    schools without hardcoded keyword lists).
    """
    if not (query or "").strip():
        return []
    protos = _intent_prototypes(cache_only=cache_only)
    qv = _cached_query_vec(query, cache_only=cache_only)
    if protos is None or qv is None:
        return []
    s_cur = float(np.dot(qv, protos["enroll_current"]))
    s_past = float(np.dot(qv, protos["enroll_past"]))
    s_other = float(np.dot(qv, protos["enroll_other"]))
    matched = (
        s_cur >= CALIBRATED_ENROLLMENT_FLOOR
        and s_cur > s_past + CALIBRATED_CONTRAST_MARGIN
        and s_cur > s_other + CALIBRATED_CONTRAST_MARGIN
    )
    if not matched and "\n" in query:
        # Check borrowed referent line from a referential follow-up (e.g. 'What would the name be?').
        borrowed = query.partition("\n")[2].partition("\n")[0].strip()
        if borrowed:
            bv = _cached_query_vec(borrowed, cache_only=cache_only)
            if bv is not None:
                r_cur = float(np.dot(bv, protos["enroll_referent"]))
                r_past = float(np.dot(bv, protos["enroll_referent_past"]))
                r_other = float(np.dot(bv, protos["enroll_referent_other"]))
                if r_cur >= 0.44 and r_cur > r_past + 0.04 and r_cur > r_other + 0.04:
                    return ["institution"]
    if not matched:
        return []
    s_inst = float(np.dot(qv, protos["enroll_institution"]))
    s_prog = float(np.dot(qv, protos["enroll_program"]))
    # If both institution and program are strongly signaled, require both; otherwise pick the dominant one.
    fields: list[str] = []
    if s_inst >= s_prog - 0.08:
        fields.append("institution")
    if s_prog >= s_inst - 0.17 and s_prog >= 0.48:
        fields.append("program")
    return fields or ["institution"]


def is_changed_journey(query: str) -> bool:
    """Contrastive multilingual neural detection for travel itinerary changes/delays (zero regex verbs)."""
    if not (query or "").strip():
        return False
    protos = _intent_prototypes()
    qv = _cached_query_vec(query)
    if protos is None or qv is None:
        return False
    s_jc = float(np.dot(qv, protos["journey_change"]))
    s_non_travel = float(np.dot(qv, protos["journey_non_travel"]))
    return s_jc >= CALIBRATED_JOURNEY_CHANGE_THRESHOLD and s_jc > s_non_travel


def match_owner_relations(
    query: str,
    catalog: list[tuple[int, str, list[str], list[str]]],
    *,
    floor: float = CALIBRATED_RELATION_FLOOR,
    band: float = CALIBRATED_RELATION_BAND,
    cache_only: bool = False,
) -> set[int]:
    """Match a multilingual query against structurally extracted direct owner-relation phrases.

    Replaces hardcoded _RELATIONS dictionaries with general-purpose neural similarity so any
    relationship (family, advisor, roommate, dentist, colleague, etc.) works across languages.
    """
    if not (query or "").strip() or not catalog:
        return set()
    qv = _cached_query_vec(query, cache_only=cache_only)
    if qv is None:
        return set()
    scored: list[tuple[int, float]] = []
    for person_id, _title, _aliases, rel_phrases in catalog:
        if not rel_phrases:
            continue
        best = 0.0
        for phrase in rel_phrases:
            pv = _cached_passage_vec(phrase, cache_only=cache_only)
            if pv is not None:
                sim = float(np.dot(qv, pv))
                if sim > best:
                    best = sim
        if best >= floor:
            scored.append((person_id, best))
    if not scored:
        return set()
    top_sim = max(s for _, s in scored)
    cutoff = max(floor, top_sim - band)
    return {pid for pid, sim in scored if sim >= cutoff}


def section_sentences(text):
    lines = text.replace(". ", ".\n").replace("! ", "!\n").replace("? ", "?\n").splitlines()
    return [line.strip() for line in lines if len(line.strip()) >= 8]


def markdown_field_spans(text):
    offset = 0
    for line in text.splitlines(keepends=True):
        value = line.strip()
        key, separator, payload = value.partition(":")
        if separator and 2 <= len(key.strip("* ")) <= 40 and payload.strip("* "):
            start = offset + len(line) - len(line.lstrip())
            yield start, start + len(value), value
        offset += len(line)


def score_canonical_field_support(
    unit_kind: str,
    text: str,
    requested_fields: list[str],
    *, cache_only=False,
) -> tuple[str, float, tuple[int, int, str] | None] | None:
    """Semantically match a canonical section to requested enrollment fields without domain regexes.

    For structured markdown key-value records (e.g., transcripts), isolates the single best
    matching `**Key:** Value` line so unrelated sensitive fields (e.g. Student No) are not leaked.
    """
    if not requested_fields or not (text or "").strip():
        return None
    protos = _intent_prototypes(cache_only=cache_only)
    if protos is None:
        return None
    if unit_kind == "core" and "institution" in requested_fields:
        # Evaluate sentences to separate current enrollment/placement from former/graduated lines.
        sentences = section_sentences(text)
        best_inst = 0.0
        for sent in sentences:
            sv = _cached_passage_vec(sent, cache_only=cache_only)
            if sv is None:
                continue
            s_inst = float(np.dot(sv, protos["sec_institution"]))
            s_past = float(np.dot(sv, protos["sec_past"]))
            if s_inst >= 0.42 and s_inst > s_past + 0.04:
                # Prefer sentences that name a concrete multi-word proper-noun entity over generic statements.
                words = sent.split()
                entity_bonus = 0.20 if any(left.istitle() and right.istitle() for left, right in zip(words, words[1:])) else 0.0
                best_inst = max(best_inst, s_inst - 0.25 * s_past + entity_bonus)
        if best_inst > 0.0:
            return ("institution", best_inst, None)
    if unit_kind != "person" and "program" in requested_fields:
        best_line: tuple[float, int, int, str] | None = None
        for start, end, val in markdown_field_spans(text):
            lv = _cached_passage_vec(val, cache_only=cache_only)
            if lv is None:
                continue
            s_prog = float(np.dot(lv, protos["sec_program"]))
            s_id = float(np.dot(lv, protos["sec_student_id"]))
            if s_prog >= 0.24 and s_prog > s_id + 0.05:
                if best_line is None or s_prog > best_line[0]:
                    best_line = (s_prog, start, end, val)
        if best_line is not None:
            return ("program", best_line[0], (best_line[1], best_line[2], best_line[3]))
    return None


def _semantic_enabled() -> bool:
    return os.getenv("SPEDA_SEMANTIC_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}


def _cached_query_vec(text: str, *, cache_only=False) -> np.ndarray | None:
    if not _semantic_enabled() or not (text or "").strip():
        return None
    key = text[:1500]
    with _VEC_CACHE_LOCK:
        cached = _QUERY_VEC_CACHE.get(key)
        if cached is not None:
            _QUERY_VEC_CACHE.move_to_end(key)
            return cached
    if cache_only:
        return None
    try:
        from app.services.semantic_index import NeuralEmbedder
        vec = NeuralEmbedder.shared().embed_query_sync(key)
    except Exception:
        return None
    with _VEC_CACHE_LOCK:
        _QUERY_VEC_CACHE[key] = vec
        while len(_QUERY_VEC_CACHE) > 512:
            _QUERY_VEC_CACHE.popitem(last=False)
    return vec


def _cached_passage_vec(text: str, *, cache_only=False) -> np.ndarray | None:
    if not _semantic_enabled() or not (text or "").strip():
        return None
    key = text[:1500]
    with _VEC_CACHE_LOCK:
        cached = _PASSAGE_VEC_CACHE.get(key)
        if cached is not None:
            _PASSAGE_VEC_CACHE.move_to_end(key)
            return cached
    if cache_only:
        return None
    try:
        from app.services.semantic_index import NeuralEmbedder
        vec = NeuralEmbedder.shared().embed_passages_sync([key])[0]
    except Exception:
        return None
    with _VEC_CACHE_LOCK:
        _PASSAGE_VEC_CACHE[key] = vec
        while len(_PASSAGE_VEC_CACHE) > 4096:
            _PASSAGE_VEC_CACHE.popitem(last=False)
    return vec


def warm_episodic_cortex_sync() -> None:
    """Pre-compute prototype and intent matrices on a worker thread (zero foreground stall)."""
    if not _semantic_enabled():
        return
    _prototype_matrix()
    _intent_prototypes()


def _prewarm_batch_sync(missing_queries: list[str], missing_passages: list[str]) -> None:
    if not _semantic_enabled():
        return
    warm_episodic_cortex_sync()
    combined: list[str] = []
    seen: set[str] = set()
    for item in (*missing_queries, *missing_passages):
        if item not in seen:
            seen.add(item)
            combined.append(item)
    if not combined:
        return
    try:
        from app.services.semantic_index import NeuralEmbedder
        mat = NeuralEmbedder.shared().embed_passages_sync(combined)
    except Exception:
        return
    vec_map = {text: mat[idx] for idx, text in enumerate(combined)}
    with _VEC_CACHE_LOCK:
        for q in missing_queries:
            if q in vec_map:
                _QUERY_VEC_CACHE[q] = vec_map[q]
                _QUERY_VEC_CACHE.move_to_end(q)
        while len(_QUERY_VEC_CACHE) > 512:
            _QUERY_VEC_CACHE.popitem(last=False)
        for p in missing_passages:
            if p in vec_map:
                _PASSAGE_VEC_CACHE[p] = vec_map[p]
                _PASSAGE_VEC_CACHE.move_to_end(p)
        while len(_PASSAGE_VEC_CACHE) > 4096:
            _PASSAGE_VEC_CACHE.popitem(last=False)


async def prewarm_vectors(*, queries: Iterable[str] = (), passages: Iterable[str] = (), timeout=None) -> None:
    """Batch-embed any cache-miss queries/passages off the asyncio event loop."""
    if not _semantic_enabled():
        return
    q_keys = [q[:1500] for q in queries if isinstance(q, str) and q.strip()]
    p_keys = [p[:1500] for p in passages if isinstance(p, str) and p.strip()]
    need_protos = _PROTOTYPE_MATRIX is None or _INTENT_PROTOTYPES is None
    with _VEC_CACHE_LOCK:
        missing_q = list(dict.fromkeys(k for k in q_keys if k not in _QUERY_VEC_CACHE))
        missing_p = list(dict.fromkeys(k for k in p_keys if k not in _PASSAGE_VEC_CACHE))
    if not missing_q and not missing_p and not need_protos:
        return
    try:
        async with asyncio.timeout(timeout):
            await asyncio.to_thread(_prewarm_batch_sync, missing_q, missing_p)
    except TimeoutError:
        return


def _prototype_matrix() -> tuple[list[str], np.ndarray] | None:
    global _PROTOTYPE_MATRIX
    if _PROTOTYPE_MATRIX is not None:
        return _PROTOTYPE_MATRIX
    if not _semantic_enabled():
        return None
    try:
        from app.services.semantic_index import NeuralEmbedder
        names = list(_DOMAIN_PROTOTYPES.keys())
        mat = NeuralEmbedder.shared().embed_passages_sync([_DOMAIN_PROTOTYPES[n] for n in names])
        _PROTOTYPE_MATRIX = (names, mat)
        return _PROTOTYPE_MATRIX
    except Exception:
        return None


def concept_vector(text: str) -> Counter[str]:
    """Project text onto general domain prototypes using neural multilingual cosine similarity."""
    vec: Counter[str] = Counter()
    if not (text or "").strip():
        return vec
    q_vec = _cached_query_vec(text)
    proto = _prototype_matrix()
    if q_vec is None or proto is None:
        return vec
    names, mat = proto
    sims = mat @ q_vec
    top_sim = float(np.max(sims)) if sims.size else 0.0
    threshold = max(0.22, top_sim - 0.24)
    for name, sim in zip(names, sims):
        sc = float(sim)
        if sc >= threshold:
            vec[name] = max(1, int(round(sc * 100)))
    return vec


# Meaning anchors, not keyword lists: a message is judged by which of these it sits closest to
# in multilingual embedding space, so paraphrases, typos and other languages land correctly.
_EXEMPLARS: dict[str, tuple[str, ...]] = {
    "withdraw": ("Forget I asked.", "Never mind.", "Drop it.", "Forget it, it doesn't matter anymore.",
                 "Cancel that, I don't need it.", "Boş ver.", "Vazgeçtim.", "Unut gitsin, önemli değil.",
                 "Sorduğumu unut.", "Gerek kalmadı, iptal."),
    "redirect": ("Never mind that, please check the schedule instead.", "Forget the agenda, look at my email.",
                 "Boş ver onu, şunu yap.", "Instead of that, do this other task."),
    "reported": ("My friend wrote 'forget I asked'.", "He said never mind.", "Annem boş ver dedi.",
                 "She told me to drop it."),
    "reaction": ("Phew.", "Finally!", "Oh man.", "Done.", "Ugh...", "Thank god.", "Survived.", "Of ya.",
                 "Offf.", "Oh boy.", "Hele şükür.", "Bitti sonunda.", "Off be..."),
    "referential": ("What was it?", "Ne demek istedin?", "When?", "Names?", "Adları?", "What about that one?",
                    "Onu da ekle", "And the second one?", "What would the name be?", "orada ne oldu?",
                    "the one we talked about"),
    "continuation": ("So about what we discussed yesterday regarding the trip", "Peki dün konuştuğumuz konu",
                     "Going back to that", "Bir de şu mesele vardı ya", "Remember what I told you?"),
    "planning": ("What do I have tomorrow?", "Yarın ne var?", "What's on this week?", "Bu hafta neler var?",
                 "What am I doing this weekend?", "Cumartesi ne yapıyorum?", "What's on next week?",
                 "Önümüzdeki hafta programım", "Plans for next weekend", "rest of the week",
                 "Am I free on Friday?", "Haftaya sınav var mı?"),
    "unplanned": ("How are you?", "Uyku düzenim bozuldu", "Send this to Friday",
                  "What did we talk about yesterday?", "dün ne konuştuk", "Who is my advisor?"),
    "selfcontained": ("What's the weather tomorrow?", "Hey, how are you?", "Send the report to Friday.",
                      "Yarın ilk dersim kaçta?", "Selam nasılsın", "Remind me to call mom at 6.",
                      "I talked about it with Friday."),
}
# Calibrated on the production multilingual-e5-small embedder (2026-12-10).
CALIBRATED_WITHDRAW_FLOOR = 0.70
CALIBRATED_REACTION_FLOOR = 0.65
CALIBRATED_REFERENCE_FLOOR = 0.70
CALIBRATED_PLANNING_FLOOR = 0.75
_TURN_SHAPES = ("withdraw", "redirect", "reported", "reaction", "referential", "continuation", "selfcontained")
_EXEMPLAR_MATRIX: tuple[list[str], np.ndarray] | None = None


def exemplar_scores(text: str) -> dict[str, float]:
    """Highest similarity of the text to each meaning class; empty without an embedder."""
    global _EXEMPLAR_MATRIX
    if not (text or "").strip():
        return {}
    if _EXEMPLAR_MATRIX is None:
        if not _semantic_enabled():
            return {}
        try:
            from app.services.semantic_index import NeuralEmbedder
            labels = [label for label, texts in _EXEMPLARS.items() for _ in texts]
            matrix = NeuralEmbedder.shared().embed_passages_sync(
                [text for texts in _EXEMPLARS.values() for text in texts])
            _EXEMPLAR_MATRIX = (labels, matrix)
        except Exception:
            return {}
    qv = _cached_query_vec(text)
    if qv is None:
        return {}
    labels, matrix = _EXEMPLAR_MATRIX
    scores: dict[str, float] = {}
    for label, sim in zip(labels, matrix @ qv):
        scores[label] = max(scores.get(label, -1.0), float(sim))
    return scores


def _wins(scores: dict[str, float], label: str, floor: float, rivals, margin: float = 0.03) -> bool:
    best = scores.get(label, -1.0)
    return best >= floor and all(best > scores.get(name, -1.0) + margin for name in rivals if name != label)


def is_withdrawal(text: str) -> bool:
    """The owner is calling off what they asked, judged by meaning (not a redirect, not quoting someone)."""
    return _wins(exemplar_scores(text), "withdraw", CALIBRATED_WITHDRAW_FLOOR, _TURN_SHAPES)


def is_referential(text: str) -> bool:
    """The turn only makes sense with what came before ('adları?', 'onu da ekle', 'and the second one?')."""
    scores = exemplar_scores(text)
    return any(_wins(scores, label, CALIBRATED_REFERENCE_FLOOR, ("selfcontained",))
               for label in ("referential", "continuation"))


def is_planning(text: str) -> bool:
    """The turn is about upcoming plans or schedule, in any wording or language."""
    return _wins(exemplar_scores(text), "planning", CALIBRATED_PLANNING_FLOOR, ("unplanned",))


def is_unanchored_or_implicit_opening(query: str, user_turn_count: int) -> bool:
    """True when the turn is an opening or early follow-up that relies on prior session continuity."""
    folded = fold(query.strip())
    if not folded:
        return True
    scores = exemplar_scores(query.strip())
    if scores.get("reaction", -1.0) >= CALIBRATED_REACTION_FLOOR and \
            scores["reaction"] > scores.get("selfcontained", -1.0) + 0.05:
        return True
    return is_referential(query.strip())
