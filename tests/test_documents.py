"""Local document-ingest stage: extract -> chunk -> retrieve, all host-local.
No network, no model call. Mirrors CLAUDE.md §3 ingest design."""
from __future__ import annotations

from noir_agentic_demo.documents.chunk import chunk_document
from noir_agentic_demo.documents.extract import extract
from noir_agentic_demo.documents.store import DocumentStore
from noir_agentic_demo.loop.controller import LoopController
from noir_agentic_demo.model_client.stub import StubClient


def test_extract_plain_text_and_code():
    assert extract("notes.txt", b"hello world").text == "hello world"
    py = extract("m.py", b"def f():\n    return 1\n")
    assert "def f()" in py.text
    assert py.note == ""  # known text extension, no note


def test_extract_unknown_extension_reads_as_text():
    doc = extract("data.weird", b"plain bytes here")
    assert doc.text == "plain bytes here"
    assert doc.note == "read as plain text"


def test_extract_image_has_no_text_but_does_not_crash():
    doc = extract("photo.png", b"\x89PNG\r\n")
    assert doc.text == ""
    assert "no embedded text" in doc.note


def test_extract_corrupt_pdf_degrades_gracefully():
    doc = extract("broken.pdf", b"not really a pdf")
    assert doc.text == ""
    assert doc.note  # a note rather than an exception


def test_chunking_splits_long_text_with_overlap():
    para = "Sentence about budgets and quarterly research planning. " * 60
    text = "\n\n".join([para, para, para])
    chunks = chunk_document("big.txt", text)
    assert len(chunks) > 1
    assert all(c.doc == "big.txt" for c in chunks)
    assert all(c.tokens for c in chunks)
    # indices are sequential
    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_retrieve_ranks_relevant_chunk_first_and_drops_irrelevant():
    store = DocumentStore()
    text = (
        "The Q3 research budget is 4.2 million dollars.\n\n"
        + "Gardening tips: water tomatoes weekly in summer heat.\n\n"
        + "The hiring plan adds five engineers in the Berlin office.\n\n"
    )
    # repeat to force multiple chunks
    store.add("doc.txt", (text * 8).encode())
    hits = store.retrieve("what is the Q3 research budget", k=3)
    assert hits, "expected at least one relevant chunk"
    assert "budget" in hits[0].text.lower()
    # every returned chunk has positive overlap
    assert all(h.score > 0 for h in hits)


def test_empty_store_returns_nothing():
    assert DocumentStore().retrieve("anything") == []


def test_relevant_chunks_are_injected_into_the_prompt():
    store = DocumentStore()
    store.add(
        "spec.txt",
        b"The maximum widget throughput is 4200 units per hour under load.",
    )
    stub = StubClient(script=["ANSWER: 4200 units per hour."])
    result = LoopController(stub).run("What is the widget throughput?", documents=store)

    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "4200 units per hour" in prompt_text  # excerpt reached the model
    assert "ATTACHED DOCUMENTS" in prompt_text  # framed as trusted context
    assert result.doc_chunks and result.doc_chunks[0].doc == "spec.txt"


def test_no_documents_means_no_doc_context():
    stub = StubClient(script=["ANSWER: ok"])
    result = LoopController(stub).run("hello", documents=DocumentStore())
    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "ATTACHED DOCUMENTS" not in prompt_text
    assert result.doc_chunks == []


def test_project_instructions_reach_the_system_prompt():
    stub = StubClient(script=["ANSWER: ok"])
    LoopController(stub).run(
        "What is 2+2?", mode="chat", extra_system="Always answer in pirate speak."
    )
    system = stub.requests[0].messages[0].content
    assert "PROJECT INSTRUCTIONS" in system
    assert "pirate speak" in system


def test_remove_evicts_document_and_chunks():
    store = DocumentStore()
    store.add("a.txt", b"alpha widget throughput numbers here")
    store.add("b.txt", b"beta gadget latency figures here")
    assert len(store.documents) == 2 and len(store) > 0

    assert store.remove("a.txt") is True
    assert [d.name for d in store.documents] == ["b.txt"]
    # a.txt's chunks no longer retrievable; b.txt's still are
    assert all(c.doc == "b.txt" for c in store.retrieve("gadget latency"))
    assert store.retrieve("alpha widget") == []

    assert store.remove("a.txt") is False  # already gone
