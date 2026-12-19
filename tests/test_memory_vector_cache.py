"""Tests for coherent matrix caching across chat, document, and mail vector search."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from arelis.core.memory import SessionMemory
from arelis.memory import MemoryStore


def test_vector_search_cache_hits_and_matches_exact_ranking(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "mem.db")
    try:
        store.start_session()
        mem = SessionMemory(sink=store)
        mem.add("user", "alpha astrophysics")
        mem.add("notice", "notice should never be returned")
        mem.add("assistant", "beta orbital mechanics")
        rows = store.get_messages(store.session_id or "")

        v_alpha = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v_notice = np.array([0.99, 0.1, 0.0, 0.0], dtype=np.float32)
        v_beta = np.array([0.4, 0.9, 0.0, 0.0], dtype=np.float32)
        for row, vec in zip(rows, (v_alpha, v_notice, v_beta), strict=True):
            store.upsert_embedding(int(row["id"]), "m1", vec)

        hits1 = store.vector_search(np.array([1.0, 0.1, 0.0, 0.0]), model="m1", limit=2)
        assert [h.content for h in hits1] == ["alpha astrophysics", "beta orbital mechanics"]
        assert ("chat", "m1", 4) in store._vec_cache

        cached_entry = store._vec_cache[("chat", "m1", 4)]
        hits2 = store.vector_search(np.array([0.0, 1.0, 0.0, 0.0]), model="m1", limit=2)
        assert [h.content for h in hits2] == ["beta orbital mechanics", "alpha astrophysics"]
        # Unmodified DB must reuse cached matrix without rebuild.
        assert store._vec_cache[("chat", "m1", 4)] is cached_entry

        # Doc & mail vector search coherence + Top-K order parity
        store.replace_document_chunks(
            root_name="ws",
            rel_path="notes.md",
            mtime_ns=1,
            size=10,
            chunks=["doc zero", "doc target"],
        )
        c_ids = [
            int(r["id"])
            for r in store._conn.execute("SELECT id FROM document_chunks ORDER BY ordinal").fetchall()
        ]
        store.upsert_document_embedding(c_ids[0], "m1", np.array([0.1, 0.9, 0.0, 0.0]))
        store.upsert_document_embedding(c_ids[1], "m1", np.array([0.95, 0.05, 0.0, 0.0]))
        dhits = store.vector_search_documents(np.array([1.0, 0.0, 0.0, 0.0]), model="m1", limit=1)
        assert len(dhits) == 1 and dhits[0].content == "doc target" and dhits[0].source == "doc"

        m1 = store.upsert_mail_message(
            uid="u1", sender="a@x", subject="S1", date_text="Mon", unread=True, body="hello"
        )
        m2 = store.upsert_mail_message(
            uid="u2", sender="b@x", subject="S2", date_text="Tue", unread=False, body="world"
        )
        store.upsert_mail_embedding(m1, "m1", np.array([0.2, 0.8, 0.0, 0.0]))
        store.upsert_mail_embedding(m2, "m1", np.array([0.9, 0.1, 0.0, 0.0]))
        mhits = store.vector_search_mail(np.array([1.0, 0.0, 0.0, 0.0]), model="m1", limit=2)
        assert [h.title for h in mhits] == ["S2", "S1"]
        assert all(h.source == "mail" for h in mhits)
    finally:
        store.close()
        assert store._vec_cache == {}


def test_vector_search_cache_invalidates_on_local_and_external_writes(tmp_path: Path) -> None:
    db_path = tmp_path / "shared.db"
    s1 = MemoryStore(db_path)
    s2 = MemoryStore(db_path)
    try:
        sid = s1.start_session()
        s1.append_to_session(sid, "user", "first fact")
        s1.append_to_session(sid, "user", "second fact")
        mrows = s1.get_messages(sid)
        id1, id2 = int(mrows[0]["id"]), int(mrows[1]["id"])
        s1.upsert_embedding(id1, "m1", np.array([1.0, 0.0, 0.0, 0.0]))
        s1.upsert_embedding(id2, "m1", np.array([0.0, 1.0, 0.0, 0.0]))

        assert [h.content for h in s1.vector_search([1.0, 0.0, 0.0, 0.0], model="m1", limit=1)] == [
            "first fact"
        ]

        # External second connection inserts/commits -> PRAGMA data_version catches it!
        s2.append_to_session(sid, "user", "external hot match")
        id3 = int(s2.get_messages(sid)[-1]["id"])
        s2.upsert_embedding(id3, "m1", np.array([0.92, 0.39, 0.0, 0.0]))
        s2.upsert_embedding(id2, "m1", np.array([0.85, 0.52, 0.0, 0.0]))
        top = s1.vector_search([0.85, 0.52, 0.0, 0.0], model="m1", limit=1)
        assert top[0].content == "second fact"

        # Local delete via raw SQL invalidates s1 cache via total_changes!
        s1._conn.execute("DELETE FROM embeddings WHERE message_id = ?", (id2,))
        s1._conn.commit()
        after_del = s1.vector_search([0.85, 0.52, 0.0, 0.0], model="m1", limit=3)
        assert [h.content for h in after_del] == ["external hot match", "first fact"]
    finally:
        s1.close()
        s2.close()
