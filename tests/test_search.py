import sqlite3
import threading

import pytest

from app.search import SearchConfig, SearchService, best_passage, chunk_text, fts_query
from app.storage import Store
from tests.legacy_database import mark_as_version_2
from tests.pdf_samples import make_pdf


def make_store(tmp_path):
    store = Store(tmp_path / "bridge.sqlite3")
    store.create_session_group("Private", "#ef4444", "lock", group_id="private")
    store.create_session("public-session", "Public board")
    store.create_session("private-session", "Private board", group_id="private")
    return store


def test_basic_search_syncs_live_sources_and_deleted_exchanges(tmp_path):
    store = make_store(tmp_path)
    exchange = store.save_exchange(
        "public-session", "test", "Wojtek rode a skateboard in Krakow", "That happened in June"
    )
    service = SearchService(store)

    results = service.basic_search("skateboard Krakow", limit=10)

    assert any(item["source_kind"] == "conversation" for item in results)
    assert any(item["session_id"] == "public-session" for item in results)

    store.delete_exchange(exchange.exchange_id)
    assert service.basic_search("skateboard", limit=10) == []

    store.restore_exchange(exchange.exchange_id)
    assert service.basic_search("skateboard", limit=10)


def test_basic_search_includes_session_and_group_files(tmp_path):
    store = make_store(tmp_path)
    store.save_session_file(
        "public-session", "notes.md", "The walnut launch checklist", mime_type="text/markdown", created_by="owner"
    )
    store.save_group_file(
        "private", "secret.md", "A confidential capybara protocol", mime_type="text/markdown", created_by="owner"
    )
    service = SearchService(store)

    session_hit = service.basic_search("walnut", limit=10)[0]
    group_hit = service.basic_search("capybara", limit=10)[0]

    assert session_hit["source_kind"] == "session_file"
    assert session_hit["session_id"] == "public-session"
    assert group_hit["source_kind"] == "group_file"
    assert group_hit["group_id"] == "private"


def test_search_indexes_extracted_pdf_text_and_skips_image_only_pdf(tmp_path):
    store = make_store(tmp_path)
    extracted = "--- Page 1 ---\nThe PDF contains a telescope checklist"
    store.save_session_pdf(
        "public-session",
        "brief.pdf",
        make_pdf("The PDF contains a telescope checklist"),
        extracted_text=extracted,
        page_count=1,
        extraction_status="ready",
        extracted_text_bytes=len(extracted.encode("utf-8")),
    )
    store.save_session_pdf(
        "public-session",
        "scan.pdf",
        make_pdf(None),
        extracted_text="",
        page_count=1,
        extraction_status="no_text",
        extracted_text_bytes=0,
    )
    service = SearchService(store)

    assert any(item["title"] == "brief.pdf" for item in service.basic_search("telescope"))
    assert all(row["title"] != "scan.pdf" for row in service._source_rows())


def test_group_move_is_reflected_on_next_search(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "A unique marzipan note", "ack")
    service = SearchService(store)
    assert service.basic_search("marzipan")[0]["group_id"] == "uncategorized"

    store.set_session_group("public-session", "private")

    assert service.basic_search("marzipan")[0]["group_id"] == "private"


def test_unchanged_sources_skip_full_document_rescan(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "A stable pistachio note", "ack")
    service = SearchService(store)
    assert service.basic_search("pistachio")

    monkeypatch.setattr(
        service,
        "_source_rows",
        lambda: pytest.fail("unchanged source tables should not be rescanned"),
    )

    assert service.basic_search("pistachio")


def test_fts_query_is_literal_and_empty_safe():
    assert fts_query('"red team" OR secret:*') == '"red team" AND "OR" AND "secre"*'
    assert fts_query('"red team" OR secret:*', any_term=True) == '"red team" OR "OR" OR "secre"*'
    assert fts_query(" --- ") == ""


def test_fts_query_stems_inflected_words_but_keeps_ids_exact():
    assert fts_query("agentów") == '"agent"*'
    assert fts_query("agentami") == '"agent"*'
    assert fts_query("RAG v2 e9bafcad") == '"RAG" AND "v2" AND "e9bafcad"'


def test_bm25_requires_every_word_then_falls_back_to_any(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "agent i kumkwat razem", "reply")
    store.save_exchange("private-session", "test", "tylko agentami", "reply")
    service = SearchService(store)

    results, match = service.bm25_search("agentów kumkwat")
    assert match == "all"
    assert [item["session_id"] for item in results] == ["public-session"]

    results, match = service.bm25_search("agentów pomarańcza")
    assert match == "any"
    assert {item["session_id"] for item in results} == {"public-session", "private-session"}


def test_best_passage_centers_on_the_densest_matches():
    content = "wstęp " * 2000 + "tu jest lokalny search z gemmą " + "koniec " * 2000
    passage = best_passage(content, "lokalny gemma", chunk_tokens=100)
    assert "lokalny search" in passage["passage"]
    assert passage["passage_truncated_start"] and passage["passage_truncated_end"]
    marked = [passage["passage"][r["start"]:r["end"]] for r in passage["passage_highlights"]]
    assert "lokalny" in marked


def test_chunk_text_honors_token_budget_and_overlap():
    text = " ".join(f"token-{index}" for index in range(160))
    chunks = chunk_text(text, chunk_size=40, overlap=8)

    assert len(chunks) > 2
    assert all(chunk.token_count <= 40 for chunk in chunks)
    assert chunks[0].token_ids[-8:] == chunks[1].token_ids[:8]


def test_index_estimate_respects_group_consent_overlap_and_model_price(tmp_path):
    store = make_store(tmp_path)
    public_text = " ".join(f"public-{index}" for index in range(120))
    private_text = " ".join(f"private-{index}" for index in range(500))
    store.save_exchange("public-session", "test", public_text, "public reply")
    store.save_exchange("private-session", "test", private_text, "private reply")
    service = SearchService(store)
    config = SearchConfig(
        enabled=True,
        included_group_ids=("uncategorized",),
        chunk_size=64,
        chunk_overlap=16,
        embedding_model="text-embedding-3-small",
    )

    estimate = service.estimate_index(config)

    assert estimate["document_count"] == 1
    assert estimate["chunk_count"] > 1
    assert estimate["embedding_token_count"] > estimate["source_token_count"]
    assert estimate["overlap_token_count"] > 0
    assert estimate["price_usd_per_million_tokens"] == 0.02
    assert estimate["estimated_cost_usd"] == pytest.approx(
        estimate["embedding_token_count"] * 0.02 / 1_000_000
    )
    assert estimate["cohere_included"] is False

    custom = SearchConfig.from_dict({**config.to_dict(), "embedding_model": "custom-model"})
    assert service.estimate_index(custom)["estimated_cost_usd"] is None


def test_search_config_validation_and_privacy_partition():
    with pytest.raises(ValueError, match="overlap"):
        SearchConfig(chunk_size=100, chunk_overlap=100).validate()

    config = SearchConfig(enabled=True, included_group_ids=("uncategorized",))
    approved, local_only = config.partition_groups(["uncategorized", "private"])
    assert approved == {"uncategorized"}
    assert local_only == {"private"}

    with pytest.raises(TypeError, match="enabled must be a boolean"):
        SearchConfig.from_dict({"enabled": "false"})
    with pytest.raises(ValueError, match="at least one search source"):
        SearchConfig(
            include_conversations=False,
            include_session_files=False,
            include_group_files=False,
        ).validate()


def test_schema_uses_fts5_and_keeps_private_documents_local(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "shared apricot", "public answer")
    store.save_exchange("private-session", "test", "private apricot", "private answer")
    service = SearchService(store)
    service.sync_documents()

    with sqlite3.connect(store.db_path) as conn:
        schema = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'search_documents_fts'"
        ).fetchone()[0]
    assert "fts5" in schema.lower()

    config = SearchConfig(enabled=True, included_group_ids=("uncategorized",))
    approved, local_only = service.partition_basic_candidates("apricot", config)
    assert {item["group_id"] for item in approved} == {"uncategorized"}
    assert {item["group_id"] for item in local_only} == {"private"}

def test_rebuild_sends_only_approved_groups_to_openai(tmp_path):
    store = make_store(tmp_path)
    store.update_session_group("private", is_sensitive=True)
    store.save_exchange("public-session", "test", "public nectarine evidence", "public reply")
    store.save_exchange("private-session", "test", "private dragonfruit evidence", "private reply")
    store.save_session_file(
        "public-session", "public.md", "public plum file evidence", mime_type="text/markdown"
    )
    store.save_session_file(
        "private-session", "secret.md", "private mangosteen session file", mime_type="text/markdown"
    )
    store.save_group_file(
        "private", "shared-secret.md", "private kumquat group file", mime_type="text/markdown"
    )
    service = SearchService(store)
    sent: list[str] = []

    def fake_embed(api_key, texts, config, **kwargs):
        sent.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    service.embed_texts = fake_embed
    config = SearchConfig(
        enabled=True,
        included_group_ids=("uncategorized", "private"),
        chunk_size=64,
        chunk_overlap=8,
        embedding_dimensions=2,
    )
    status = service.rebuild_index("test-key", config)

    assert status["status"] == "ready"
    assert status["active_generation"] == 1
    assert any("nectarine" in text for text in sent)
    assert any("plum" in text for text in sent)
    assert all("dragonfruit" not in text for text in sent)
    assert all("mangosteen" not in text for text in sent)
    assert all("kumquat" not in text for text in sent)


def test_sensitive_scope_mutation_serializes_rebuild_start(tmp_path):
    store = make_store(tmp_path)
    service = SearchService(store)
    stale_config = SearchConfig(enabled=True, included_group_ids=("private",))
    started = threading.Event()
    errors: list[str] = []

    def start_stale_rebuild() -> None:
        started.set()
        try:
            service.start_rebuild("test-key", stale_config)
        except ValueError as exc:
            errors.append(str(exc))

    with service.external_scope_mutation():
        thread = threading.Thread(target=start_stale_rebuild)
        thread.start()
        assert started.wait(timeout=1)
        assert thread.is_alive()
        store.update_session_group("private", is_sensitive=True)

    thread.join(timeout=1)
    assert errors == ["Select at least one group before building the vector index"]
    assert service.index_status(sync=False)["status"] == "empty"


def test_failed_rebuild_preserves_previous_generation(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "stable papaya evidence", "reply")
    service = SearchService(store)
    config = SearchConfig(
        enabled=True,
        included_group_ids=("uncategorized",),
        chunk_size=64,
        chunk_overlap=8,
        embedding_dimensions=2,
    )
    service.embed_texts = lambda api_key, texts, config, **kwargs: [[1.0, 0.0] for _ in texts]
    first = service.rebuild_index("test-key", config)
    generation = first["active_generation"]

    store.save_exchange("public-session", "test", "new failing evidence", "reply")

    def fail_embed(api_key, texts, config, **kwargs):
        raise RuntimeError("provider unavailable")

    service.embed_texts = fail_embed
    with pytest.raises(RuntimeError, match="provider unavailable"):
        service.rebuild_index("test-key", config)

    status = service.index_status()
    assert status["active_generation"] == generation
    assert status["status"] == "failed"


def test_index_configuration_changes_mark_generation_stale(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "stable guava evidence", "reply")
    service = SearchService(store)
    config = SearchConfig(
        enabled=True,
        included_group_ids=("uncategorized",),
        chunk_size=64,
        chunk_overlap=8,
        embedding_dimensions=2,
    )
    service.embed_texts = lambda api_key, texts, config, **kwargs: [[1.0, 0.0] for _ in texts]
    service.set_config(config)
    assert service.rebuild_index("test-key", config)["needs_rebuild"] is False

    changed = SearchConfig.from_dict({**config.to_dict(), "chunk_size": 80})
    service.set_config(changed)

    assert service.index_status()["needs_rebuild"] is True
    # Same embedding model: the old vectors stay searchable until the rebuild lands.
    assert service.hybrid_search("guava", openai_api_key="test-key", config=changed)["results"]

    other_model = SearchConfig.from_dict({**config.to_dict(), "embedding_model": "text-embedding-3-large"})
    service.set_config(other_model)
    with pytest.raises(ValueError, match="another model"):
        service.hybrid_search("guava", openai_api_key="test-key", config=other_model)
    fallback = service.search("guava", openai_api_key="test-key", config=other_model)
    assert fallback["engine"]["semantic"] is False
    assert "another model" in fallback["engine"]["semantic_note"]
    assert fallback["results"][0]["passage"]


def test_rebuild_embeds_only_new_or_changed_passages(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "first fig note", "reply")
    service = SearchService(store)
    config = SearchConfig(
        enabled=True, included_group_ids=("uncategorized",), chunk_size=64, chunk_overlap=8,
        embedding_dimensions=2,
    )
    sent: list[str] = []

    def fake_embed(api_key, texts, config, **kwargs):
        sent.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    service.embed_texts = fake_embed
    first = service.rebuild_index("test-key", config)
    assert first["embedded_count"] == len(sent) == 1
    assert sent[0].startswith("Public board\n\nUser:")

    sent.clear()
    store.save_exchange("public-session", "test", "second fig note", "reply")
    second = service.rebuild_index("test-key", config)
    assert len(sent) == 1 and "second fig note" in sent[0]
    assert second["reused_count"] == 1
    assert second["chunk_count"] == 2
    assert service.estimate_index(config)["update_chunk_count"] == 0


def test_rerank_reads_full_passages_with_titles(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "plum " + "context " * 50, "reply")
    service = SearchService(store)
    config = SearchConfig(
        enabled=True, included_group_ids=("uncategorized",), cohere_rerank_enabled=True,
        chunk_size=64, chunk_overlap=8, embedding_dimensions=2,
    )
    service.embed_texts = lambda api_key, texts, config, **kwargs: [[1.0, 0.0] for _ in texts]
    seen: list[str] = []

    def fake_rerank(api_key, query, documents, config, **kwargs):
        seen.extend(documents)
        return [(index, 0.9) for index in range(len(documents))]

    service.rerank = fake_rerank
    service.rebuild_index("test-key", config)
    result = service.search("plum", openai_api_key="k", cohere_api_key="c", config=config)
    assert result["engine"] == {"semantic": True, "rerank": True, "match": "all", "semantic_note": None}
    assert seen[0].startswith("Public board\n\n")
    assert seen[0].count("context") > 30
    assert result["results"][0]["found_by"] == ["bm25", "semantic"]


def test_deleting_index_suppresses_automatic_recreation(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "stable melon evidence", "reply")
    service = SearchService(store)
    config = SearchConfig(
        enabled=True,
        included_group_ids=("uncategorized",),
        chunk_size=64,
        chunk_overlap=8,
        embedding_dimensions=2,
    )
    service.embed_texts = lambda api_key, texts, config, **kwargs: [[1.0, 0.0] for _ in texts]
    service.set_config(config)
    service.rebuild_index("test-key", config)

    deleted = service.delete_vector_index()
    checked = service.maybe_start_rebuild("test-key")

    assert deleted["auto_rebuild_suppressed"] is True
    assert checked["status"] == "empty"
    assert checked["active_generation"] is None


def test_cancelled_queued_build_never_calls_provider(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "stable quince evidence", "reply")
    service = SearchService(store)
    config = SearchConfig(enabled=True, included_group_ids=("uncategorized",))
    service.set_config(config)

    class DeferredThread:
        def __init__(self, *, target, **kwargs):
            self.target = target

        def start(self):
            return None

    monkeypatch.setattr("app.search.threading.Thread", DeferredThread)
    service.start_rebuild("test-key", config)
    cancelled = service.cancel_rebuild()
    assert cancelled["cancel_requested"] is True
    assert cancelled["auto_rebuild_suppressed"] is True
    service.embed_texts = lambda *args, **kwargs: pytest.fail("provider should not be called")

    status = service.rebuild_index("test-key", config, queued_build=True)

    assert status["status"] == "empty"
    assert status["cancel_requested"] is False


def test_hybrid_search_keeps_unapproved_bm25_results_in_local_lane(tmp_path):
    store = make_store(tmp_path)
    store.update_session_group("private", is_sensitive=True)
    store.save_exchange("public-session", "test", "shared lychee evidence", "public reply")
    store.save_exchange("private-session", "test", "private lychee evidence", "private reply")
    store.save_session_file(
        "private-session", "secret.md", "sensitive lychee session file", mime_type="text/markdown"
    )
    store.save_group_file(
        "private", "shared-secret.md", "sensitive lychee group file", mime_type="text/markdown"
    )
    service = SearchService(store)
    config = SearchConfig(
        enabled=True,
        included_group_ids=("uncategorized", "private"),
        cohere_rerank_enabled=True,
        chunk_size=64,
        chunk_overlap=8,
        embedding_dimensions=2,
    )
    service.embed_texts = lambda api_key, texts, config, **kwargs: [[1.0, 0.0] for _ in texts]
    reranked_documents: list[str] = []

    def fake_rerank(api_key, query, documents, config, **kwargs):
        reranked_documents.extend(documents)
        return [(index, 1.0) for index in range(len(documents))]

    service.rerank = fake_rerank
    service.rebuild_index("test-key", config)

    result = service.hybrid_search(
        "lychee",
        openai_api_key="test-key",
        cohere_api_key="cohere-key",
        config=config,
    )

    assert {item["group_id"] for item in result["results"]} == {"uncategorized"}
    assert {item["group_id"] for item in result["local_only_results"]} == {"private"}
    assert result["local_only_results"][0]["pipeline"] == ["BM25", "Local only"]
    assert all("private" not in document for document in reranked_documents)
    assert all("sensitive" not in document for document in reranked_documents)


def test_scheduled_updates_wait_for_their_time_and_the_master_switch(tmp_path):
    store = make_store(tmp_path)
    store.save_exchange("public-session", "test", "first date note", "reply")
    service = SearchService(store)
    config = SearchConfig(
        enabled=True, included_group_ids=("uncategorized",), chunk_size=64, chunk_overlap=8,
        embedding_dimensions=2, rebuild_message_threshold=1,
    )
    service.embed_texts = lambda api_key, texts, config, **kwargs: [[1.0, 0.0] for _ in texts]
    service.set_config(config)
    started: list[str] = []
    service.start_rebuild = lambda api_key, config=None: started.append("run") or service.index_status(sync=False)

    # The first index is built at once, even on a schedule, but never while paused.
    service.set_schedule({"mode": "daily", "time": "03:00"}, now=1_000)
    service.maybe_start_rebuild("k", paused=True)
    assert started == []
    service.maybe_start_rebuild("k")
    assert started == ["run"]

    service.rebuild_index("k", config)
    store.save_exchange("public-session", "test", "second date note", "reply")
    started.clear()
    service.set_schedule({"time": "03:00"})  # counts from now: next run is the coming 03:00
    service.maybe_start_rebuild("k")
    assert started == []

    service.set_schedule({"mode": "interval", "interval_hours": 3}, now=1_000)  # long overdue
    service.maybe_start_rebuild("k")
    assert started == ["run"]
    assert service.get_schedule()["last_run_at"] is not None
    started.clear()

    service.set_schedule({"mode": "messages"})
    service.maybe_start_rebuild("k")
    assert started == ["run"]


def test_search_schedule_validation():
    from app.search import default_search_schedule, validate_search_schedule

    current = default_search_schedule()
    assert validate_search_schedule({"mode": "interval", "interval_hours": 12}, current, now=5)["mode"] == "interval"
    assert validate_search_schedule({"mode": "messages"}, current, now=5)["anchor_at"] == 5
    with pytest.raises(ValueError):
        validate_search_schedule({"mode": "hourly"}, current, now=5)
    with pytest.raises(ValueError):
        validate_search_schedule({"enabled": False}, current, now=5)


def test_mask_keeps_local_text_but_only_sends_question_to_search_providers(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    exchange = store.save_exchange("public-session", "test", "question plum", "hiddenfruit " * 200)
    service = SearchService(store)
    config = SearchConfig(
        enabled=True, included_group_ids=("uncategorized",), cohere_rerank_enabled=True,
        chunk_size=64, chunk_overlap=8, embedding_dimensions=2,
    )
    sent = []

    def post(url, *, headers, json, timeout):
        import httpx

        if url.endswith("/embeddings"):
            sent.extend(json["input"])
            data = {"data": [{"index": i, "embedding": [1.0, 0.0]} for i in range(len(json["input"]))]}
        else:
            assert url.endswith("/rerank")
            sent.extend(json["documents"])
            data = {"results": [{"index": 0, "relevance_score": 1.0}]}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr("app.search.httpx.post", post)
    service.rebuild_index("k", config)
    assert any("hiddenfruit" in text for text in sent)
    sent.clear()
    store.mask_exchange_response(exchange.exchange_id)
    with service._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM search_vector_chunks").fetchone()[0] == 0
    assert service.index_status()["dirty_document_count"] == 1
    assert service.estimate_index(config)["chunk_count"] == 1
    service.rebuild_index("k", config)
    assert sent == ["Public board\n\nUser:\nquestion plum"]
    result = service.search("plum", openai_api_key="k", cohere_api_key="c", config=config)
    assert result["engine"]["rerank"]
    assert sent[-1] == "Public board\n\nUser:\nquestion plum"
    assert all("hiddenfruit" not in text for text in sent)
    assert "hiddenfruit" in service.basic_search("hiddenfruit")[0]["snippet"]
    store.unmask_exchange_response(exchange.exchange_id)
    assert service.index_status()["dirty_document_count"] == 1
    service.rebuild_index("k", config)
    assert any("hiddenfruit" in text for text in sent)


def test_mask_while_embedding_does_not_restore_stale_vectors(tmp_path):
    store = make_store(tmp_path)
    exchange = store.save_exchange("public-session", "test", "question", "secret " * 5000)
    service = SearchService(store)
    config = SearchConfig(enabled=True, included_group_ids=("uncategorized",),
                          chunk_size=64, chunk_overlap=8, embedding_dimensions=2)
    calls = []

    def embed(api_key, texts, config, **kwargs):
        calls.append(texts)
        store.mask_exchange_response(exchange.exchange_id)
        return [[1.0, 0.0] for _ in texts]

    service.embed_texts = embed
    result = service.rebuild_index("k", config)
    assert len(calls) == 1
    assert "visibility changed" in result["last_error"]
    assert result["dirty_document_count"] == 1
    with service._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM search_vector_chunks").fetchone()[0] == 0


def test_mask_during_provider_backoff_stops_retry(tmp_path, monkeypatch):
    import httpx

    store = make_store(tmp_path)
    exchange = store.save_exchange("public-session", "test", "question", "secret")
    service = SearchService(store)
    config = SearchConfig(enabled=True, included_group_ids=("uncategorized",))
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        return httpx.Response(429)

    monkeypatch.setattr("app.search.httpx.post", post)
    monkeypatch.setattr("app.search.time.sleep", lambda _: store.mask_exchange_response(exchange.exchange_id))
    result = service.rebuild_index("k", config)
    assert len(calls) == 1
    assert "visibility changed" in result["last_error"]


def test_mask_after_vector_selection_protects_reranking(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    exchange = store.save_exchange("public-session", "test", "question", "secret")
    service = SearchService(store)
    service.sync_documents()
    config = SearchConfig(enabled=True, included_group_ids=("uncategorized",), cohere_rerank_enabled=True)
    sent = []

    def candidates(*args):
        store.mask_exchange_response(exchange.exchange_id)
        return [{"document_key": f"exchange:{exchange.exchange_id}",
                 "vector_passage": "secret", "vector_score": 0.9}]

    def rerank(api_key, query, documents, config, **kwargs):
        sent.extend(documents)
        return [(0, 0.9)]

    monkeypatch.setattr(service, "_vector_candidates", candidates)
    monkeypatch.setattr(service, "rerank", rerank)
    service.hybrid_search("unrelated", openai_api_key="k", cohere_api_key="c", config=config)
    assert sent == ["Public board\n\nUser:\nquestion"]


def test_upgrade_purges_legacy_masked_vectors_even_when_rebuild_suppressed(tmp_path):
    store = make_store(tmp_path)
    exchange = store.save_exchange("public-session", "test", "question", "secret")
    service = SearchService(store)
    config = SearchConfig(enabled=True, included_group_ids=("uncategorized",), embedding_dimensions=2)
    service.embed_texts = lambda api_key, texts, config, **kwargs: [[1.0, 0.0] for _ in texts]
    service.rebuild_index("k", config)
    with service._connect() as conn:
        conn.execute("DROP TRIGGER search_exchange_visibility")
        conn.execute("ALTER TABLE search_source_revision DROP COLUMN mask_revision")
        conn.execute("UPDATE search_index_state SET auto_rebuild_suppressed=1")
    store.mask_exchange_response(exchange.exchange_id)
    mark_as_version_2(store.db_path)
    upgraded = SearchService(Store(store.db_path))
    with upgraded._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM search_vector_chunks").fetchone()[0] == 0
    assert upgraded.index_status()["auto_rebuild_suppressed"]
    assert upgraded.index_status()["dirty_document_count"] == 1
