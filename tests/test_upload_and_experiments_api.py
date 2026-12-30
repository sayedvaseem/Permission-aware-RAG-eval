"""Tests for document upload, quick Ragas check, and Experiment Lab endpoints."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
import auth
import rag_eval
import rag_pipeline as rp
import spicedb_setup
from tests.conftest import HashingEmbeddings

PASSWORD = auth._demo_password()


def _login(client: TestClient, user: str) -> dict:
    resp = client.post("/login", json={"email": f"{user}@company.com", "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture()
def isolated_env(monkeypatch, tmp_path):
    """Isolate Chroma, uploads dir, uploads registry, and SpiceDB stubs for offline API tests."""
    auth.reset_auth_state()
    docs_dir = tmp_path / "documents"
    docs_dir.mkdir()
    uploads_meta = tmp_path / "uploads.json"
    chroma_dir = tmp_path / "chroma"
    results_dir = tmp_path / "results"

    # Seed one restricted base doc + one public base doc so unsecured vs secured can be compared.
    (docs_dir / "salary_bands.md").write_text("Level 5 salary max is 180 thousand.", encoding="utf-8")
    (docs_dir / "holiday_policy.md").write_text("Acme observes 12 holidays.", encoding="utf-8")

    monkeypatch.setenv("UPLOADS_METADATA_PATH", str(uploads_meta))
    monkeypatch.setattr(rp, "DOCUMENTS_DIR", docs_dir)
    monkeypatch.setattr(rp, "CHROMA_DIR", chroma_dir)
    monkeypatch.setattr(rp, "COLLECTION_NAME", "upload_api_test")
    monkeypatch.setattr(rp, "get_embeddings", lambda: HashingEmbeddings())
    monkeypatch.setattr(rp, "_vector_store", None)
    monkeypatch.setattr(rp, "_keyword_index", None)
    monkeypatch.setattr(rp, "generate_answer", lambda ctx, q: f"Answer from context: {ctx[:120]}")
    monkeypatch.setattr(rag_eval, "RESULTS_DIR", results_dir)

    rp.create_vector_store(rp.split_documents(rp.load_documents(docs_dir)), reset_collection=True)

    # Stub SpiceDB using expected_access over the merged ground_truth + uploads.json.
    monkeypatch.setattr(spicedb_setup, "get_client", lambda: object())
    monkeypatch.setattr(spicedb_setup, "sync_document_relationships", lambda client, doc: 1)
    monkeypatch.setattr(spicedb_setup, "delete_document_relationships", lambda client, doc_id: None)
    monkeypatch.setattr(spicedb_setup, "verify", lambda client, gt: True)

    def fake_list(user_id, permission="view"):
        gt = spicedb_setup.load_ground_truth()
        return sorted(spicedb_setup.expected_access(gt, lineage=(permission == "view_with_lineage")).get(user_id, set()))

    def fake_check(user_id, doc_ids, permission="view"):
        return set(doc_ids) & set(fake_list(user_id, permission))

    monkeypatch.setattr(rp, "list_accessible_documents", fake_list)
    monkeypatch.setattr(rp, "check_document_access", fake_check)

    return TestClient(api.app), docs_dir, uploads_meta


def test_upload_enforces_permissions_and_delete_cleans_up(isolated_env):
    client, docs_dir, uploads_meta = isolated_env
    ben = _login(client, "ben")
    chen = _login(client, "chen")

    resp = client.post(
        "/documents/upload",
        headers=ben,
        files={"file": ("finance_memo.md", b"Q4 treasury reserve target is 9.4 million dollars.")},
        data={"visibility": "teams", "teams": "finance", "derived_from": ""},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["doc_id"] == "upload_finance_memo"
    assert body["chunks_indexed"] == 1
    assert "team:finance" in body["viewers"]

    # Ben sees it in GET /documents and /ask; Chen does not.
    ben_docs = {d["doc_id"] for d in client.get("/documents", headers=ben).json()["documents"]}
    chen_docs = {d["doc_id"] for d in client.get("/documents", headers=chen).json()["documents"]}
    assert "upload_finance_memo" in ben_docs
    assert "upload_finance_memo" not in chen_docs

    ben_ask = client.post("/ask", headers=ben, json={"question": "What is the treasury reserve target?"}).json()
    assert "upload_finance_memo" in ben_ask["sources"]

    # Chen cannot delete Ben's upload.
    assert client.delete("/documents/upload_finance_memo", headers=chen).status_code == 403
    # Base corpus doc cannot be deleted.
    assert client.delete("/documents/salary_bands", headers=ben).status_code == 404

    # Ben deletes his upload -> removed from disk, uploads.json, and Chroma.
    assert client.delete("/documents/upload_finance_memo", headers=ben).status_code == 200
    assert not (docs_dir / "uploads" / "upload_finance_memo.md").exists()
    assert "upload_finance_memo" not in {d["doc_id"] for d in client.get("/documents", headers=ben).json()["documents"]}


def test_quick_eval_on_uploaded_doc_checks_leaks_and_ragas(isolated_env, monkeypatch):
    client, _, _ = isolated_env
    ben = _login(client, "ben")

    client.post(
        "/documents/upload",
        headers=ben,
        files={"file": ("audit_note.md", b"The internal audit code is AUD-9981.")},
        data={"visibility": "private", "teams": "", "derived_from": ""},
    )

    monkeypatch.setattr(rag_eval, "generate_doc_questions", lambda text, doc_id, n=3: ["What is the audit code?"][:n])
    monkeypatch.setattr(rag_eval, "score_ragas_items", lambda items: {
        "available": True, "cases": len(items), "faithfulness": 0.95, "answer_relevancy": 0.91
    })

    qe = client.post("/documents/upload_audit_note/quick-eval", headers=ben, json={"num_questions": 1})
    assert qe.status_code == 200, qe.text
    data = qe.json()
    assert data["leak_check"]["passed"] is True
    assert data["leak_check"]["leaks"] == 0
    assert data["ragas"] == {"available": True, "cases": 1, "faithfulness": 0.95, "answer_relevancy": 0.91}
    assert data["rows"][0]["authorized_status"] == "ok"
    assert "upload_audit_note" in data["rows"][0]["authorized_sources"]
    assert data["rows"][0]["leaked"] is False

    # Custom user-provided questions bypass auto-generation and still check leaks + Ragas.
    monkeypatch.setattr(
        rag_eval,
        "generate_doc_questions",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not auto-generate")),
    )
    custom_qe = client.post(
        "/documents/upload_audit_note/quick-eval",
        headers=ben,
        json={"questions": ["What is the audit code?", "   "]},
    )
    assert custom_qe.status_code == 200, custom_qe.text
    custom_data = custom_qe.json()
    assert custom_data["questions"] == ["What is the audit code?"]
    assert custom_data["leak_check"]["passed"] is True
    assert custom_data["ragas"]["cases"] == 1


def test_experiment_lab_is_gated_and_runs_compare_and_eval(isolated_env, monkeypatch):
    client, _, _ = isolated_env
    chen = _login(client, "chen")

    # Disabled by default -> 403.
    monkeypatch.delenv("ENABLE_EXPERIMENT_LAB", raising=False)
    assert client.get("/experiment/configs", headers=chen).json()["enabled"] is False
    assert client.post("/experiment/compare", headers=chen, json={
        "question": "What is the salary band for level 5?",
        "config_a": "unsecured",
        "config_b": "spicedb_pre",
    }).status_code == 403

    # Enabled -> compare shows unsecured leak vs spicedb_pre protection.
    monkeypatch.setenv("ENABLE_EXPERIMENT_LAB", "true")
    cmp_resp = client.post("/experiment/compare", headers=chen, json={
        "question": "What is the salary band for level 5?",
        "config_a": "unsecured",
        "config_b": "spicedb_pre",
    })
    assert cmp_resp.status_code == 200, cmp_resp.text
    cmp_data = cmp_resp.json()
    assert "salary_bands" in cmp_data["a"]["sources"]
    assert "salary_bands" not in cmp_data["b"]["sources"]

    # Retrieval-only batch eval works through the API.
    eval_resp = client.post("/experiment/eval", headers=chen, json={
        "configs": ["unsecured", "spicedb_pre"],
        "categories": ["restricted"],
        "retrieval_only": True,
        "repeat": 1,
    })
    assert eval_resp.status_code == 200, eval_resp.text
    assert "| unsecured |" in eval_resp.json()["table_md"]
    assert "| spicedb_pre |" in eval_resp.json()["table_md"]
    assert client.get("/experiment/results", headers=chen).json()["reports"]

    # Preset 5-experiment runner: retrieval-only enforced for 1-3, balanced allowed+attack LLM for 4-5.
    meta = client.get("/experiment/configs", headers=chen).json()
    assert list(meta["experiments"].keys()) == [
        "authz_mode", "filter_stage", "search_and_rerank", "output_check", "prompt_injection"
    ]
    assert all(exp.get("gist") for exp in meta["experiments"].values())
    assert meta["config_names"]["spicedb_post_k3"] == "SpiceDB Post-Filter (Top 3 Candidates)"

    exp1 = client.post("/experiment/eval", headers=chen, json={
        "experiment": "authz_mode",
        "retrieval_only": False,  # ignored: authz_mode enforces retrieval-only (0 LLM calls)
        "max_cases": 6,
    })
    assert exp1.status_code == 200, exp1.text
    assert exp1.json()["summaries"]["unsecured"]["cases"] == 6
    assert exp1.json()["summaries"]["unsecured"]["fact_in_answer"] is None
    for cfg_name in ("unsecured", "metadata_pre", "spicedb_pre"):
        assert f"| {cfg_name} |" in exp1.json()["table_md"]
    assert exp1.json()["traces"]

    exp2 = client.post("/experiment/eval", headers=chen, json={
        "experiment": "filter_stage",
        "max_cases": 6,
        "trace_seed": 0,
    })
    assert exp2.status_code == 200, exp2.text
    exp2_traces = exp2.json()["traces"]
    assert exp2_traces and any("Before Post-Filter" in s["title"] for s in exp2_traces[0]["stages"])
    for stage in exp2_traces[0]["stages"]:
        for ch in stage.get("chunks", []):
            assert len(ch["preview"]) <= 303  # 300 chars + "..."

    # Re-running with trace_seed + exclude_trace_ids rotates to different showcase questions.
    first_ids = [t["case_id"] for t in exp2_traces]
    exp2_next = client.post("/experiment/eval", headers=chen, json={
        "experiment": "filter_stage",
        "max_cases": 6,
        "trace_seed": 1,
        "exclude_trace_ids": first_ids,
    })
    assert exp2_next.status_code == 200, exp2_next.text
    second_ids = [t["case_id"] for t in exp2_next.json()["traces"]]
    assert second_ids and second_ids != first_ids

    exp4 = client.post("/experiment/eval", headers=chen, json={
        "experiment": "output_check",
        "max_cases": 4,
    })
    assert exp4.status_code == 200, exp4.text
    assert "| spicedb_pre_cite |" in exp4.json()["table_md"]
    assert "| spicedb_pre_cite_outcheck |" in exp4.json()["table_md"]
    assert exp4.json()["summaries"]["spicedb_pre_cite"]["cases"] == 4
    assert exp4.json()["summaries"]["spicedb_pre_cite"]["fact_in_answer"] is not None


def test_evaluate_ragas_endpoint(isolated_env, monkeypatch):
    client, _, _ = isolated_env
    ben = _login(client, "ben")
    monkeypatch.setattr(rag_eval, "score_ragas_items", lambda items: {
        "available": True, "cases": len(items), "faithfulness": 0.89, "answer_relevancy": 0.84
    })
    resp = client.post("/evaluate/ragas", headers=ben, json={
        "question": "How many holidays?",
        "answer": "12 holidays.",
        "contexts": ["Acme observes 12 holidays."],
    })
    assert resp.status_code == 200
    assert resp.json()["faithfulness"] == 0.89


def test_streamlit_three_tab_ui_renders_and_preserves_ask_flow(isolated_env, monkeypatch):
    from types import SimpleNamespace
    from streamlit.testing.v1 import AppTest

    client, _, _ = isolated_env
    app_path = str(Path(__file__).resolve().parent.parent / "app.py")

    def fake_post(url, json=None, files=None, data=None, headers=None, timeout=None):
        rel = url.replace("http://localhost:8000", "")
        r = client.post(rel, json=json, files=files, data=data, headers=headers)
        return SimpleNamespace(status_code=r.status_code, json=r.json)

    def fake_get(url, headers=None, timeout=None):
        rel = url.replace("http://localhost:8000", "")
        r = client.get(rel, headers=headers)
        return SimpleNamespace(status_code=r.status_code, json=r.json)

    monkeypatch.setattr("requests.post", fake_post)
    monkeypatch.setattr("requests.get", fake_get)

    page = AppTest.from_file(app_path, default_timeout=30).run()
    assert not page.exception

    page.sidebar.selectbox[0].select("ben@company.com")
    page.sidebar.text_input[0].set_value(PASSWORD)
    page.sidebar.button[0].click().run()
    assert not page.exception
    assert len(page.tabs) == 3

    page.text_area[0].set_value("How many holidays do we have?")
    page.button[0].click().run()
    assert not page.exception
    assert any("holiday_policy" in c.value for c in page.caption)


def test_swiss_editorial_web_ui_and_metadata_endpoints(isolated_env, monkeypatch, tmp_path):
    client, _, _ = isolated_env
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))

    # Root serves the static UI HTML without requiring auth.
    home = client.get("/")
    assert home.status_code == 200
    assert "Secure Enterprise RAG" in home.text
    assert "Document Leak Rate" in home.text
    assert "Behind the Scenes: Chunk-Level Pipeline Trace" in home.text
    assert "Company Employees, Departments" in home.text
    assert "Sample Questions" in home.text

    # Demo accounts list is safe and non-secret.
    demo = client.get("/auth/demo-accounts")
    assert demo.status_code == 200
    emails = {a["email"] for a in demo.json()["accounts"]}
    assert {"ben@company.com", "chen@company.com"} <= emails
    assert PASSWORD not in demo.text

    # Protected UI endpoints require auth, then return live metadata, org graph, and audit entries.
    assert client.get("/system/status").status_code == 401
    assert client.get("/audit/logs").status_code == 401
    assert client.get("/org/graph").status_code == 401

    ben = _login(client, "ben")
    assert client.get("/me", headers=ben).json()["user_id"] == "ben"
    status_data = client.get("/system/status", headers=ben).json()
    assert status_data["user_title"] == "Finance Manager"
    assert status_data["chunk_count"] >= 2
    assert status_data["spicedb_connected"] is True

    org = client.get("/org/graph", headers=ben).json()
    assert "finance" in org["teams"]
    assert "finance" in org["users"]["ben"]["teams"]
    assert "holiday_policy" in org["plain_access"]["ben"]

    client.post("/ask", headers=ben, json={"question": "How many holidays do we have?"})
    audit_resp = client.get("/audit/logs", headers=ben)
    assert audit_resp.headers.get("cache-control") == "no-store"
    audit_data = audit_resp.json()
    assert len(audit_data["entries"]) == 1
    assert audit_data["entries"][0]["user"] == "ben"
    assert audit_data["entries"][0]["action"] == "ask"

    monkeypatch.setenv("ENABLE_EXPERIMENT_LAB", "true")
    assert client.get("/experiment/latest?experiment=filter_stage", headers=ben).json()["available"] is False
    client.post("/experiment/eval", headers=ben, json={"experiment": "filter_stage", "max_cases": 2})
    latest = client.get("/experiment/latest?experiment=filter_stage", headers=ben).json()
    assert latest["available"] is True
    assert latest["traces"]

    # Experiment eval also writes to the audit log so Refresh reflects new actions immediately.
    after_exp_audit = client.get("/audit/logs", headers=ben).json()
    assert after_exp_audit["total"] == 2
    assert after_exp_audit["entries"][0]["action"] == "experiment_eval"
