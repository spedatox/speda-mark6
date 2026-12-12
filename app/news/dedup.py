# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Deduplication + Turkish-aware text normalization for the news collector.

Two-stage dedup keeps one row per story even when NTV, Hürriyet and Sabah all
run it at once — which is exactly what protects the Tier-2 API budget:

1. Canonical URL — lowercased host+path with tracking query params stripped.
2. Same story, other wording — headline embeddings compared by meaning
   (app/news/collector.py). The title hash here is only the exact-headline
   fast path: lowercased, Turkish diacritics folded, punctuation dropped.

Everything here is pure and side-effect free so it is trivially unit-testable.
"""

import hashlib
import unicodedata
from urllib.parse import urlsplit, urlunsplit

# Query params that never identify the article — drop them for canonical URLs.
_TRACKING_PREFIXES = ("utm_",)
_TRACKING_NAMES = frozenset({"fbclid", "gclid", "ref", "ref_src", "_ga", "mc_cid", "mc_eid", "spm"})

# Turkish char folding so "Şırnak"/"sirnak" and "OSTİM"/"ostim" match. Applied
# after lowercasing (Turkish 'İ'.lower() → 'i̇' with a combining dot, handled).
_TR_FOLD = str.maketrans({
    "ı": "i", "İ": "i", "ş": "s", "Ş": "s", "ğ": "g", "Ğ": "g",
    "ü": "u", "Ü": "u", "ö": "o", "Ö": "o", "ç": "c", "Ç": "c",
    "â": "a", "î": "i", "û": "u",
})

def normalize_text(s: str) -> str:
    """Lowercase, fold Turkish diacritics, collapse whitespace. Used for both
    title hashing and keyword matching so the two agree on what 'the same' is.

    The fold runs BEFORE casefold (so 'İ'→'i' happens on the composed char), and
    any combining marks that survive — e.g. Turkish 'İ'.casefold() decomposes to
    'i' + U+0307 — are stripped, so "OSTİM" and "ostim" match."""
    s = (s or "").translate(_TR_FOLD).casefold()
    s = "".join(ch for ch in unicodedata.normalize("NFD", s)
                if not unicodedata.combining(ch))
    return " ".join(s.split())


def canonical_url(url: str) -> str:
    """Canonicalize a URL for exact-match dedup: lowercase scheme+host, keep the
    path, drop tracking query params, drop the fragment and any trailing slash."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    host = parts.netloc.lower()
    path = parts.path.rstrip("/") or "/"
    kept = [
        kv for kv in parts.query.split("&")
        if kv and not _is_tracking(kv.split("=", 1)[0])
    ]
    query = "&".join(sorted(kept))
    return urlunsplit((parts.scheme.lower(), host, path, query, ""))


def _is_tracking(name: str) -> bool:
    name = name.lower()
    return name.startswith(_TRACKING_PREFIXES) or name in _TRACKING_NAMES


def title_hash(title: str) -> str:
    """Fingerprint of a headline's exact wording, ignoring case, diacritics and
    punctuation. Reworded copies of the same story are caught by meaning in the
    collector, not here."""
    norm = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in normalize_text(title))
    return hashlib.sha1(" ".join(norm.split()).encode("utf-8")).hexdigest()  # noqa: S324 (not security)
