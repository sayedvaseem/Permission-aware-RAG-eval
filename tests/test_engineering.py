"""Engineering tests: Cohere timeouts/retries, pre-filter scaling, Docling PDF path,
incremental updates, login rate limiting, token revocation, and token usage logging."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

import auth
import benchmark_scaling
import rag_pipeline as rp
from tests.conftest import HashingEmbeddings


MINIMAL_PDF = b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj
4 0 obj << /Length 59 >> stream
BT /F1 12 Tf 72 720 Td (Acme Security Policy PDF Test) Tj ET
endstream endobj
5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj
xref
0 6
0000000000 65535 f 
0000000009 00000 n 
0000000058 00000 n 
0000000115 00000 n 
0000000241 00000 n 
0000000351 00000 n 
trailer << /Size 6 /Root 1 0 R >>
startxref
419
%%EOF
"""


# ------------------------------------------- 1. Cohere timeout & retry -----------

def test_cohere_embeddings_and_reranker_configure_timeout_and_retry(monkeypatch):
    captured_emb = {}
    captured_rerank = {}

    class FakeCohereEmbeddings:
        def __init__(self, **kwargs):
            captured_emb.update(kwargs)

    class FakeClientV2:
        def __init__(self, api_key, **kwargs):
            captured_rerank["api_key"] = api_key
            captured_rerank.update(kwargs)

    class FakeCohereRerank:
        def __init__(self, **kwargs):
            captured_rerank["rerank_kwargs"] = kwargs

    import cohere
    import langchain_cohere
    monkeypatch.setenv("COHERE_API_KEY", "test-cohere-key")
    monkeypatch.setattr(rp, "EMBEDDING_PROVIDER", "cohere")
    monkeypatch.setattr(rp, "RERANK_PROVIDER", "cohere")
    monkeypatch.setattr(rp, "CohereEmbeddings", FakeCohereEmbeddings)
    monkeypatch.setattr(cohere, "ClientV2", FakeClientV2)
    monkeypatch.setattr(langchain_cohere, "CohereRerank", FakeCohereRerank)

    getattr(rp, "original_get_embeddings", rp.get_embeddings)()
    assert captured_emb["model"] == rp.COHERE_EMBEDDING_MODEL
    assert captured_emb["request_timeout"] == rp.COHERE_TIMEOUT_SECONDS > 0
    assert captured_emb["max_retries"] == rp.COHERE_MAX_RETRIES >= 1

    getattr(rp, "original_get_reranker", rp.get_reranker)(top_n=3)
    assert captured_rerank["timeout"] == rp.COHERE_TIMEOUT_SECONDS > 0
    assert captured_rerank["rerank_kwargs"]["model"] == rp.COHERE_RERANK_MODEL
    assert captured_rerank["rerank_kwargs"]["top_n"] == 3


def test_local_granite_embeddings_and_cross_encoder_reranker_defaults(monkeypatch):
    import langchain_huggingface
    import sentence_transformers

    captured = {}

    class FakeHFEmbeddings:
        def __init__(self, **kwargs):
            captured["hf"] = kwargs

    class FakeCrossEncoder:
        def __init__(self, model_name):
            captured["rerank_model"] = model_name

        def predict(self, pairs, show_progress_bar=False):
            return [0.2 if "distractor" in doc else 0.95 for _, doc in pairs]

    monkeypatch.setattr(rp, "EMBEDDING_PROVIDER", "huggingface")
    monkeypatch.setattr(rp, "RERANK_PROVIDER", "local")
    monkeypatch.setattr(rp, "_local_embeddings", None)
    monkeypatch.setattr(rp, "_local_cross_encoder", None)
    monkeypatch.setattr(langchain_huggingface, "HuggingFaceEmbeddings", FakeHFEmbeddings)
    monkeypatch.setattr(sentence_transformers, "CrossEncoder", FakeCrossEncoder)

    emb = getattr(rp, "original_get_embeddings", rp.get_embeddings)()
    assert captured["hf"]["model_name"] == "ibm-granite/granite-embedding-english-r2"
    assert captured["hf"]["encode_kwargs"] == {"normalize_embeddings": True}
    # Subsequent call returns cached singleton.
    assert getattr(rp, "original_get_embeddings", rp.get_embeddings)() is emb

    reranker = getattr(rp, "original_get_reranker", rp.get_reranker)(top_n=1)
    assert captured["rerank_model"] == "cross-encoder/ms-marco-MiniLM-L-6-v2"
    docs = [
        Document(page_content="unrelated distractor", metadata={"doc_id": "d1"}),
        Document(page_content="exact budget match", metadata={"doc_id": "d2"}),
    ]
    ranked = reranker.compress_documents(docs, "budget")
    assert [d.metadata["doc_id"] for d in ranked] == ["d2"]
    assert ranked[0].metadata["relevance_score"] == pytest.approx(0.95)


# ------------------------------------------- 2. Pre-filter scaling (100+ docs) ---

def test_prefilter_scales_past_100_documents():
    rows = benchmark_scaling.run_benchmark([10, 100, 300], repeat=2)
    assert [r["allowed_docs"] for r in rows] == [10, 100, 300]
    for row in rows:
        assert row["dense_p50_ms"] < 500
        assert row["hybrid_p50_ms"] < 500


# ------------------------------------------- 3. Docling PDF path ----------------

def test_load_pdf_extracts_markdown_and_flows_through_permissions(tmp_path, monkeypatch):
    pdf_path = tmp_path / "holiday_policy.pdf"
    pdf_path.write_bytes(MINIMAL_PDF)

    class FakeDoclingLoader:
        def __init__(self, file_path, export_type):
            self.file_path = file_path
            self.export_type = export_type

        def load(self):
            return [Document(page_content="# Holiday Policy\n\nAcme observes 12 holidays.", metadata={})]

    monkeypatch.setattr(rp, "DoclingLoader", FakeDoclingLoader)
    loaded = rp.load_pdf(pdf_path)
    assert len(loaded) == 1
    assert loaded[0].metadata["doc_id"] == "holiday_policy"
    assert loaded[0].metadata["file_type"] == "pdf"
    assert loaded[0].metadata["allowed_users"] == "*"

    # Verify the PDF chunks flow cleanly into split_documents -> Chroma -> secured metadata filter.
    monkeypatch.setattr(rp, "CHROMA_DIR", tmp_path / "chroma_pdf")
    monkeypatch.setattr(rp, "COLLECTION_NAME", "pdf_test")
    monkeypatch.setattr(rp, "get_embeddings", lambda: HashingEmbeddings())
    monkeypatch.setattr(rp, "_vector_store", None)
    chunks = rp.split_documents(loaded)
    vs = rp.create_vector_store(chunks, reset_collection=True)
    assert vs._collection.count() == 1
    assert "holiday_policy" in rp._metadata_allowed_docs(vs, "chen")


def test_load_pdf_falls_back_to_pypdf_and_reports_when_both_missing(tmp_path, monkeypatch):
    import sys
    pdf_path = tmp_path / "holiday_policy.pdf"
    pdf_path.write_bytes(MINIMAL_PDF)

    class MissingBackendLoader:
        def __init__(self, file_path, export_type):
            pass

        def load(self):
            raise ImportError("No module named 'docling_parse'")

    monkeypatch.setattr(rp, "DoclingLoader", MissingBackendLoader)

    # With pypdf installed, fallback extracts the PDF text cleanly.
    loaded = rp.load_pdf(pdf_path)
    assert len(loaded) == 1
    assert "Acme Security Policy PDF Test" in loaded[0].page_content

    # If pypdf is also missing, a clear RuntimeError is raised.
    monkeypatch.setitem(sys.modules, "pypdf", None)
    with pytest.raises(RuntimeError, match="docling-slim\\[format-pdf-docling\\]"):
        rp.load_pdf(pdf_path)


# ------------------------------------------- 4. Incremental upsert / deletion ----

def test_incremental_upsert_and_remove_document(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "CHROMA_DIR", tmp_path / "chroma_inc")
    monkeypatch.setattr(rp, "COLLECTION_NAME", "inc_test")
    monkeypatch.setattr(rp, "get_embeddings", lambda: HashingEmbeddings())
    monkeypatch.setattr(rp, "_vector_store", None)
    monkeypatch.setattr(rp, "_keyword_index", None)

    doc_a = tmp_path / "holiday_policy.md"
    doc_b = tmp_path / "api_roadmap.md"
    doc_a.write_text("Holiday policy v1: 12 days.", encoding="utf-8")
    doc_b.write_text("API roadmap v2 beta.", encoding="utf-8")

    rp.create_vector_store(rp.split_documents(rp.load_documents(tmp_path)), reset_collection=True)
    assert rp.get_vector_store()._collection.count() == 2

    # Update doc_a in-place without rebuilding doc_b.
    doc_a.write_text("Holiday policy v2: 14 days.", encoding="utf-8")
    rp.upsert_document(doc_a)
    stored = rp.get_vector_store().get(where={"doc_id": "holiday_policy"})
    assert len(stored["ids"]) == 1 and "14 days" in stored["documents"][0]

    # Remove doc_a cleanly.
    removed = rp.remove_document("holiday_policy")
    assert removed == 1
    assert rp.get_vector_store()._collection.count() == 1


# ------------------------------------------- 5. Login hardening & token usage ----

def test_login_rate_limit_and_token_revocation(monkeypatch):
    auth.reset_auth_state()
    monkeypatch.setattr(auth, "LOGIN_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(auth, "LOGIN_WINDOW_SECONDS", 60)

    import api
    client = TestClient(api.app)
    try:
        r1 = client.post("/login", json={"email": "chen@company.com", "password": "wrong"})
        r2 = client.post("/login", json={"email": "chen@company.com", "password": "wrong"})
        r3 = client.post("/login", json={"email": "chen@company.com", "password": "wrong"})
        assert r1.status_code == 401 and r2.status_code == 401
        assert r3.status_code == 429

        # Different user still has their own bucket, can log in, and can revoke token via /logout.
        auth.reset_auth_state()
        ok = client.post("/login", json={"email": "ben@company.com", "password": auth._demo_password()})
        assert ok.status_code == 200
        headers = {"Authorization": f"Bearer {ok.json()['access_token']}"}
        assert client.get("/me", headers=headers).status_code == 200
        assert client.post("/logout", headers=headers).status_code == 200
        assert client.get("/me", headers=headers).status_code == 401
    finally:
        auth.reset_auth_state()


def test_token_usage_recorded_from_groq_response(monkeypatch):
    fake_resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Budget is 1.8M."), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=18, total_tokens=138),
    )
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: fake_resp))
    )
    monkeypatch.setattr(rp, "get_llm_client", lambda: fake_client)
    monkeypatch.delenv("GROQ_FALLBACK_MODEL", raising=False)

    answer = getattr(rp, "original_generate_answer", rp.generate_answer)("ctx", "q")
    assert answer == "Budget is 1.8M."
    assert rp.get_last_llm_usage() == {"prompt_tokens": 120, "completion_tokens": 18, "total_tokens": 138}


def test_spicedb_clients_stay_synchronous_inside_async_event_loop(monkeypatch):
    import asyncio
    from authzed.api.v1 import SyncClient
    import spicedb_setup

    monkeypatch.setenv("SPICEDB_TOKEN", "devkey")
    monkeypatch.setattr(rp, "_spicedb_client", None)

    async def check():
        return spicedb_setup.get_client(), rp.get_spicedb_client()

    c1, c2 = asyncio.run(check())
    assert isinstance(c1, SyncClient)
    assert isinstance(c2, SyncClient)
    rp._spicedb_client = None
