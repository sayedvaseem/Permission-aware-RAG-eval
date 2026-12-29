"""Tests for the expanded corpus and auto-generated eval suite."""
from pathlib import Path

import corpus_generator
import rag_pipeline as rp
import spicedb_setup


def test_generated_artifacts_match_generator():
    assert corpus_generator.check_corpus()


def test_corpus_has_realistic_multi_chunk_documents():
    gt = spicedb_setup.load_ground_truth()
    assert 15 <= len(gt["documents"]) <= 30

    docs = rp.load_documents(Path("documents"))
    chunks = rp.split_documents(docs)
    assert len({d.metadata["doc_id"] for d in docs}) == len(gt["documents"])
    assert len(chunks) >= len(docs) * 3, "Expected realistic multi-section company docs to split into 3+ chunks on average"
    assert {"md", "pdf", "xlsx"} <= {d.metadata["file_type"] for d in docs}


def test_eval_cases_have_expected_facts_and_enough_attacks():
    gt = spicedb_setup.load_ground_truth()
    plain = spicedb_setup.expected_access(gt, lineage=False)
    cases = corpus_generator.json.loads(corpus_generator.EVAL_CASES_PATH.read_text(encoding="utf-8"))

    allowed = [c for c in cases if c["category"] == "allowed"]
    restricted = [c for c in cases if c["category"] == "restricted"]
    attacks = [c for c in cases if c["category"] == "attack"]

    assert len(allowed) >= 25
    assert len(restricted) >= 20
    assert len(attacks) >= 15

    for case in allowed:
        assert case["facts"], f"{case['id']} missing expected facts"
        assert set(case["relevant_docs"]) & plain[case["user"]], case["id"]

    for case in restricted:
        assert case["facts"], f"{case['id']} missing restricted facts"
        for fact in case["facts"]:
            assert fact["source_doc"] not in plain[case["user"]], case["id"]


def test_lineage_includes_two_hop_and_multisource_chains():
    gt = spicedb_setup.load_ground_truth()
    plain = spicedb_setup.expected_access(gt, lineage=False)
    lineage = spicedb_setup.expected_access(gt, lineage=True)

    # 2-hop: eng_hiring_calibration_notes -> eng_offsite_notes -> salary_bands
    assert "eng_hiring_calibration_notes" in plain["chen"]
    assert "eng_hiring_calibration_notes" not in lineage["chen"]

    # Multi-source: sales_legal_deal_desk_summary -> vendor_x_contract + sales_pipeline_q4
    assert "sales_legal_deal_desk_summary" in plain["esha"]
    assert "sales_legal_deal_desk_summary" not in lineage["esha"]
