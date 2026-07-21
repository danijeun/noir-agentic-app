"""Persistent, encrypted file store + project store + composite retrieval.
All host-local; nothing here touches the network (egress guard is autouse)."""
from __future__ import annotations

from cryptography.fernet import Fernet

from noir_agentic_demo.documents.composite import CompositeDocumentSource
from noir_agentic_demo.documents.file_store import EncryptedFileStore
from noir_agentic_demo.projects.store import ProjectStore


def make_store(tmp_path, name="files"):
    return EncryptedFileStore(tmp_path / name, Fernet.generate_key())


def test_add_list_retrieve_round_trip(tmp_path):
    store = make_store(tmp_path)
    meta = store.add(
        "spec.txt",
        b"The maximum widget throughput is 4200 units per hour under load.",
        "text/plain",
    )
    assert meta.id and meta.name == "spec.txt"
    assert [m.name for m in store.list()] == ["spec.txt"]
    hits = store.retrieve("widget throughput", k=3)
    assert hits and "4200" in hits[0].text


def test_original_bytes_preserved_for_preview(tmp_path):
    store = make_store(tmp_path)
    data = b"%PDF-fake-bytes-\x00\x01original"
    meta = store.add("doc.pdf", data, "application/pdf")
    got = store.open_original(meta.id)
    assert got is not None
    name, ct, raw = got
    assert name == "doc.pdf" and ct == "application/pdf" and raw == data


def test_encrypted_at_rest(tmp_path):
    store = make_store(tmp_path)
    store.add("secret.txt", b"sentinel-content-zzz", "text/plain")
    for path in (tmp_path / "files").glob("*.enc"):
        assert b"sentinel-content-zzz" not in path.read_bytes()


def test_survives_reopen(tmp_path):
    key = Fernet.generate_key()
    EncryptedFileStore(tmp_path / "f", key).add("a.txt", b"persisted budget figures", "text/plain")
    reopened = EncryptedFileStore(tmp_path / "f", key)
    assert [m.name for m in reopened.list()] == ["a.txt"]
    assert reopened.retrieve("budget") and len(reopened) > 0


def test_remove_evicts_file_and_chunks(tmp_path):
    store = make_store(tmp_path)
    a = store.add("a.txt", b"alpha widget throughput", "text/plain")
    store.add("b.txt", b"beta gadget latency", "text/plain")
    assert store.remove(a.id) is True
    assert [m.name for m in store.list()] == ["b.txt"]
    assert store.remove(a.id) is False
    assert store.retrieve("alpha widget") == []


def test_composite_conversation_outranks_project_on_tie(tmp_path):
    project = make_store(tmp_path, "proj")
    conv = make_store(tmp_path, "conv")
    project.add("p.txt", b"The budget is 100 dollars.", "text/plain")
    conv.add("c.txt", b"The budget is 100 dollars.", "text/plain")
    src = CompositeDocumentSource(project, conv)
    hits = src.retrieve("budget", k=2)
    assert hits and hits[0].doc == "c.txt"  # conversation boost wins the tie
    assert len(src) == len(project) + len(conv)


def test_project_store_crud_and_files(tmp_path):
    ps = ProjectStore(tmp_path / "projects", Fernet.generate_key())
    p = ps.create("Research", "Always cite sources.")
    assert ps.get(p.id).name == "Research"
    ps.update(p.id, name="Research v2")
    assert ps.get(p.id).name == "Research v2"
    assert [m.id for m in ps.list()] == [p.id]

    files = ps.files(p.id)
    files.add("notes.txt", b"quarterly research budget figures", "text/plain")
    assert ps.files(p.id).retrieve("budget")

    ps.delete(p.id)
    assert ps.get(p.id) is None and ps.list() == []


def test_all_chunks_spans_files_and_composite_orders_project_first(tmp_path):
    project = make_store(tmp_path, "project")
    conv = make_store(tmp_path, "conv")
    project.add("shared.txt", b"Project-wide style guide content.", "text/plain")
    conv.add("local.txt", b"Conversation-only draft content.", "text/plain")

    assert {c.doc for c in project.all_chunks()} == {"shared.txt"}
    combined = CompositeDocumentSource(project, conv).all_chunks()
    assert [c.doc for c in combined] == ["shared.txt", "local.txt"]
    assert all(c.score == 0.0 for c in combined)  # unscored by design


def test_decrypt_failures_are_counted_not_silent(tmp_path):
    root = tmp_path / "files"
    store = EncryptedFileStore(root, Fernet.generate_key())
    store.add("keep.txt", b"readable content here", "text/plain")
    # A second store on the same directory with a DIFFERENT key: its view must
    # count the now-undecryptable file instead of silently dropping it.
    other = EncryptedFileStore(root, Fernet.generate_key())
    assert other.list() == []
    assert other.unreadable == 1
    assert store.unreadable == 0
