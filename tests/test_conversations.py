from __future__ import annotations

import os

import pytest
from cryptography.fernet import Fernet

from noir_agentic_demo.conversations.store import ConversationStore, TurnRecord
from noir_agentic_demo.loop.types import StepTrace
from noir_agentic_demo.runner import _env_key


def test_env_key_required_refuses_to_auto_generate(monkeypatch):
    # In a real deployment a missing at-rest key must fail loudly, never be
    # silently minted (a non-persisted key would orphan all encrypted data).
    monkeypatch.delenv("NOIR_TEST_KEY", raising=False)
    with pytest.raises(RuntimeError, match="must be set"):
        _env_key("NOIR_TEST_KEY", required=True)
    assert "NOIR_TEST_KEY" not in os.environ  # nothing was generated or persisted


def make_store(tmp_path):
    return ConversationStore(tmp_path / "convs", Fernet.generate_key())


def test_search_matches_title_without_snippet(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("Tax filing questions")
    store.append(meta.id, TurnRecord(role="user", content="how do brackets work"))
    hits = store.search("filing")
    assert [h.meta.id for h in hits] == [meta.id]
    assert hits[0].matched_in == "title"
    assert hits[0].snippet == ""


def test_search_matches_content_with_snippet(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("Random chat")
    store.append(
        meta.id,
        TurnRecord(role="assistant", content="The mitochondria is the powerhouse of the cell."),
    )
    hits = store.search("powerhouse")
    assert [h.meta.id for h in hits] == [meta.id]
    assert hits[0].matched_in == "content"
    assert "powerhouse" in hits[0].snippet.lower()


def test_search_is_case_insensitive_and_short_query_noop(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("Greetings")
    store.append(meta.id, TurnRecord(role="user", content="HELLO there"))
    assert [h.meta.id for h in store.search("hello")] == [meta.id]
    assert store.search("") == []
    assert store.search("   ") == []


def test_search_no_match_returns_empty(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("Cooking")
    store.append(meta.id, TurnRecord(role="user", content="how to boil an egg"))
    assert store.search("quantum") == []


def test_search_scopes_by_project(tmp_path):
    store = make_store(tmp_path)
    a = store.create("alpha note", project_id="p1")
    store.append(a.id, TurnRecord(role="user", content="needle here"))
    b = store.create("beta note")  # unfiled
    store.append(b.id, TurnRecord(role="user", content="needle here"))
    assert {h.meta.id for h in store.search("needle")} == {a.id, b.id}
    assert [h.meta.id for h in store.search("needle", project_id="p1")] == [a.id]
    assert [h.meta.id for h in store.search("needle", unfiled=True)] == [b.id]


def test_round_trip_preserves_records_and_traces(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("What is the capital of France and other things")
    store.append(meta.id, TurnRecord(role="user", content="What is the capital of France?"))
    store.append(
        meta.id,
        TurnRecord(
            role="assistant",
            content="Paris.",
            traces=[StepTrace(step=1, thinking="easy question", visible="ANSWER: Paris.")],
            meta="mode chat",
        ),
    )
    records = store.load(meta.id)
    assert [r.role for r in records] == ["user", "assistant"]
    assert records[1].content == "Paris."
    assert records[1].traces[0].thinking == "easy question"
    assert store.meta(meta.id).title.startswith("What is the capital")


def test_round_trip_preserves_attached_files(tmp_path):
    # A user turn carries file chips (display metadata) that must survive the
    # encrypt → decrypt round trip so the chat can re-render them on reload.
    from noir_agentic_demo.documents.types import StoredFileMeta

    store = make_store(tmp_path)
    meta = store.create("chat with a file")
    store.append(
        meta.id,
        TurnRecord(
            role="user",
            content="summarize this",
            files=[
                StoredFileMeta(
                    id="abc123", name="report.pdf", content_type="application/pdf",
                    n_chars=4200, note="",
                )
            ],
        ),
    )
    records = store.load(meta.id)
    assert records[0].files[0].id == "abc123"
    assert records[0].files[0].name == "report.pdf"
    # Old turns (and assistant turns) default to no files.
    assert store.load(meta.id)[0].files and records[0].role == "user"


def test_legacy_turn_without_files_field_still_decodes(tmp_path):
    # Backward compat: encrypted turns written before `files` existed must still
    # load (the field defaults to []).
    store = make_store(tmp_path)
    meta = store.create("legacy")
    store.append(meta.id, TurnRecord(role="user", content="hi"))
    assert store.load(meta.id)[0].files == []


def test_at_rest_encryption_no_plaintext_on_disk(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("sentinel-title-abc")
    store.append(meta.id, TurnRecord(role="user", content="sentinel-content-xyz"))
    raw = (tmp_path / "convs" / f"{meta.id}.jsonl.enc").read_bytes()
    assert b"sentinel-content-xyz" not in raw
    assert b"sentinel-title-abc" not in raw
    assert b"user" not in raw


def test_list_newest_first_and_delete(tmp_path):
    store = make_store(tmp_path)
    a = store.create("first")
    b = store.create("second")
    store.append(a.id, TurnRecord(role="user", content="bump"))  # a touched last
    listed = store.list()
    assert [m.id for m in listed] == [a.id, b.id]
    store.delete(a.id)
    assert [m.id for m in store.list()] == [b.id]


def test_truncate_rewinds_to_keep_turns(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("edit-resend")
    store.append(meta.id, TurnRecord(role="user", content="U1"))
    store.append(meta.id, TurnRecord(role="assistant", content="A1"))
    store.append(meta.id, TurnRecord(role="user", content="U2"))
    store.append(meta.id, TurnRecord(role="assistant", content="A2"))

    store.truncate(meta.id, 2)  # keep U1, A1; drop U2, A2
    records = store.load(meta.id)
    assert [r.content for r in records] == ["U1", "A1"]
    # metadata line survives and the conversation is still appendable
    assert store.meta(meta.id).title == "edit-resend"
    store.append(meta.id, TurnRecord(role="user", content="U2b"))
    assert [r.content for r in store.load(meta.id)] == ["U1", "A1", "U2b"]


def test_truncate_zero_keeps_only_metadata(tmp_path):
    store = make_store(tmp_path)
    meta = store.create("wipe")
    store.append(meta.id, TurnRecord(role="user", content="U1"))
    store.truncate(meta.id, 0)
    assert store.load(meta.id) == []
    assert store.meta(meta.id).title == "wipe"


def test_truncate_missing_conversation_raises(tmp_path):
    store = make_store(tmp_path)
    with pytest.raises(FileNotFoundError):
        store.truncate("nope", 1)


def test_unreadable_files_skipped(tmp_path):
    store = make_store(tmp_path)
    store.create("good")
    (tmp_path / "convs" / "junk.jsonl.enc").write_bytes(b"not encrypted\n")
    assert len(store.list()) == 1


def test_project_id_persists_and_filters(tmp_path):
    store = make_store(tmp_path)
    a = store.create("in project", project_id="proj1")
    store.create("loose")
    store.append(a.id, TurnRecord(role="user", content="hi"))  # still readable
    assert store.meta(a.id).project_id == "proj1"
    assert [m.id for m in store.list(project_id="proj1")] == [a.id]
    assert [m.title for m in store.list(unfiled=True)] == ["loose"]


def test_set_project_and_rename_preserve_turns(tmp_path):
    store = make_store(tmp_path)
    m = store.create("orig", project_id=None)
    store.append(m.id, TurnRecord(role="user", content="U1"))
    store.append(m.id, TurnRecord(role="assistant", content="A1"))
    store.set_project(m.id, "proj9")
    store.rename(m.id, "renamed")
    assert store.meta(m.id).project_id == "proj9"
    assert store.meta(m.id).title == "renamed"
    assert [r.content for r in store.load(m.id)] == ["U1", "A1"]
    store.set_project(m.id, None)
    assert store.meta(m.id).project_id is None
