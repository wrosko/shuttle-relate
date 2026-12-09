"""Local shortlist: rank templates against a question by BM25 keyword overlap. Pure Python."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence

from shuttle.text import STOPWORDS, words

K1 = 1.5
B = 0.75


def _terms(text: str) -> list[str]:
    out = []
    for word in words(text):
        if word in STOPWORDS:
            continue
        # a light plural fold so "tickets" meets "ticket"
        out.append(word[:-1] if len(word) > 3 and word.endswith("s") else word)
    return out


def shortlist(question: str, documents: Sequence[str], k: int) -> tuple[int, ...]:
    """Indexes of the `k` best-matching documents, best first.

    Ties keep input order, and documents with no overlap still fill the list in input order,
    so the result is deterministic and always has min(k, len(documents)) entries.
    """
    if k <= 0 or not documents:
        return ()
    tokenised = [_terms(d) for d in documents]
    average = sum(len(t) for t in tokenised) / len(tokenised) or 1.0
    frequency: Counter[str] = Counter()
    for terms in tokenised:
        frequency.update(set(terms))
    n = len(documents)
    query = list(dict.fromkeys(_terms(question)))
    scores = []
    for terms in tokenised:
        counts = Counter(terms)
        score = 0.0
        for term in query:
            if term not in counts:
                continue
            idf = math.log(1 + (n - frequency[term] + 0.5) / (frequency[term] + 0.5))
            tf = counts[term]
            score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * len(terms) / average))
        scores.append(score)
    order = sorted(range(n), key=lambda i: (-scores[i], i))
    return tuple(order[:k])
