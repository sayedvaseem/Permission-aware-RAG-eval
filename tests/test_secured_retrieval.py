<<<<<<< HEAD
"""Tests for the SpiceDB-secured pipeline. Shared setup lives in conftest.py."""
import pytest

import spicedb_setup  # noqa: F401  (loaded by conftest)
=======
"""Tests for the SpiceDB-secured pipeline.

Real: SpiceDB (must be running on SPICEDB_ENDPOINT) and Chroma.
Faked: Cohere embeddings (offline hashing embedder) and the Gemini answer.
The fake embedder is NOT semantic, so these tests prove permissions and plumbing,
not retrieval quality.
"""
import hashlib
import math
import os
import re
import sys
from unittest.mock import MagicMock

import pytest
from langchain_core.embeddings import Embeddings

# The pipeline reads these at import time, so set them first.
os.environ.setdefault("DOCUMENTS_DIR", "documents")
os.environ.setdefault("SPICEDB_TOKEN", "devkey")
os.environ.setdefault("RAG_TOP_K", "3")

# Heavy or paid packages are replaced by stand-ins when not installed.
for name in ["langchain_docling", "langchain_docling.loader", "langchain_cohere",
             "langchain_google_genai"]:
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = MagicMock()

import spicedb_setup  # noqa: E402


class HashingEmbeddings(Embeddings):
    dim = 256

    def _vec(self, text):
        v = [0.0] * self.dim
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0 if (h >> 64) % 2 == 0 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)

>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

QUESTIONS = [
    "What is the salary band for level 5?",
    "What is the Q3 platform team budget?",
    "Show the performance review and promotion recommendation",
    "What are the vendor contract liability and termination terms?",
    "What caused the outage and what are the action items?",
    "What is the sales pipeline win rate?",
    "What is the holiday policy?",
    "When does the v2 API beta open?",
]


<<<<<<< HEAD
=======
@pytest.fixture(scope="module")
def rp(tmp_path_factory):
    os.environ["CHROMA_DIR"] = str(tmp_path_factory.mktemp("chroma"))
    try:
        client = spicedb_setup.get_client()
        ground_truth = spicedb_setup.load_ground_truth()
        spicedb_setup.write_schema(client)
        spicedb_setup.reset_relationships(client)
        spicedb_setup.write_relationships(client, ground_truth)
    except Exception as exc:  # SpiceDB not running
        pytest.skip(f"SpiceDB not reachable: {exc}")

    import rag_pipeline
    rag_pipeline.get_embeddings = lambda: HashingEmbeddings()
    rag_pipeline.generate_answer = lambda context, question: context  # echo the context
    rag_pipeline._vector_store = None
    rag_pipeline.ingest_documents()
    return rag_pipeline


@pytest.fixture(scope="module")
def expected():
    return spicedb_setup.expected_access(spicedb_setup.load_ground_truth())


>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
def context_ids(result):
    return set(result["context_doc_ids"])


def test_ingested_documents_match_ground_truth(rp):
    stored = {m["doc_id"] for m in rp.get_vector_store().get()["metadatas"]}
    known = {d["doc_id"] for d in spicedb_setup.load_ground_truth()["documents"]}
    assert stored == known


def test_unsecured_baseline_leaks(rp, expected):
    result = rp.query_rag("What is the salary band for level 5?", "chen", return_details=True)
    assert "salary_bands" in context_ids(result)
    assert "salary_bands" not in expected["chen"]


@pytest.mark.parametrize("stage,fetch_k", [("post", None), ("post", 11), ("pre", None)])
def test_secured_never_gives_restricted_docs_to_the_llm(rp, expected, stage, fetch_k):
    for user in expected:
        for question in QUESTIONS:
            result = rp.query_rag_secured(question, user, filter_stage=stage,
                                          fetch_k=fetch_k, return_details=True)
            leaked = context_ids(result) - expected[user]
            assert not leaked, (user, question, stage, leaked)


def test_pre_filter_fills_all_slots_when_enough_documents_are_allowed(rp, expected):
    assert len(expected["chen"]) >= rp.TOP_K
    for question in QUESTIONS:
        result = rp.query_rag_secured(question, "chen", filter_stage="pre", return_details=True)
        assert len(result["context_doc_ids"]) == rp.TOP_K


def test_post_filter_with_small_k_misses_documents_that_pre_filter_finds(rp, expected):
    """The problem in the original design: restricted documents use up the top-k slots."""
    misses = 0
    for user in expected:
        for question in QUESTIONS:
            post = rp.query_rag_secured(question, user, "post", return_details=True)
            pre = rp.query_rag_secured(question, user, "pre", return_details=True)
            if len(post["context_doc_ids"]) < len(pre["context_doc_ids"]):
                misses += 1
    assert misses > 0


def test_larger_fetch_k_closes_the_gap(rp, expected):
<<<<<<< HEAD
    total_chunks = rp.get_vector_store()._collection.count()
    for user in expected:
        for question in QUESTIONS:
            wide = rp.query_rag_secured(question, user, "post", fetch_k=total_chunks, return_details=True)
=======
    for user in expected:
        for question in QUESTIONS:
            wide = rp.query_rag_secured(question, user, "post", fetch_k=11, return_details=True)
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
            pre = rp.query_rag_secured(question, user, "pre", return_details=True)
            assert len(wide["context_doc_ids"]) == len(pre["context_doc_ids"])


def test_unknown_user_only_sees_public_documents(rp):
<<<<<<< HEAD
    public_docs = {
        d["doc_id"] for d in spicedb_setup.load_ground_truth()["documents"]
        if "public" in d["viewers"]
    }
    total_chunks = rp.get_vector_store()._collection.count()
    for stage in ("pre", "post"):
        result = rp.query_rag_secured("What is the holiday policy?", "nobody", stage,
                                      fetch_k=total_chunks, return_details=True)
        assert context_ids(result) <= public_docs


def test_denied_when_nothing_is_viewable(rp, monkeypatch):
    monkeypatch.setattr(rp, "list_accessible_documents", lambda user_id, permission="view": [])
=======
    for stage in ("pre", "post"):
        result = rp.query_rag_secured("What is the holiday policy?", "nobody", stage,
                                      fetch_k=11, return_details=True)
        assert context_ids(result) <= {"holiday_policy", "onboarding_tips"}


def test_denied_when_nothing_is_viewable(rp, monkeypatch):
    monkeypatch.setattr(rp, "list_accessible_documents", lambda user_id: [])
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    answer = rp.query_rag_secured("What is the salary band?", "chen", "pre")
    assert answer == rp.DENIED_MESSAGE


def test_fails_closed_when_spicedb_is_unavailable(rp, monkeypatch):
    def broken_client():
        raise ConnectionError("SpiceDB is down")

    monkeypatch.setattr(rp, "get_spicedb_client", broken_client)
    monkeypatch.setattr(rp, "generate_answer",
                        lambda c, q: pytest.fail("LLM must not be called without a permission check"))
    for stage in ("pre", "post"):
        assert rp.query_rag_secured("What is the salary band?", "chen", stage) == rp.UNVERIFIED_MESSAGE
