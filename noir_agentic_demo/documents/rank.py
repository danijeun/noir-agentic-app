"""Host-local BM25 ranking with light pseudo-relevance query expansion.

Replaces the old Jaccard set-overlap retrieval, which scored dense passages
WORST (a long chunk has a big token set, so the Jaccard union explodes and the
score collapses) and weighted stopwords the same as rare, load-bearing terms
("the" counted like "INDVOCAB"). For a dense technical paper that meant the
chunks holding the actual numbers were the ones least likely to be retrieved.

BM25 fixes both: term-frequency saturation + length normalization + IDF so rare
terms dominate. A one-round RM3-style expansion then pulls a few high-IDF terms
from the top hits back into the query, which bridges vocabulary mismatch (a
query about a "trade-off" surfacing a chunk that says "paradox" / "ε-IND").

Everything is pure-Python and host-local — no new deps, no new egress. Selected
chunks reach the core only as IND-protected embeddings through the router, the
same as before (CLAUDE.md §2)."""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable, Protocol, TypeVar

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# BM25 free parameters — the standard defaults (Robertson/Sparck-Jones).
K1 = 1.5  # term-frequency saturation
B = 0.75  # length normalization strength

# Pseudo-relevance feedback (query expansion).
PRF_DOCS = 3  # top chunks mined for expansion terms
PRF_TERMS = 8  # expansion terms added to the query
PRF_WEIGHT = 0.4  # downweight of expansion terms vs. the original query

# Auxiliary-context terms (recent conversation turns folded into retrieval so a
# follow-up like "and the exact number?" still finds the chunks its antecedent
# turn was about). Downweighted below PRF so the CURRENT question dominates.
AUX_WEIGHT = 0.35

# Very small stopword set: terms this common carry ~no retrieval signal and only
# pollute pseudo-relevance expansion. IDF already neutralizes them for scoring;
# this mainly keeps the expanded query clean.
_STOPWORDS = frozenset(
    """a an the of to in on for and or but is are was were be been being this that
    these those it its as at by with from into about than then so such we our you
    your they their he she his her them can will would could should may might must
    not no do does did has have had which who whom whose what when where why how
    each any all some more most other only own same here there""".split()
)


def _terms(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


class _HasText(Protocol):
    text: str


C = TypeVar("C", bound=_HasText)


class BM25Index:
    """One-shot BM25 index over a chunk corpus. Built per retrieval call — the
    per-session corpus is small (tens of chunks), so the build cost is trivial
    and there is no stale-index bookkeeping."""

    def __init__(self, chunks: list[C]) -> None:
        self._chunks = chunks
        self._tf: list[Counter[str]] = [Counter(_terms(c.text)) for c in chunks]
        self._len: list[int] = [sum(tf.values()) for tf in self._tf]
        self._avgdl = (sum(self._len) / len(self._len)) if self._len else 0.0
        df: Counter[str] = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        n = max(len(chunks), 1)
        # BM25 "plus 1" idf — always positive, so a term appearing in every
        # chunk still contributes a little rather than going negative.
        self._idf: dict[str, float] = {
            t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()
        }

    def _score(self, doc_i: int, query_weights: dict[str, float]) -> float:
        tf = self._tf[doc_i]
        if not tf:
            return 0.0
        dl = self._len[doc_i]
        denom_norm = K1 * (1 - B + B * (dl / self._avgdl if self._avgdl else 1.0))
        total = 0.0
        for term, qw in query_weights.items():
            f = tf.get(term)
            if not f:
                continue
            idf = self._idf.get(term, 0.0)
            total += qw * idf * (f * (K1 + 1)) / (f + denom_norm)
        return total

    def _expand(self, query_weights: dict[str, float]) -> dict[str, float]:
        """RM3-lite: score once with the raw query, take the top PRF_DOCS chunks,
        and fold their highest-IDF content terms into the query at PRF_WEIGHT.
        Bridges the query/paper vocabulary gap without any external resource."""
        scored = sorted(
            range(len(self._chunks)),
            key=lambda i: self._score(i, query_weights),
            reverse=True,
        )
        top = [i for i in scored[:PRF_DOCS] if self._score(i, query_weights) > 0.0]
        if not top:
            return query_weights
        cand: Counter[str] = Counter()
        for i in top:
            for term, f in self._tf[i].items():
                if term in _STOPWORDS or len(term) < 3 or term in query_weights:
                    continue
                cand[term] += f
        # Rank expansion candidates by tf-in-top * idf, keep the strongest few.
        ranked = sorted(
            cand.items(),
            key=lambda kv: kv[1] * self._idf.get(kv[0], 0.0),
            reverse=True,
        )
        expanded = dict(query_weights)
        for term, _ in ranked[:PRF_TERMS]:
            expanded[term] = PRF_WEIGHT
        return expanded

    def rank(
        self,
        query: str,
        k: int,
        *,
        boost: float = 1.0,
        expand: bool = True,
        aux_query: str = "",
    ) -> list[tuple[float, C]]:
        """Top-k (score, chunk), highest first. Zero-score chunks are dropped so
        an unrelated upload contributes nothing. `boost` scales every score
        (used to weight conversation files over project files). `aux_query`
        carries recent-conversation text whose terms join at AUX_WEIGHT — an
        anaphoric follow-up shares no terms with the document, so without the
        prior turn's vocabulary it would rank everything zero."""
        q_terms = [t for t in _terms(query) if t not in _STOPWORDS] or _terms(query)
        if not q_terms or not self._chunks:
            return []
        query_weights: dict[str, float] = {t: 1.0 for t in q_terms}
        for t in _terms(aux_query):
            if t not in query_weights and t not in _STOPWORDS:
                query_weights[t] = AUX_WEIGHT
        if expand:
            query_weights = self._expand(query_weights)
        scored = (
            (self._score(i, query_weights) * boost, c)
            for i, c in enumerate(self._chunks)
        )
        ranked = sorted(
            (s for s in scored if s[0] > 0.0), key=lambda s: s[0], reverse=True
        )
        return ranked[:k]


def bm25_rank(
    chunks: Iterable[C], query: str, k: int, *, boost: float = 1.0, aux_query: str = ""
) -> list[tuple[float, C]]:
    """Convenience one-call BM25 (+ expansion) over a chunk iterable."""
    return BM25Index(list(chunks)).rank(query, k, boost=boost, aux_query=aux_query)
