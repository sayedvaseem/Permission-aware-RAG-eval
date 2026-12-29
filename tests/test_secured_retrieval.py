"""Tests for the SpiceDB-secured pipeline. Shared setup lives in conftest.py."""
import pytest

import spicedb_setup  # noqa: F401  (loaded by conftest)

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
        assert result["status"] == rp.STATUS_OK
        assert len(result["trace"]["after_filter"]) == rp.TOP_K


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
    total_chunks = rp.get_vector_store()._collection.count()
    for user in expected:
        for question in QUESTIONS:
            wide = rp.query_rag_secured(question, user, "post", fetch_k=total_chunks, return_details=True)
            pre = rp.query_rag_secured(question, user, "pre", return_details=True)
            assert len(wide["trace"]["after_filter"]) == len(pre["trace"]["after_filter"])


def test_unknown_user_only_sees_public_documents(rp):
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
