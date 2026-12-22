"""How a searched name compares with what a bank printed. Pure text, no ledger access."""
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

from app.services.memory_store import fold

EXACT, PARTIAL, WEAK = 3, 2, 1
# "İL*** BA***": banks mask counterparties. A single * is a separator (PAYPAL *STEAM).
_TOKEN = re.compile(r"[^\W_]+\*{2,}|[^\W_]+")
# Turkish case endings that never turn one given name into another. Bare vowels and
# -ye are left out on purpose: Kerim/Kerime and Sami/Samiye are different people.
_ENDING = re.compile(r"(?:l[ae]r[iu]?)?(?:n?[dt][ae]n?|n[iu]n|ya|y?l[ae])?")


@lru_cache(maxsize=50_000)
def _folded(token):
    plain = fold(token)
    return plain.rstrip("*") + "**" if plain.endswith("*") else plain


def printed_tokens(value):
    """[(comparable form, as printed)]; mask length does not matter."""
    return [(_folded(token), token) for token in _TOKEN.findall(unicodedata.normalize("NFC", value or ""))]


def tokens(value):
    return [plain for plain, _ in printed_tokens(value)]


def closeness(word, token, whole_words=True):
    """How well one printed word supports one searched word; 0 when it does not."""
    if word == token:
        return EXACT
    if word.endswith("*"):
        return 0
    if token.endswith("*"):
        return WEAK if word.startswith(token.rstrip("*")) else 0
    short, long = sorted((word, token), key=len)
    if len(short) >= 4 and long.startswith(short) and _ENDING.fullmatch(long[len(short):]):
        return EXACT  # İlayda'dan is split already; this is ilaydadan / marketten
    if token.startswith(word) and (len(word) >= 4 or not whole_words):
        return PARTIAL
    if len(word) >= 5 and word in token:
        return PARTIAL  # glued merchant names: SPOTIFYSTOCKHOLM
    if len(token) >= 4 and word.startswith(token):
        return WEAK  # cut off by the bank's column width
    if len(short) >= 5 and word.isalpha() and token.isalpha():
        ratio = SequenceMatcher(None, word, token)
        if ratio.real_quick_ratio() >= .8 and ratio.quick_ratio() >= .8 and ratio.ratio() >= .8:
            return WEAK
    return 0


class Matcher:
    """Any one of the names may match; every word of that name has to."""
    def __init__(self, names, whole_words=True):
        self.whole_words, self.cache, self.names = whole_words, {}, []
        for name in names:
            words = tokens(name)
            compact = "".join(words)
            number = compact if len(compact) >= 8 and sum(c.isdigit() for c in compact) >= 6 else None
            if words:
                self.names.append((words, number))

    def word(self, word, token):
        if (word, token) not in self.cache:
            self.cache[word, token] = closeness(word, token, self.whole_words)
        return self.cache[word, token]

    def match(self, found):
        """(confident, reason if only possible, the name as printed) for printed tokens."""
        compact = reason = printed = None
        for words, number in self.names:
            if number:  # an IBAN is printed with or without its spaces
                compact = compact if compact is not None else "".join(plain for plain, _ in found)
                if number in compact:
                    return True, None, None
            best = [max(((self.word(word, plain), -index) for index, (plain, _) in enumerate(found)), default=(0, 0))
                    for word in words]
            weakest = min(level for level, _ in best)
            if weakest >= (EXACT if self.whole_words else PARTIAL):
                return True, None, None
            if weakest >= WEAK:
                reason = "similar, masked or shortened name"
                printed = " ".join(found[i][1] for i in sorted({-index for _, index in best}))
            elif not reason and len(words) > 1 and best[0][0] == EXACT:
                reason = "only part of the name matches"
                start = -best[0][1]
                following = found[start + 1][1] if start + 1 < len(found) else ""
                printed = f"{found[start][1]} {following}" if following.rstrip("*").isalpha() else None
        return False, reason, printed


def same_name(left, right):
    return tokens(left) == tokens(right)
