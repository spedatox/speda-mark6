"""Local query routing over attributed conversation content, never prompt authority."""
from datetime import date, timedelta
import json

from app.services.memory_store import fold, source_text


def query_terms(value: str) -> list[str]:
    """Preserve the legacy identity filter while tokenizing Unicode source text."""
    stop = set("the a an and or to of in on is it its this that my me we our you your her him "
               "they them their theri he she what who how about just know meant right current relationship "
               "perfect almighty all mighty great sir please remember recall context hey hello hi selam merhaba "
               "owner owners personal specific fact facts tell names name not merely from find grounded "
               "remembered conversations transient timezone said have has are was were for "
               "bir bu su ve ile ben benim sen onun o ne nasil mi mu icin adi adlari isim isimleri".split())
    return list(dict.fromkeys(word for word in _words(value) if len(word) >= 2 and word not in stop))[:20]


def _words(text):
    return "".join(ch if ch.isalnum() or ch == "_" else " " for ch in fold(text)).split()


def _owner_envelope(text):
    header, separator, body = text.partition("\n")
    prefix = "[Owner message, room event "
    if not separator or not header.startswith(prefix) or not header.endswith("]"):
        return None
    event = header[len(prefix):-1]
    return body if event.isdecimal() else None


def conversation_content(context):
    """Unwrap only server-rendered room envelopes; retain speaker attribution."""
    result = []
    for message in context.conversation_history:
        text = source_text(message.get("content", ""))
        role = message.get("role")
        if context.room_id:
            owner = _owner_envelope(text)
            if owner is not None:
                text = owner
                for marker in ('\nQuoted attachment sources (', '\nQuoted Telegram reply (', '\n{"reply_reference":'):
                    text = text.partition(marker)[0]
            else:
                try:
                    envelope = json.loads(text)
                except (ValueError, TypeError):
                    envelope = None
                if isinstance(envelope, dict):
                    if "attributed_contribution" in envelope and isinstance(envelope.get("text"), str):
                        text, role = envelope["text"], "assistant"
                    elif "recorded_room_decisions" in envelope:
                        continue
                    elif "collaboration_request" in envelope or "automation_event" in envelope:
                        text = source_text(envelope.get("collaboration_request", envelope.get("automation_event", "")))
                        role = "query"  # A retrieval cue, never an owner assertion.
        result.append((role, text))
    return result


def withdrawal_reply(context):
    """Recognize a standalone withdrawal on a fresh, direct owner turn."""
    if (context.triggered_by != "user" or context.parent_step_id or context.model_call_index
            or context.system_prompt or context.task_role != "interactive"):
        return None
    for msg in reversed(context.conversation_history):
        raw = source_text(msg.get("content", ""))
        if context.room_id:
            if raw.startswith('{"recorded_room_decisions":'):
                continue
            raw = _owner_envelope(raw)
            if not raw or "\n" in raw:
                return None
        if msg.get("role") != "user":
            return None
        phrase = fold(raw.strip()).replace("’", "'")
        for prefix in ("oh for god's sake", "for god's sake", "oh for gods sake", "for gods sake"):
            if phrase.startswith(prefix) and phrase[len(prefix):len(prefix) + 1] in {".", "!", " ", ","}:
                phrase = phrase[len(prefix):].lstrip(".! ,")
                break
        phrase = phrase.rstrip(".! ")
        if phrase.removeprefix("please ") in {"forget i asked", "never mind", "nevermind", "drop it"}:
            return "Understood."
        if phrase in {"bos ver", "bosver", "vazgectim"}:
            return "Tamam."
        return None


def planning_window(query, today):
    """Inclusive owner-local dates for common personal planning questions."""
    text = fold(query.partition("\n")[0])
    monday = today - timedelta(days=today.weekday())
    dates = []
    for token in "".join(ch if ch.isalnum() or ch == "-" else " " for ch in text).split():
        try:
            day = date.fromisoformat(token)
        except ValueError:
            continue
        if token == day.isoformat():
            dates.append(day)
    if 1 <= len(dates) <= 2 and today <= dates[0] <= dates[-1]:
        return dates[0], dates[-1]
    words = " " + " ".join(_words(text)) + " "
    windows = (
        (("next weekend", "gelecek hafta sonu", "onumuzdeki hafta sonu"), 12, 13),
        (("this weekend", "bu hafta sonu"), 5, 6),
        (("next week", "gelecek hafta", "onumuzdeki hafta"), 7, 13),
        (("this week", "bu hafta"), 0, 6),
    )
    for phrases, first, last in windows:
        if any(f" {phrase} " in words for phrase in phrases):
            return max(today, monday + timedelta(days=first)), monday + timedelta(days=last)
    if " tomorrow " in words or " yarin " in words:
        tomorrow = today + timedelta(days=1)
        return tomorrow, tomorrow
    return today, today


def referential(value):
    """Detect elliptical fragments, grammatical anaphora/deixis, or definite bridging references.

    Linguistic criteria (zero domain vocabulary):
    1. Ultra-short elliptical fragments (<=3 words: 'names?', 'adları?', 'when?').
    2. Explicit anaphoric/deictic pronouns within a short turn (<160 chars).
    3. Short turns (<=6 words) using a definite bridging article ('the ...') without
       a self-contained first-person anchor ('I'/'my'/'me'), e.g. 'What would the name be?'.
    """
    folded = fold(strip_reply_quote_prefix(value))
    words = _words(folded)
    tokens = set(words)
    if len(words) <= 3:
        return True
    if len(folded) < 160 and tokens.intersection(
        "her him their theri they them that this these those there meant she he it its "
        "onun onlarin bunu sunu orasi oraya".split()
    ):
        return True
    return len(words) <= 6 and "the" in tokens and not tokens.intersection({"i", "my", "me", "mine"})


def strip_reply_quote_prefix(text: str) -> str:
    """Strip client-prepended 'Reply context (selected chat excerpts):' quote blocks so line 1 is the owner's actual turn."""
    stripped = (text or "").lstrip()
    if not stripped.lower().startswith("reply context"):
        return text
    lines = stripped.splitlines()
    idx = 1
    while idx < len(lines) and (not lines[idx].strip() or lines[idx].lstrip().startswith(">")):
        idx += 1
    body = "\n".join(lines[idx:]).strip()
    return body or text


def _select_referent_sentence(prior: str, query: str, *, cache_only=False) -> str:
    """Select the most informative referent sentence from a multi-sentence prior turn."""
    sentences = _sentences(prior)
    if len(sentences) <= 1:
        return prior
    # Drop trivial <=3-word discourse fillers (e.g. 'My mistake.', 'Sure.', 'Tamam.')
    substantive = [s for s in sentences if len(_words(s)) > 3]
    if not substantive:
        return sentences[0]
    if len(substantive) == 1:
        return substantive[0]
    # Rank substantive sentences semantically against the current turn (and prefer current-tense statements).
    try:
        import numpy as np
        from app.services.episodic_cortex import _cached_passage_vec, _cached_query_vec, _intent_prototypes
        qv = _cached_query_vec(query, cache_only=cache_only)
        protos = _intent_prototypes(cache_only=cache_only)
        if qv is not None:
            best_sent = substantive[0]
            best_score = -1e9
            for idx, sent in enumerate(substantive):
                sv = _cached_passage_vec(sent, cache_only=cache_only)
                if sv is None:
                    continue
                sim = float(np.dot(qv, sv))
                # Penalize past-tense correction clauses relative to present-tense statements.
                past_pen = float(np.dot(sv, protos["sec_past"])) * 0.35 if protos else 0.0
                # Slight preference for earlier core answer sentences over trailing meta-explanations.
                pos_bonus = 0.03 * max(0, 2 - idx)
                score = sim - past_pen + pos_bonus
                if score > best_score:
                    best_score = score
                    best_sent = sent
            return best_sent
    except Exception:
        pass
    return substantive[0]


async def async_turn_query(context, query=None) -> str:
    """Resolve a conversational reference against prior attributed text with local vectors."""
    direct = turn_query(context, query, expand_referents=False)
    if query is None and context.triggered_by == "n8n":
        return direct
    history = conversation_content(context)
    latest = next((i for i in range(len(history) - 1, -1, -1) if history[i][0] in {"user", "query"}), None)
    if latest is None:
        return direct
    current = query if query is not None else history[latest][1]
    owner_request = history[latest][1].strip()
    if query is not None and owner_request and owner_request != current.strip():
        current = f"{current}\n{owner_request}"
        direct = f"{direct.rstrip()}\n{owner_request}"[:6000]
    if latest == 0:
        return direct
    if not current.strip():
        return direct
    from app.services.episodic_cortex import (_cached_passage_vec, _cached_query_vec, _intent_prototypes,
                                              prewarm_vectors, section_sentences)
    candidates = list(dict.fromkeys(sentence for _, earlier in history[max(0, latest - 6):latest]
                                    for sentence in section_sentences(earlier[:1200])))
    if not candidates:
        return direct
    substantive = [sentence for sentence in candidates if len(sentence.split()) >= 4]
    candidates = substantive or candidates
    await prewarm_vectors(queries=[current], passages=candidates, timeout=0.7)
    query_vector = _cached_query_vec(current, cache_only=True)
    if query_vector is None:
        return direct
    prototypes = _intent_prototypes(cache_only=True)
    past = prototypes["sec_past"] if prototypes else None
    query_past = max(0., float(query_vector @ past)) if past is not None else 0.
    scored = []
    for candidate in candidates:
        vector = _cached_passage_vec(candidate, cache_only=True)
        if vector is not None:
            similarity = float(vector @ query_vector)
            penalty = 0.35 * max(0., float(vector @ past) - query_past) if past is not None else 0.
            scored.append((similarity - penalty, similarity, candidate))
    if not scored:
        return direct
    scored.sort(key=lambda value: value[0], reverse=True)
    related = [sentence for _, similarity, sentence in scored if similarity >= 0.28][:2]
    if not related and referential(current):
        related = [scored[0][2]]
    return (direct.rstrip() + "\n" + "\n".join(related))[:6000] if related else direct


def turn_query(context, query=None, *, cache_only=False, expand_referents=True) -> str:
    if query is None and context.triggered_by == "n8n":
        payload = context.trigger_payload or {}
        data = payload.get("event_data")
        if isinstance(data, dict) and payload.get("type") == "mail_watch":
            messages = data.get("messages", [])
            if messages:
                return "\n".join(
                    str(message.get(field, ""))
                    for field in ("subject", "from", "snippet", "body", "body_excerpt")
                    for message in messages
                )[:6000]
    history = conversation_content(context)
    latest = next((i for i in range(len(history)-1, -1, -1) if history[i][0] in {"user", "query"}), None)
    value = query if query is not None else (history[latest][1] if latest is not None else "")
    if expand_referents and latest is not None and referential(value):
        # Borrow nearby user and assistant context when the turn is an elliptical fragment
        # or contains explicit grammatical anaphora/deixis.
        borrowed = []
        for _, prior in reversed(history[max(0, latest-6):latest]):
            if not query_terms(prior):
                continue
            if referential(prior) and len(_words(prior)) <= 3:
                continue
            referent = _select_referent_sentence(prior[:1200], value, cache_only=cache_only)
            borrowed.append(referent)
            if len(borrowed) >= 2:
                break
        if borrowed:
            value += "\n" + "\n".join(borrowed)
    value += "\n" + str(context.extra.get("attachment_text", ""))[:2000]
    return value[:6000]


def _sentences(text):
    start = 0
    sentences = []
    for index, char in enumerate(text):
        if char == "\n" or (char.isspace() and index and text[index - 1] in ".!?"):
            if sentence := text[start:index].strip():
                sentences.append(sentence)
            start = index + 1
    if sentence := text[start:].strip():
        sentences.append(sentence)
    return sentences


def identity_text(text):
    for line in text.splitlines():
        label, delimiter, body = line.partition(":")
        if delimiter and label.strip(" *").casefold() in {"who", "identity", "kim"}:
            return next(iter(_sentences(body)), "")
    return next(iter(_sentences(text)), "")[:500]


def extract_owner_relation_phrases(sections, owner_name) -> list[str]:
    """Read direct possessives in legacy identity fields, preserving the original spelling."""
    owner = _words(owner_name)
    endings = {"s", "in", "un", "nin", "nun"}
    modifiers = set("younger older elder little big only youngest eldest late half step current former ex kucuk buyuk".split())
    phrases = {}
    for section in sections:
        text = section.get("text", "").lstrip()
        if text.startswith(("- ", "* ")) or (text.startswith("[") and text[1:5].isdecimal() and text[5:6] == "-"):
            continue
        identity = identity_text(text)
        for delimiter in ".;,\n":
            identity = identity.partition(delimiter)[0]
        raw = identity.split()
        words = [fold(word.strip("()")).replace("’", "'") for word in raw]
        for index, word in enumerate(words):
            name, sep, ending = word.rpartition("'")
            beginning = max(0, index + 1 - len(owner))
            anchored_name = (sep and ending in endings and owner and
                             any(words[i:index] + [name] == owner[:index - i + 1]
                                 for i in range(beginning, index + 1)))
            if word not in {"your", "owner's"} and not anchored_name:
                continue
            if any(words[i] == "of" for i in range(max(0, beginning - 2), index)
                   if all(w == "the" or w in owner for w in words[i + 1:index])):
                continue
            start = index + 1
            if words[start:start + 2] in (["en", "kucuk"], ["en", "buyuk"]):
                start += 2
            while start < len(words) and words[start] in modifiers:
                start += 1
            tail = words[start:start + 3]
            if any(w.endswith("'s") for w in tail[:2]) or any(
                w.endswith(("inin", "unun", "sinin", "sunun", "imin", "umun")) for w in tail
            ):
                continue
            clause = " ".join(raw[start:]).strip()
            if len(clause) >= 2:
                phrases.setdefault(fold(clause), clause)
    return list(phrases.values())
