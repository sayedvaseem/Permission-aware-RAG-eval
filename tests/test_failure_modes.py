"""What happens when something is broken. The system must refuse safely AND say why,
so that 'SpiceDB is down' is never mistaken for 'you have no permission'."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

import diagnose
import spicedb_setup

PASSWORD = os.environ["DEMO_PASSWORD"]
APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")
ENV = ("SPICEDB_TOKEN",)


def spicedb_down(monkeypatch, rp):
    def broken():
        raise ConnectionError("Connection refused: 127.0.0.1:50051")
    monkeypatch.setattr(rp, "get_spicedb_client", broken)


@pytest.fixture()
def client(rp):
    import api
    return TestClient(api.app)


def token(client, user="chen"):
    r = client.post("/login", json={"email": f"{user}@company.com", "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def details(rp, stage, question="What is the holiday policy?", user="chen"):
    return rp.query_rag_secured(question, user, filter_stage=stage, return_details=True)


# -------------------------------------------------------- pipeline statuses -------

@pytest.mark.parametrize("stage", ["pre", "post"])
def test_normal_question_has_status_ok(rp, stage):
    assert details(rp, stage)["status"] == "ok"


def test_status_denied_when_permissions_remove_everything(rp, monkeypatch):
    monkeypatch.setattr(rp, "list_accessible_documents", lambda user_id, permission="view": [])
    result = details(rp, "pre")
    assert result["status"] == "denied" and result["answer"] == rp.DENIED_MESSAGE

    monkeypatch.setattr(rp, "check_document_access", lambda user_id, doc_ids, permission="view": set())
    result = details(rp, "post")
    assert result["status"] == "denied" and result["answer"] == rp.DENIED_MESSAGE


@pytest.mark.parametrize("stage", ["pre", "post"])
def test_status_no_results_when_the_index_returns_nothing(rp, monkeypatch, stage):
    """The user may view documents, but the search finds nothing: not a permission problem."""
    monkeypatch.setattr(rp.get_vector_store(), "similarity_search", lambda *a, **k: [])
    result = details(rp, stage)
    assert result["status"] == "no_results" and result["answer"] == rp.NO_RESULTS_MESSAGE


@pytest.mark.parametrize("stage", ["pre", "post"])
def test_status_auth_unavailable_when_spicedb_is_down(rp, monkeypatch, stage):
    spicedb_down(monkeypatch, rp)
    result = details(rp, stage)
    assert result["status"] == "auth_unavailable"
    assert result["context_doc_ids"] == []           # nothing was sent to the LLM


# ------------------------------------------------------------------- the API -------

def test_api_returns_503_not_an_empty_success_when_spicedb_is_down(rp, client, monkeypatch):
    headers = token(client)                           # login does not need SpiceDB
    spicedb_down(monkeypatch, rp)
    response = client.post("/ask", headers=headers, json={"question": "What is the Q3 platform team budget?"})
    assert response.status_code == 503
    assert "permission service is unavailable" in response.json()["detail"]


def test_api_reports_denied_as_a_normal_answer_with_a_status(rp, client, monkeypatch):
    monkeypatch.setattr(rp, "list_accessible_documents", lambda user_id, permission="view": [])
    response = client.post("/ask", headers=token(client), json={"question": "anything"})
    assert response.status_code == 200
    assert response.json()["status"] == "denied" and response.json()["sources"] == []


def test_audit_log_records_the_status(rp, client, monkeypatch):
    headers = token(client, "gita")
    spicedb_down(monkeypatch, rp)
    client.post("/ask", headers=headers, json={"question": "audit me"})
    last = json.loads(open(os.environ["AUDIT_LOG"]).readlines()[-1])
    assert last["user"] == "gita" and last["status"] == "auth_unavailable" and last["denied"] is False


def test_health_endpoint(rp, client, monkeypatch):
    assert client.get("/health").json()["ok"] is True
    monkeypatch.setattr(spicedb_setup, "SPICEDB_ENDPOINT", "localhost:59999")   # nothing listens here
    body = client.get("/health").json()
    assert body["ok"] is False and body["checks"]["SpiceDB is running"] is False
    text = json.dumps(body)                                                   # no secret values leak
    for secret in (os.environ["JWT_SECRET"], os.environ["DEMO_PASSWORD"], os.environ["SPICEDB_TOKEN"]):
        assert secret not in text
    assert "salary_bands" not in text                                         # no document names either


# ----------------------------------------------------------------- diagnose --------

def test_diagnose_passes_on_a_healthy_system(rp):
    checks = diagnose.run_checks(env_vars=ENV)
    assert all(c.ok for c in checks), [(c.name, c.detail) for c in checks if not c.ok]


def test_diagnose_names_the_fix_when_spicedb_is_not_running(rp, monkeypatch):
    monkeypatch.setattr(spicedb_setup, "SPICEDB_ENDPOINT", "localhost:59999")
    by_name = {c.name: c for c in diagnose.run_checks(env_vars=ENV)}
    assert not by_name["SpiceDB is running"].ok
    assert "docker compose up -d" in by_name["SpiceDB is running"].fix
    assert "skipped" in by_name["Permissions loaded in SpiceDB"].detail


def test_diagnose_spots_empty_spicedb_permissions(rp):
    client = spicedb_setup.get_client()
    ground_truth = spicedb_setup.load_ground_truth()
    spicedb_setup.reset_relationships(client)
    try:
        check = diagnose.check_spicedb_loaded()
        assert not check.ok and "spicedb_setup.py" in check.fix
    finally:
        spicedb_setup.write_relationships(client, ground_truth)


def test_diagnose_spots_a_missing_index(rp, monkeypatch):
    monkeypatch.setattr(rp, "COLLECTION_NAME", "does_not_exist")
    check = diagnose.check_search_index()
    assert not check.ok and "ingest_documents" in check.fix


def test_diagnose_spots_missing_settings(monkeypatch):
    monkeypatch.delenv("COHERE_API_KEY", raising=False)
    check = diagnose.check_environment(("COHERE_API_KEY",))
    assert not check.ok and "COHERE_API_KEY" in check.detail


# ------------------------------------------------------------------- the page ------

def page_for(client, monkeypatch):
    def route(method):
        def call(url, json=None, headers=None, timeout=None):
            path = url.replace("http://localhost:8000", "")
            response = client.post(path, json=json, headers=headers) if method == "post" else client.get(path, headers=headers)
            return SimpleNamespace(status_code=response.status_code, json=response.json)
        return call
    monkeypatch.setattr("requests.post", route("post"))
    monkeypatch.setattr("requests.get", route("get"))
    page = AppTest.from_file(APP_PATH, default_timeout=30).run()
    page.sidebar.selectbox[0].select("chen@company.com")
    page.sidebar.text_input[0].set_value(PASSWORD)
    page.sidebar.button[0].click().run()
    return page


def test_page_explains_a_permission_service_outage(rp, client, monkeypatch):
    page = page_for(client, monkeypatch)
    spicedb_down(monkeypatch, rp)
    page.text_area[0].set_value("What is the Q3 platform team budget?")
    page.button[0].click().run()
    assert any("permission service is unavailable" in e.value and "SpiceDB" in e.value for e in page.error)
    assert not any("allowed to see" in i.value for i in page.info)      # not shown as a permission denial


def test_page_explains_a_real_permission_denial(rp, client, monkeypatch):
    page = page_for(client, monkeypatch)
    monkeypatch.setattr(rp, "list_accessible_documents", lambda user_id, permission="view": [])
    page.text_area[0].set_value("anything")
    page.button[0].click().run()
    assert any("do not have permission" in i.value for i in page.info)
    assert not page.error
