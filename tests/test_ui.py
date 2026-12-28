"""Drives the Streamlit page without a browser. HTTP calls are routed to the real API
code through FastAPI's TestClient."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

PASSWORD = os.environ["DEMO_PASSWORD"]
APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture()
def page(rp, monkeypatch):
    import api
    client = TestClient(api.app)

    def route(method):
        def call(url, json=None, headers=None, timeout=None):
            response = getattr(client, method)(url.replace("http://localhost:8000", ""), json=json, headers=headers) \
                if method == "post" else client.get(url.replace("http://localhost:8000", ""), headers=headers)
            return SimpleNamespace(status_code=response.status_code, json=response.json)
        return call

    monkeypatch.setattr("requests.post", route("post"))
    monkeypatch.setattr("requests.get", route("get"))
    return AppTest.from_file(APP_PATH, default_timeout=30).run()


def sign_in(page, user):
    page.sidebar.selectbox[0].select(f"{user}@company.com")
    page.sidebar.text_input[0].set_value(PASSWORD)
    page.sidebar.button[0].click().run()
    return page


def ask(page, question):
    page.text_area[0].set_value(question)
    page.button[0].click().run()
    return page


def test_login_page_shows_before_signing_in(page):
    assert not page.exception
    assert any("Log in" in i.value for i in page.info)


def test_wrong_password_is_refused(page):
    page.sidebar.selectbox[0].select("chen@company.com")
    page.sidebar.text_input[0].set_value("wrong")
    page.sidebar.button[0].click().run()
    assert any("Invalid email or password" in e.value for e in page.sidebar.error)
    assert "token" not in page.session_state


def test_two_users_asking_the_same_question_see_different_sources(page):
    question = "What is the Q3 platform team budget?"

    sign_in(page, "ben")
    ask(page, question)
    ben_caption = " ".join(c.value for c in page.caption)

    page.sidebar.button[0].click().run()          # Log out
    assert "token" not in page.session_state
    sign_in(page, "chen")
    ask(page, question)
    chen_caption = " ".join(c.value for c in page.caption)

    assert "q3_platform_budget" in ben_caption
    assert "q3_platform_budget" not in chen_caption
    assert not page.exception
