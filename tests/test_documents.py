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


# --- file-recognition fixes (docs/file-recognition-plan.md P0+P1) ------------


def test_generic_query_small_file_still_reaches_prompt():
    # "summarize this file" shares no terms with the document, so BM25 alone
    # retrieves nothing; the small-corpus full include must carry it anyway.
    store = DocumentStore()
    store.add("report.txt", b"Revenue grew 14 percent. Churn fell to 3.1 percent.")
    stub = StubClient(script=["ANSWER: it is a revenue report."])
    result = LoopController(stub).run("summarize this file", documents=store)
    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "Revenue grew 14 percent" in prompt_text
    assert result.doc_chunks and result.doc_chunks[0].doc == "report.txt"


def test_zero_recall_on_large_corpus_falls_back_to_leading_chunks():
    store = DocumentStore()
    filler_a = "Infrastructure spending review with vendor audits. " * 300
    filler_b = "Hiring roadmap covering Berlin office growth targets. " * 300
    store.add("a.txt", filler_a.encode())
    store.add("b.txt", filler_b.encode())
    ctl = LoopController(StubClient())
    # corpus is way past the full-include budget, and the (Spanish) query has
    # zero term overlap — ranking returns nothing, so leading chunks must.
    assert sum(len(c.text) for c in store.all_chunks()) > ctl._cfg.doc_full_include_chars
    assert store.retrieve("que dice el archivo?", k=10) == []
    chunks = ctl._retrieve_documents("que dice el archivo?", store)
    assert chunks and len(chunks) <= ctl._cfg.doc_chunks_k
    # round-robin: every file is represented, starting from each file's lead
    assert {c.doc for c in chunks} == {"a.txt", "b.txt"}
    assert {(c.doc, c.index) for c in chunks[:2]} == {("a.txt", 0), ("b.txt", 0)}


def test_dominant_file_does_not_starve_the_others():
    # Two large files: the query matches file A strongly and file B not at all.
    # Global BM25 top-k would hand every slot to A; the per-document coverage
    # floor must still surface at least one chunk from B so the model can see it.
    store = DocumentStore()
    filler_a = "Quarterly revenue and churn metrics with detailed figures. " * 300
    filler_b = "Kubernetes cluster autoscaling and pod scheduling internals. " * 300
    store.add("finance.txt", filler_a.encode())
    store.add("infra.txt", filler_b.encode())
    ctl = LoopController(StubClient())
    assert (
        sum(len(c.text) for c in store.all_chunks())
        > ctl._cfg.doc_full_include_chars
    )
    # Ranking alone concentrates on the matching file...
    ranked = store.retrieve("what were the revenue and churn figures?", k=10)
    assert {c.doc for c in ranked} == {"finance.txt"}
    # ...but retrieval with the coverage floor represents BOTH files.
    chunks = ctl._retrieve_documents("what were the revenue and churn figures?", store)
    assert {c.doc for c in chunks} == {"finance.txt", "infra.txt"}
    assert len(chunks) <= max(ctl._cfg.doc_chunks_k, 2)


def test_doc_context_frame_names_every_file():
    store = DocumentStore()
    store.add("a.txt", b"Alpha project budget is 5000 dollars.")
    store.add("b.txt", b"Beta project deadline is next Tuesday.")
    stub = StubClient(script=["ANSWER: combined."])
    LoopController(stub).run("summarize both files", documents=store)
    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "a.txt" in prompt_text and "b.txt" in prompt_text
    # The frame no longer singles out only the first document.
    assert "consider every excerpt below" in prompt_text


def test_manifest_lists_files_and_flags_unreadable_ones():
    store = DocumentStore()
    store.add("photo.png", b"\x89PNG\r\n")  # image: no extractable text
    stub = StubClient(script=["ANSWER: I can see photo.png but cannot read it."])
    result = LoopController(stub).run("what is in the image?", documents=store)
    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "ATTACHED FILES" in prompt_text
    assert "photo.png" in prompt_text
    assert "no embedded text" in prompt_text  # extraction note reaches the model
    assert result.doc_chunks == []  # nothing retrievable, but the file is known


def test_empty_store_produces_no_manifest():
    stub = StubClient(script=["ANSWER: ok"])
    LoopController(stub).run("hello", documents=DocumentStore())
    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "ATTACHED FILES" not in prompt_text


def test_converse_turn_with_files_attached_this_turn_routes_to_auto():
    # A bare pleasantry normally takes the converse fast-path, which cannot see
    # documents — when the user ATTACHED a file to this very turn the controller
    # must fall through to auto so the file stays reachable ("mira este archivo").
    store = DocumentStore()
    store.add("notes.txt", b"Meeting notes: ship the beta on Friday.")
    stub = StubClient(script=["ANSWER: your notes say ship Friday."])
    result = LoopController(stub).run(
        "thanks", documents=store, attached_files=["notes.txt"]
    )
    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "ATTACHED FILES" in prompt_text  # not the converse path
    assert result.doc_chunks  # documents reached the episode


def test_converse_turn_with_only_old_unrelated_files_stays_converse():
    # The counterweight (docs/document-context-plan.md): a pleasantry in a
    # conversation that merely HAS an old, unrelated file is still chitchat.
    # Forcing these to "auto" is what dragged every turn into the document path.
    store = DocumentStore()
    store.add("notes.txt", b"Meeting notes: ship the beta on Friday.")
    stub = StubClient(script=["You're very welcome!"])
    LoopController(stub).run("thanks", documents=store)
    prompt_text = " ".join(m.content for m in stub.requests[0].messages)
    assert "ATTACHED FILES" not in prompt_text
    assert "warm, friendly assistant" in prompt_text  # the converse prompt


# --- P2/P3 (docs/file-recognition-plan.md): honest notes + history-aware query


def test_office_binary_gets_unsupported_note_not_mojibake():
    doc = extract("sheet.xlsx", b"PK\x03\x04\x00\x00binarygarbage\xff\xfe")
    assert doc.text == ""
    assert "unsupported format" in doc.note


def test_unknown_binary_sniffed_as_binary_not_text():
    doc = extract("blob.dat", bytes(range(256)) * 8)
    assert doc.text == ""
    assert "binary file" in doc.note


def test_followup_with_no_term_overlap_retrieves_via_history():
    store = DocumentStore()
    text = (
        "The maximum widget throughput is 4200 units per hour under load.\n\n"
        + "Gardening tips: water tomatoes weekly in summer heat.\n\n"
    ) * 30
    store.add("spec.txt", text.encode())
    followup = "and the exact figure?"  # no overlap with the document at all
    assert store.retrieve(followup, k=5) == []  # BM25 alone: zero recall
    hits = store.retrieve(
        followup, k=5, aux_query="what is the widget throughput limit"
    )
    assert hits and "4200" in hits[0].text


def test_controller_passes_history_as_aux_query():
    store = DocumentStore()
    text = (
        "The maximum widget throughput is 4200 units per hour under load.\n\n"
        + "Gardening tips: water tomatoes weekly in summer heat.\n\n"
    ) * 30
    store.add("spec.txt", text.encode())
    from noir_agentic_demo.loop.controller import LoopConfig
    from noir_agentic_demo.model_client.types import Message

    # Force the ranking path (disable full include) so aux history is what
    # rescues the anaphoric follow-up, not the small-corpus fallback.
    ctl = LoopController(StubClient(), config=LoopConfig(doc_full_include_chars=0))
    history = [
        Message(role="user", content="what is the widget throughput?"),
        Message(role="assistant", content="It is documented in the spec."),
    ]
    chunks = ctl._retrieve_documents("and the exact figure?", store, history)
    assert chunks and any("4200" in c.text for c in chunks)
    # ranked hit (positive score), not the lead-chunks fallback
    assert chunks[0].score > 0


# --- Document salience (docs/document-context-plan.md): the counterweight to
# the anti-under-use tuning. An unrelated question must NOT drag the attached
# file into the prompt as authoritative source material.


def _prompt_of(stub) -> str:
    return " ".join(m.content for m in stub.requests[0].messages)


def _resume_store() -> DocumentStore:
    store = DocumentStore()
    store.add(
        "resume.txt",
        b"Daniel Jeun. Machine learning engineer. Built a retrieval system "
        b"over clinical imaging data at NJIT. Skills: Python, PyTorch, BM25.",
    )
    return store


def test_unrelated_question_gets_neutral_frame_not_source_material():
    # The reported bug: ask something the file has nothing to do with, and the
    # agent explains the file. The authoritative frame must not fire.
    stub = StubClient(script=["ANSWER: Paris."])
    LoopController(stub).run("what is the capital of France?", documents=_resume_store())
    prompt = _prompt_of(stub)
    assert "ATTACHED DOCUMENTS" not in prompt  # no authoritative frame
    assert "authoritative source material" not in prompt
    assert "ATTACHED FILES" in prompt  # manifest still there: never deny a file


def test_unrelated_question_pulls_in_no_excerpts_at_all():
    # Small corpus: the full-include bypass would have injected the whole file
    # verbatim regardless of the question. It must not fire on a background turn.
    store = _resume_store()
    assert sum(len(c.text) for c in store.all_chunks()) <= 24_000  # would full-include
    ctl = LoopController(StubClient())
    assert ctl._doc_salience("what is the capital of France?", store) == "background"
    assert ctl._retrieve_documents(
        "what is the capital of France?", store, salience="background"
    ) == []


def test_zero_recall_background_turn_does_not_fall_back_to_lead_chunks():
    # The large-corpus path: BM25 finds nothing, and the lead-chunk fallback
    # used to inject each file's opening anyway. Not on a background turn.
    store = DocumentStore()
    store.add("gardening.txt", b"Water tomatoes weekly in summer heat.\n\n" * 400)
    ctl = LoopController(StubClient())
    assert ctl._doc_salience("what is 17 times 6?", store) == "background"
    assert ctl._retrieve_documents(
        "what is 17 times 6?", store, salience="background"
    ) == []


def test_background_excerpts_carry_the_ignore_instruction():
    # A background turn CAN still surface a genuinely-scoring excerpt — it just
    # must arrive framed as optional reference, with the ignore clause.
    store = _resume_store()
    ctl = LoopController(StubClient())
    chunks = ctl._retrieve_documents("pytorch", store, salience="background")
    frame = ctl._format_doc_context(store.documents, chunks, "background")
    assert "REFERENCE MATERIAL" in frame
    assert "IGNORE THEM COMPLETELY" in frame
    assert "authoritative source material" not in frame


# --- the three ways a turn earns the document-directed treatment


def test_attaching_a_file_this_turn_is_foreground():
    ctl = LoopController(StubClient())
    salience = ctl._doc_salience(
        "what is the capital of France?", _resume_store(), ["resume.txt"]
    )
    assert salience == "foreground"


def test_deictic_reference_is_directed_in_english_and_spanish():
    ctl = LoopController(StubClient())
    store = _resume_store()
    for task in (
        "summarize the document",
        "what does this file say about skills?",
        "de que trata el archivo?",
        "resume el documento",
    ):
        assert ctl._doc_salience(task, store) == "directed", task


def test_topical_question_is_directed_without_any_reference_word():
    # A follow-up genuinely about the file's content, naming no file: the BM25
    # floor is what must catch it, or real doc questions would break.
    ctl = LoopController(StubClient())
    assert ctl._doc_salience(
        "what machine learning frameworks does he know?", _resume_store()
    ) == "directed"


def test_directed_turn_keeps_the_authoritative_frame_and_full_include():
    stub = StubClient(script=["ANSWER: Python, PyTorch, BM25."])
    LoopController(stub).run("summarize the document", documents=_resume_store())
    prompt = _prompt_of(stub)
    assert "ATTACHED DOCUMENTS" in prompt
    assert "authoritative source material" in prompt
    assert "PyTorch" in prompt  # full include still fires where it should


def test_gating_can_be_disabled_for_ab():
    store = _resume_store()
    from noir_agentic_demo.loop.controller import LoopConfig

    ctl = LoopController(StubClient(), config=LoopConfig(doc_salience_gating=False))
    assert ctl._doc_salience("what is the capital of France?", store) == "directed"


# --- placement + trim order


def test_background_doc_block_precedes_history_and_directed_follows_it():
    store = _resume_store()
    from noir_agentic_demo.model_client.types import Message

    history = [
        Message(role="user", content="earlier question"),
        Message(role="assistant", content="earlier answer"),
    ]
    background = StubClient(script=["ANSWER: Paris."])
    LoopController(background).run(
        "what is the capital of France?", history=history, documents=store
    )
    texts = [m.content for m in background.requests[0].messages]
    doc_i = next(i for i, t in enumerate(texts) if "ATTACHED FILES" in t)
    hist_i = next(i for i, t in enumerate(texts) if "earlier question" in t)
    assert doc_i < hist_i  # trimmed first, and further from the question

    directed = StubClient(script=["ANSWER: Python, PyTorch, BM25."])
    LoopController(directed).run(
        "summarize the document", history=history, documents=store
    )
    texts = [m.content for m in directed.requests[0].messages]
    doc_i = next(i for i, t in enumerate(texts) if "ATTACHED FILES" in t)
    hist_i = next(i for i, t in enumerate(texts) if "earlier question" in t)
    assert doc_i > hist_i  # adjacent to the question it is about


def test_short_anaphoric_followup_stays_directed_via_history():
    # "explain that more simply" carries no content terms, so BM25 on the task
    # alone scores nothing — the antecedent turn is the only signal that this
    # still continues a document discussion.
    from noir_agentic_demo.model_client.types import Message

    store = _resume_store()
    ctl = LoopController(StubClient())
    history = [
        Message(role="user", content="what machine learning frameworks does he know?"),
        Message(role="assistant", content="PyTorch, per resume.txt."),
    ]
    assert ctl._doc_salience("explain that more simply", store) == "background"
    assert ctl._doc_salience(
        "explain that more simply", store, history=history
    ) == "directed"


def test_long_turn_with_a_pronoun_is_not_dragged_back_to_the_documents():
    # The bound that keeps the anaphora rescue from becoming "any later turn in
    # a conversation that once discussed a file".
    from noir_agentic_demo.model_client.types import Message

    store = _resume_store()
    ctl = LoopController(StubClient())
    history = [
        Message(role="user", content="what machine learning frameworks does he know?"),
        Message(role="assistant", content="PyTorch, per resume.txt."),
    ]
    task = (
        "I am planning a trip to Lisbon next spring and I want to know whether "
        "it is worth renting a car for the coastal towns nearby"
    )
    assert len(task) > 80
    assert ctl._doc_salience(task, store, history=history) == "background"
