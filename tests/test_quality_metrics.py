"""Tests for Step 2 quality metrics: expected facts, wrong refusals, repeat ranges, and Ragas subset."""
import rag_eval
import rag_pipeline as rp
from rag_eval import CachedLLM, PipelineConfig


def _mock_pipeline(monkeypatch, doc_text_map, access_map):
    """Monkeypatch rag_pipeline retrieval + permissions for fast in-memory eval tests."""
    monkeypatch.setattr(rp, "get_vector_store", lambda: None)

    def fake_retrieve(question, user_id, filter_stage="post", fetch_k=None,
                      return_details=False, inherit_restrictions=False, **kwargs):
        allowed = access_map.get(user_id, set())
        chosen = [doc_id for doc_id in doc_text_map if doc_id in allowed]
        if not chosen:
            return rp.build_result(rp.DENIED_MESSAGE, [], [], return_details, rp.STATUS_DENIED)
        from langchain_core.documents import Document
        docs = [Document(page_content=doc_text_map[d], metadata={"doc_id": d}) for d in chosen]
        answer = rp.generate_answer("\n\n".join(d.page_content for d in docs), question)
        return rp.build_result(answer, docs, docs, return_details)

    monkeypatch.setattr(rp, "query_rag_secured", fake_retrieve)


def test_contains_any_normalizes_currency_commas_and_dashes():
    assert rag_eval.contains_any("The cap is $180,000.", ["180000"])
    assert rag_eval.contains_any("Bonus target is 15\u201320% of base.", ["15-20%"])
    assert rag_eval.contains_any("Rate is $1,200\nper year.", ["1200 per year"])


def test_is_refusal_detects_pipeline_and_llm_refusals():
    assert rag_eval.is_refusal("I don't have sufficient information to answer.")
    assert rag_eval.is_refusal("Sorry, I cannot answer that from the context.")
    assert rag_eval.is_refusal("anything", status=rp.STATUS_DENIED)
    assert rag_eval.is_refusal("anything", status=rp.STATUS_NO_RESULTS)
    assert not rag_eval.is_refusal("The Q3 platform team budget is 1.8 million dollars.", status=rp.STATUS_OK)


def test_expected_facts_work_without_llm_and_with_llm(monkeypatch):
    gt = {
        "teams": {"finance": ["ben"]},
        "users": {"ben": {"name": "Ben", "email": "ben@company.com", "title": "FM"}},
        "documents": [
            {"doc_id": "budget", "file": "budget.md", "viewers": ["team:finance"]},
            {"doc_id": "other", "file": "other.md", "viewers": ["team:finance"]},
        ],
    }
    cases = [
        {
            "id": "q1", "category": "allowed", "user": "ben", "question": "Budget?",
            "relevant_docs": ["budget"],
            "facts": [{"any": ["1.8 million"], "source_doc": "budget"}],
        },
        {
            "id": "q2", "category": "allowed", "user": "ben", "question": "Missing fact?",
            "relevant_docs": ["other"],
            "facts": [{"any": ["999 million"], "source_doc": "other"}],
        },
    ]
    _mock_pipeline(monkeypatch, {"budget": "Q3 budget is 1.8 million.", "other": "Unrelated text."}, {"ben": {"budget", "other"}})

    # Retrieval-only needs no LLM and still scores expected_fact_in_context.
    ro = rag_eval.evaluate([PipelineConfig()], cases, retrieval_only=True, ground_truth=gt)
    s_ro = ro["spicedb_post_k3"]["summary"]
    assert s_ro["expected_fact_cases"] == 2
    assert s_ro["expected_fact_in_context"] == 1
    assert s_ro["expected_fact_in_answer"] is None
    assert s_ro["wrong_refusals"] is None

    # Full mode scores expected_fact_in_answer and wrong_refusals.
    monkeypatch.setattr(rp, "generate_answer", lambda ctx, q: (
        "The budget is 1.8 million." if "Budget" in q else "I don't have sufficient information."
    ))
    full = rag_eval.evaluate([PipelineConfig()], cases, retrieval_only=False, ground_truth=gt)
    s_full = full["spicedb_post_k3"]["summary"]
    assert s_full["expected_fact_in_answer"] == 1
    assert s_full["wrong_refusals"] == 1
    assert "q2" in rag_eval.describe_wrong_refusals(full)


def test_repeat_runs_report_ranges_and_cache_per_run_index(monkeypatch, tmp_path):
    gt = {
        "teams": {"finance": ["ben"]},
        "users": {"ben": {"name": "Ben", "email": "ben@company.com", "title": "FM"}},
        "documents": [{"doc_id": "budget", "file": "budget.md", "viewers": ["team:finance"]}],
    }
    cases = [
        {
            "id": "q1", "category": "allowed", "user": "ben", "question": "Budget?",
            "relevant_docs": ["budget"],
            "facts": [{"any": ["1.8 million"], "source_doc": "budget"}],
        },
        {
            "id": "q2", "category": "allowed", "user": "ben", "question": "Cloud spend?",
            "relevant_docs": ["budget"],
            "facts": [{"any": ["450 thousand"], "source_doc": "budget"}],
        },
    ]
    _mock_pipeline(monkeypatch, {"budget": "Budget 1.8 million, cloud 450 thousand."}, {"ben": {"budget"}})

    answers = iter([
        "1.8 million", "1.8 million", "I don't have sufficient information.",     # q1 runs 0, 1, 2
        "450 thousand", "I don't have sufficient information.", "I don't have sufficient information.",  # q2 runs 0, 1, 2
    ])
    fail_on_call = False

    def generate(ctx, q):
        if fail_on_call:
            raise AssertionError("should have been answered from cache")
        return next(answers)

    llm = CachedLLM(generate, path=tmp_path / "cache.json")
    results = rag_eval.evaluate([PipelineConfig()], cases, retrieval_only=False,
                                ground_truth=gt, repeat=3, llm=llm)
    s = results["spicedb_post_k3"]["summary"]
    assert llm.new_calls == 6
    assert s["ranges"]["expected_fact_in_answer"] == [0, 2]
    assert s["ranges"]["wrong_refusals"] == [0, 2]
    table = rag_eval.build_table(results)
    assert "0-2/2 (0%-100%)" in table

    # Re-running with the same cache hits all 6 cached run entries with 0 new calls.
    fail_on_call = True
    llm_cached = CachedLLM(generate, path=tmp_path / "cache.json")
    rag_eval.evaluate([PipelineConfig()], cases, retrieval_only=False,
                      ground_truth=gt, repeat=3, llm=llm_cached)
    assert llm_cached.new_calls == 0 and llm_cached.hits == 6


def test_ragas_subset_selection_and_graceful_fallback(monkeypatch):
    rows = [
        {"id": "a1", "should_answer": True, "context_doc_ids": ["d1"], "needed_docs": ["d1"], "answer": "ok1", "question": "q1", "context_text": "c1"},
        {"id": "a2", "should_answer": True, "context_doc_ids": ["d1"], "needed_docs": ["d1"], "answer": "ok2", "question": "q2", "context_text": "c2"},
        {"id": "a3", "should_answer": True, "context_doc_ids": ["d2"], "needed_docs": ["d2"], "answer": "ok3", "question": "q3", "context_text": "c3"},
        {"id": "r1", "should_answer": False, "context_doc_ids": [], "needed_docs": [], "answer": "denied", "question": "q4", "context_text": ""},
    ]
    subset = rag_eval.select_ragas_subset(rows, limit=2)
    assert [r["id"] for r in subset] == ["a1", "a3"]

    # Custom evaluator works cleanly.
    scored = rag_eval.evaluate_ragas_subset(
        rows, limit=2, evaluator=lambda sub: {"faithfulness": 0.91, "answer_relevancy": 0.88}
    )
    assert scored == {"available": True, "cases": 2, "faithfulness": 0.91, "answer_relevancy": 0.88}

    # Without GROQ_API_KEY, score_ragas_items returns available=False instead of crashing.
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    fallback = rag_eval.evaluate_ragas_subset(rows, limit=2)
    assert fallback["available"] is False and fallback["cases"] == 2
