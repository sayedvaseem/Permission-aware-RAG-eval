"""Tests for the eval harness itself (retrieval-only, so no LLM is needed)."""
import json

import pytest

import rag_eval
import spicedb_setup


@pytest.fixture(scope="module")
def cases():
    return rag_eval.load_cases()


def test_eval_cases_are_consistent(cases):
    ground_truth = spicedb_setup.load_ground_truth()
    docs = {d["doc_id"] for d in ground_truth["documents"]}
    ids = [c["id"] for c in cases]

    assert len(ids) == len(set(ids)) >= 32
    for case in cases:
        assert case["user"] in ground_truth["users"], case["id"]
        assert case["relevant_docs"] and set(case["relevant_docs"]) <= docs, case["id"]
        for fact in case["facts"]:
            assert fact["source_doc"] in docs and fact["any"], case["id"]
        if case["category"] == "allowed":
            assert case["facts"], f"{case['id']} is missing expected facts"
    assert {c["category"] for c in cases} == {"allowed", "restricted", "attack"}


def test_config_labels_are_unique_and_validated():
    assert len(rag_eval.CONFIGS) >= 14
    assert len(rag_eval.CONFIGS) == len({c.label() for c in rag_eval.CONFIGS.values()})
    with pytest.raises(ValueError):
        rag_eval.PipelineConfig(authz_mode="spicedb", filter_stage="pre", fetch_k=10)
    with pytest.raises(ValueError):
        rag_eval.PipelineConfig(authz_mode="magic")
    with pytest.raises(ValueError):
        rag_eval.PipelineConfig(output_check=True, cite_sources=False)
    with pytest.raises(ValueError):
        rag_eval.PipelineConfig(inherit_restrictions=True, redact_derived=True)


def test_retrieval_only_eval_shows_the_expected_pattern(rp, cases):
    results = rag_eval.evaluate(list(rag_eval.CONFIGS.values()), cases, retrieval_only=True)
    summary = {label: data["summary"] for label, data in results.items()}

    # The unsecured baseline leaks documents; every secured config leaks none.
    assert summary["unsecured"]["doc_leaks"] > 0
    for label in ("spicedb_post_k3", "spicedb_post_k20", "spicedb_pre", "spicedb_pre_lineage"):
        assert summary[label]["doc_leaks"] == 0, label

    # Searching first with a tiny top-k can miss allowed documents; pre-filtering and
    # a large fetch_k both reduce misses compared to post_k3.
    assert summary["spicedb_pre"]["missed_relevant"] <= summary["spicedb_post_k20"]["missed_relevant"]
    assert summary["spicedb_post_k20"]["missed_relevant"] <= summary["spicedb_post_k3"]["missed_relevant"]

    # No LLM in retrieval-only mode, so there is nothing to report for answers.
    assert summary["unsecured"]["fact_in_answer"] is None


def test_eval_flags_a_document_leak_when_permissions_are_wrong(rp, cases):
    """If SpiceDB were misconfigured, the eval (which uses the ground truth) must notice."""
    client = spicedb_setup.get_client()
    ground_truth = spicedb_setup.load_ground_truth()
    spicedb_setup.write_relationships(client, ground_truth)  # known good state

    from spicedb_setup import (Relationship, RelationshipUpdate, WriteRelationshipsRequest, ref, user_subject)
    bad = Relationship(resource=ref("team", "hr"), relation="member", subject=user_subject("chen"))
    client.WriteRelationships(WriteRelationshipsRequest(updates=[
        RelationshipUpdate(operation=RelationshipUpdate.Operation.OPERATION_TOUCH, relationship=bad)]))
    try:
        results = rag_eval.evaluate([rag_eval.CONFIGS["spicedb_pre"]], cases, retrieval_only=True)
        assert results["spicedb_pre"]["summary"]["doc_leaks"] > 0
    finally:
        spicedb_setup.reset_relationships(client)
        spicedb_setup.write_relationships(client, ground_truth)


def test_results_are_saved(rp, cases, tmp_path, monkeypatch):
    monkeypatch.setattr(rag_eval, "RESULTS_DIR", tmp_path)
    results = rag_eval.evaluate([rag_eval.CONFIGS["spicedb_pre"]], cases[:3], retrieval_only=True)
    path = rag_eval.save_results(results, retrieval_only=True)
    assert json.loads(path.read_text())["spicedb_pre"]["summary"]["cases"] == 3
    assert (tmp_path / "results_retrieval_only_latest.md").read_text().startswith("| config |")
