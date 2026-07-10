"""BM25 retrieval (+ expansion) regression tests.

These pin the behavior the old Jaccard scorer got wrong: a long, fact-dense
chunk must not be buried under a short generic one just because its token set
is larger, and a query must reach a passage that uses different words for the
same idea."""
from __future__ import annotations

from noir_agentic_demo.documents.store import DocumentStore
from noir_agentic_demo.documents.rank import bm25_rank


class _C:
    def __init__(self, text: str, doc: str = "d", index: int = 0) -> None:
        self.text = text
        self.doc = doc
        self.index = index


def test_dense_relevant_chunk_outranks_generic_long_chunk() -> None:
    rich = _C(
        "NOIR resolves the privacy-utility paradox with INDVOCAB and Adaptive "
        "Randomized Response, reaching Pass@1 of 76.7 to 77.4, only a 1.77 "
        "percent drop from the original LLM while resisting reconstruction.",
        index=0,
    )
    # A longer, generic chunk full of common words — exactly what Jaccard would
    # over-reward (or, by union size, mis-score) relative to the dense one.
    generic = _C(
        "The system has a number of parts and each of them works together with "
        "the others in order to do the work that is needed for the user and the "
        "model as they are used in many of the cases that come up over time." * 2,
        index=1,
    )
    ranked = bm25_rank([rich, generic], "INDVOCAB Pass@1 utility privacy paradox", k=2)
    assert ranked, "expected at least one scored chunk"
    assert ranked[0][1].index == 0  # the fact-dense chunk wins


def test_query_expansion_bridges_vocabulary_gap() -> None:
    # Query says "trade-off"; the chunk that defines the mechanism says
    # "paradox" + the load-bearing terms. A bridging chunk shares "trade-off"
    # AND those terms, so expansion should pull the mechanism chunk in.
    bridge = _C("The fundamental trade-off is the privacy paradox in INDVOCAB.", index=0)
    mechanism = _C(
        "INDVOCAB randomizes each token embedding once with negligible epsilon "
        "noise; Adaptive Randomized Response flips features by similarity. "
        "Together they form the privacy paradox resolution.",
        index=1,
    )
    noise = _C("Completely unrelated text about gardening and the weather today.", index=2)
    ranked = bm25_rank([bridge, mechanism, noise], "privacy utility trade-off", k=3)
    docs = [c.index for _s, c in ranked]
    assert 0 in docs and 1 in docs  # expansion reached the mechanism chunk
    assert 2 not in docs  # unrelated chunk stays out


def test_unrelated_upload_contributes_nothing() -> None:
    store = DocumentStore()
    store.add("recipe.txt", b"Mix flour, sugar, and butter, then bake at 350 degrees.")
    assert store.retrieve("quantum cryptography key exchange", k=6) == []


def test_retrieve_respects_k() -> None:
    store = DocumentStore()
    text = "\n\n".join(f"privacy utility paragraph number {i} about INDVOCAB" for i in range(20))
    store.add("paper.txt", text.encode())
    assert len(store.retrieve("privacy utility INDVOCAB", k=3)) <= 3
