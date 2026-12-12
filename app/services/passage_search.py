"""Find the passages of a document that answer a query, by meaning.

Documents are split into overlapping windows, embedded with the shared
multilingual embedder and ranked by similarity to the query, so "when is the
final?" finds "Final sınavı 14 Ocak'ta yapılacak" without sharing a word with
it. An exact occurrence of the query text is a fact, not an interpretation, and
lifts its passage to the top. Vectors are cached by content so a second query
over the same document embeds only the query.
"""
import hashlib
from collections import OrderedDict

WINDOW = 700
OVERLAP = 150
_CACHE_LIMIT = 20000
_vectors: "OrderedDict[str, object]" = OrderedDict()


def windows(text: str, base: int = 0):
    """(offset, passage) pairs covering `text` in overlapping windows."""
    text = text or ""
    if not text.strip():
        return []
    out, start = [], 0
    while start < len(text):
        out.append((base + start, text[start:start + WINDOW]))
        if start + WINDOW >= len(text):
            break
        start += WINDOW - OVERLAP
    return out


async def rank(query: str, passages: list[tuple[object, str]], limit: int = 6):
    """The `limit` passages closest to the query: [(key, passage, score)], best first."""
    import numpy as np
    from app.services.semantic_index import NeuralEmbedder

    query = (query or "").strip()
    passages = [(key, text) for key, text in passages if (text or "").strip()]
    if not query or not passages:
        return []
    embedder = NeuralEmbedder.shared()
    digests = [hashlib.sha256(text.encode("utf-8")).hexdigest() for _, text in passages]
    missing = list(dict.fromkeys(d for d in digests if d not in _vectors))
    if missing:
        by_digest = {d: text for d, (_, text) in zip(digests, passages)}
        for digest, vector in zip(missing, await embedder.embed_passages([by_digest[d] for d in missing])):
            _vectors[digest] = vector
    for digest in digests:
        _vectors.move_to_end(digest)
    while len(_vectors) > _CACHE_LIMIT:
        _vectors.popitem(last=False)
    matrix = np.vstack([_vectors[d] for d in digests])
    scores = matrix @ await embedder.embed_query(query)
    needle = query.casefold()
    scored = [(float(score) + (1.0 if needle in text.casefold() else 0.0), key, text)
              for score, (key, text) in zip(scores, passages)]
    scored.sort(key=lambda item: -item[0])
    best, seen = [], set()
    for score, key, text in scored:
        if key in seen:
            continue
        seen.add(key)
        best.append((key, text, score))
        if len(best) == limit:
            break
    return best
