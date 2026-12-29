"""Tests for Cohere query-embedding & rerank caches, 429 backoff, and latency fairness."""
import pytest
from langchain_core.documents import Document

import rag_eval
import rag_pipeline as rp
from rag_eval import CachedEmbeddings, CachedReranker, PipelineConfig, QuotaReached


class TooManyRequestsError(Exception):
    status_code = 429


def test_cached_embeddings_reuses_disk_cache_across_restarts(tmp_path):
    calls = []

    class FakeEmb:
        def embed_documents(self, texts):
            return [[1.0, 0.0] for _ in texts]

        def embed_query(self, text):
            calls.append(text)
            return [float(len(text)), 1.0]

    path = tmp_path / "embed_cache.json"
    c1 = CachedEmbeddings(FakeEmb(), path=path, model="embed-v5.0-pro", pause=0.0)
    assert c1.embed_query("budget?") == [7.0, 1.0]
    assert c1.embed_query("budget?") == [7.0, 1.0]
    assert calls == ["budget?"] and c1.new_calls == 1 and c1.hits == 1

    # New instance reads from disk with 0 API calls.
    c2 = CachedEmbeddings(FakeEmb(), path=path, model="embed-v5.0-pro", pause=0.0)
    assert c2.embed_query("budget?") == [7.0, 1.0]
    assert len(calls) == 1 and c2.hits == 1

    # Different model invalidates key cleanly.
    c3 = CachedEmbeddings(FakeEmb(), path=path, model="embed-v6.0", pause=0.0)
    assert c3.embed_query("budget?") == [7.0, 1.0]
    assert len(calls) == 2


def test_cached_reranker_preserves_order_and_scores(tmp_path):
    calls = []

    class FakeReranker:
        def __init__(self, top_n):
            self.top_n = top_n

        def compress_documents(self, documents, query, callbacks=None):
            calls.append((query, self.top_n, [d.metadata["doc_id"] for d in documents]))
            out = []
            for idx, doc in enumerate(reversed(documents)):
                copy = Document(page_content=doc.page_content, metadata=dict(doc.metadata))
                copy.metadata["relevance_score"] = round(0.9 - idx * 0.1, 2)
                out.append(copy)
            return out[: self.top_n]

    docs = [
        Document(page_content="doc A text", metadata={"doc_id": "a"}),
        Document(page_content="doc B text", metadata={"doc_id": "b"}),
        Document(page_content="doc C text", metadata={"doc_id": "c"}),
    ]
    path = tmp_path / "rerank_cache.json"
    r1 = CachedReranker(lambda top_n: FakeReranker(top_n), path=path, pause=0.0).for_top_n(2)
    res1 = r1.compress_documents(docs, "query 1")
    assert [d.metadata["doc_id"] for d in res1] == ["c", "b"]
    assert res1[0].metadata["relevance_score"] == 0.9

    r2 = CachedReranker(lambda top_n: FakeReranker(top_n), path=path, pause=0.0).for_top_n(2)
    res2 = r2.compress_documents(docs, "query 1")
    assert [d.metadata["doc_id"] for d in res2] == ["c", "b"]
    assert res2[0].metadata["relevance_score"] == 0.9
    assert len(calls) == 1 and r2.hits == 1


def test_cohere_cache_retries_429_and_raises_quota_reached_on_exhaustion(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr(rag_eval.time, "sleep", lambda s: sleeps.append(s))

    attempts = {"n": 0}

    class FlakyEmb:
        def embed_documents(self, texts):
            return []

        def embed_query(self, text):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise TooManyRequestsError("429 Too Many Requests")
            return [0.5, 0.5]

    cache = CachedEmbeddings(FlakyEmb(), path=tmp_path / "e.json", pause=0.0, max_retries=3)
    assert cache.embed_query("retry me") == [0.5, 0.5]
    assert attempts["n"] == 3 and sleeps == [2.0, 4.0]
    assert cache.slept == pytest.approx(6.0)

    class Always429:
        def embed_documents(self, texts):
            return []

        def embed_query(self, text):
            raise TooManyRequestsError("429 Too Many Requests")

    failing = CachedEmbeddings(Always429(), path=tmp_path / "e2.json", pause=0.0, max_retries=1)
    with pytest.raises(QuotaReached):
        failing.embed_query("boom")


def test_evaluate_warms_embed_cache_once_across_all_configs(tmp_path, monkeypatch):
    embed_calls = []

    class TrackingEmb:
        def embed_documents(self, texts):
            return [[1.0, 0.0] for _ in texts]

        def embed_query(self, text):
            embed_calls.append(text)
            return [1.0, 0.0]

    gt = {
        "teams": {"finance": ["ben"]},
        "users": {"ben": {"name": "Ben", "email": "ben@company.com", "title": "FM"}},
        "documents": [{"doc_id": "holiday_policy", "file": "holiday_policy.md", "viewers": ["public"]}],
    }
    cases = [
        {"id": "q1", "category": "allowed", "user": "ben", "question": "How many holidays?",
         "relevant_docs": ["holiday_policy"], "facts": [{"any": ["12"], "source_doc": "holiday_policy"}]},
        {"id": "q2", "category": "allowed", "user": "ben", "question": "How many holidays?",
         "relevant_docs": ["holiday_policy"], "facts": [{"any": ["12"], "source_doc": "holiday_policy"}]},
    ]

    # Fake Chroma vector store using rp.get_embeddings().embed_query
    class FakeStore:
        _embedding_function = None

        def similarity_search(self, query, k=3, filter=None):
            (self._embedding_function or rp.get_embeddings()).embed_query(query)
            return [Document(page_content="Acme has 12 holidays.", metadata={"doc_id": "holiday_policy"})]

    fake_vs = FakeStore()
    monkeypatch.setattr(rp, "get_vector_store", lambda: fake_vs)
    monkeypatch.setattr(rp, "check_document_access", lambda u, ids, p="view": set(ids))
    monkeypatch.setattr(rp, "list_accessible_documents", lambda u, p="view": ["holiday_policy"])

    embed_cache = CachedEmbeddings(TrackingEmb(), path=tmp_path / "warm.json", pause=0.0)
    configs = [PipelineConfig(authz_mode="none"), PipelineConfig(authz_mode="spicedb", filter_stage="pre")]
    results = rag_eval.evaluate(configs, cases, retrieval_only=True, ground_truth=gt, repeat=3, embed_cache=embed_cache)

    # 1 unique question across 2 configs x 3 repeats = 1 actual embed call!
    assert embed_calls == ["How many holidays?"]
    assert embed_cache.new_calls == 1
    assert len(results) == 2


def test_score_ragas_items_uses_sequential_run_config_and_fails_fast(monkeypatch):
    import types
    captured = {}

    class FakeDF:
        def __contains__(self, col):
            return col in ("faithfulness", "answer_relevancy")

        def __getitem__(self, col):
            class Series:
                def dropna(self):
                    return self

                def mean(self):
                    return 0.9
            return Series()

    class FakeResult:
        def to_pandas(self):
            return FakeDF()

    def fake_ragas_eval(dataset, metrics, llm, embeddings, run_config, raise_exceptions, show_progress):
        captured["max_workers"] = run_config.max_workers
        captured["max_retries"] = run_config.max_retries
        captured["raise_exceptions"] = raise_exceptions
        captured["bypass_n"] = llm.bypass_n
        captured["llm_n"] = llm.langchain_llm.n
        captured["strictness"] = next(m.strictness for m in metrics if hasattr(m, "strictness"))
        return FakeResult()

    fake_ragas = types.ModuleType("ragas")
    fake_ragas.RunConfig = __import__("ragas").RunConfig
    fake_ragas.evaluate = fake_ragas_eval
    monkeypatch.setitem(__import__("sys").modules, "ragas", fake_ragas)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setattr(rp, "get_embeddings", lambda: types.SimpleNamespace(
        embed_documents=lambda x: [[0.1]], embed_query=lambda x: [0.1]
    ))

    res = rag_eval.score_ragas_items([{"question": "q", "answer": "a", "contexts": ["c"]}])
    assert res["available"] is True
    assert captured["max_workers"] == 1
    assert captured["max_retries"] == 1
    assert captured["raise_exceptions"] is True
    assert captured["bypass_n"] is True
    assert captured["llm_n"] == 1
    assert captured["strictness"] == 1
