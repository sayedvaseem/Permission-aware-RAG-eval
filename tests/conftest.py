"""Shared test setup.

Real: SpiceDB (must be running on SPICEDB_ENDPOINT) and Chroma.
Faked: Cohere embeddings (offline hashing embedder) and the LLM answer.
The fake embedder is NOT semantic, so these tests prove permissions and plumbing,
not retrieval quality.
"""
import hashlib
import math
import os
import re
import sys
import tempfile
from unittest.mock import MagicMock

import pytest
from langchain_core.embeddings import Embeddings

# The pipeline reads these at import time, so set them first. Tests must NEVER touch
# the real Chroma database in db/, so they always use a temporary folder and collection.
os.environ.setdefault("DOCUMENTS_DIR", "documents")
os.environ.setdefault("SPICEDB_TOKEN", "devkey")
os.environ["RAG_TOP_K"] = "3"
os.environ["CHROMA_DIR"] = tempfile.mkdtemp(prefix="test_chroma_")
os.environ["CHROMA_COLLECTION"] = "test_enterprise_docs"

# Login settings used only by the tests.
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
os.environ["DEMO_PASSWORD"] = "test-demo-password"
os.environ["AUDIT_LOG"] = os.path.join(tempfile.mkdtemp(prefix="test_audit_"), "audit.jsonl")
os.environ["TOKEN_LIFETIME_MINUTES"] = "30"

# Heavy or paid packages are replaced by stand-ins when not installed.
for _name in ["langchain_docling", "langchain_docling.loader", "langchain_cohere"]:
    try:
        __import__(_name)
    except ImportError:
        sys.modules[_name] = MagicMock()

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


class FakeReranker:
    def __init__(self, top_n=3):
        self.top_n = top_n

    def compress_documents(self, documents, query, callbacks=None):
        q_tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
        scored = sorted(
            documents,
            key=lambda d: len(q_tokens & set(re.findall(r"[a-z0-9]+", d.page_content.lower()))),
            reverse=True,
        )
        return scored[: self.top_n]


@pytest.fixture(scope="session")
def rp():
    try:
        client = spicedb_setup.get_client()
        ground_truth = spicedb_setup.load_ground_truth()
        spicedb_setup.write_schema(client)
        spicedb_setup.reset_relationships(client)
        spicedb_setup.write_relationships(client, ground_truth)
    except Exception as exc:  # SpiceDB not running
        pytest.skip(f"SpiceDB not reachable: {exc}")

    import rag_pipeline
    if not hasattr(rag_pipeline, "original_get_embeddings"):
        rag_pipeline.original_get_embeddings = rag_pipeline.get_embeddings
    if not hasattr(rag_pipeline, "original_get_reranker"):
        rag_pipeline.original_get_reranker = rag_pipeline.get_reranker
    rag_pipeline.get_embeddings = lambda: HashingEmbeddings()
    rag_pipeline.get_reranker = lambda top_n=rag_pipeline.TOP_K: FakeReranker(top_n=top_n)
    # Keep the real function so the LLM tests can exercise it, then fake it for everything else.
    if not hasattr(rag_pipeline, "original_generate_answer"):
        rag_pipeline.original_generate_answer = rag_pipeline.generate_answer
    rag_pipeline.generate_answer = lambda context, question: context  # echo the context
    rag_pipeline._vector_store = None
    rag_pipeline.ingest_documents()
    return rag_pipeline


@pytest.fixture(scope="session")
def expected():
    return spicedb_setup.expected_access(spicedb_setup.load_ground_truth())
