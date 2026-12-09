"""Tokenizer for BM25. Preserves banking identifiers as single tokens:
policy IDs (pol-crd-001), reason codes (aa04), queue names (cards_urgent), customer IDs, percentages
(3.5%), multiples (1.25x) and Indian-grouped numbers (1,50,000 -> 150000). Ordinary words are
lower-cased, stop-words removed and lightly stemmed (plural / -ing / -ed) so 'charged' ~ 'charge'."""

from __future__ import annotations

import re

_TOKEN_RE = re.compile(
    r"pol-[a-z]{3}-\d{3}"          # policy ids
    r"|cust-\d{4}"                 # customer ids
    r"|sr-[a-z0-9]+"               # service request ids
    r"|aa\d{2}"                    # reason codes
    r"|[a-z]+(?:_[a-z]+)+"         # queue names
    r"|\d+(?:,\d+)*(?:\.\d+)?(?:%|x\b)?"  # numbers / percentages / multiples
    r"|[a-z]+(?:-[a-z]+)*",        # words incl. hyphenated (interest-free, re-kyc)
)

STOPWORDS = frozenset(
    "a an the and or of to in on for at by with from is are was were be been being it its this that these "
    "those i me my we our you your he she they them their what which who whom how when where why can could "
    "would should will shall do does did not no yes if then than so as but about into over under any all "
    "per please up there here have has had am also just".split()
)

_PROTECTED = re.compile(r"^(pol-|cust-|sr-|aa\d{2}$|\d)|_|-")  # ids, numbers, compounds: never stemmed


def _stem(word: str) -> str:
    if _PROTECTED.search(word) or len(word) <= 3:
        return word
    for suffix, repl in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            stem = word[: -len(suffix)] + repl
            # 'charges'->'charg'... normalise trailing 'e' so 'charge'/'charged'/'charges' agree
            return stem.rstrip("e") if len(stem) > 4 else stem
    return word.rstrip("e") if len(word) > 4 else word


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if raw[0].isdigit():
            tokens.append(raw.replace(",", ""))
            continue
        if raw in STOPWORDS:
            continue
        tokens.append(_stem(raw))
        if "-" in raw and not raw.startswith(("pol-", "cust-", "sr-")):
            # 'interest-free' also indexes 'interest' and 'free' so either form matches.
            tokens.extend(_stem(p) for p in raw.split("-") if len(p) > 2 and p not in STOPWORDS)
    return tokens


def normalize_query(text: str) -> str:
    """Canonical form used in cache keys."""
    return " ".join(text.lower().split())
