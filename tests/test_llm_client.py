"""The Groq LLM client (gpt-oss-120b over the OpenAI-compatible API), tested with a fake client:
no network, no API key."""
from types import SimpleNamespace

import httpx
import openai
import pytest
import requests

import diagnose
import rag_eval

TPD_MESSAGE = ("Rate limit reached for model `openai/gpt-oss-120b` in organization `org_x` service tier "
               "`on_demand` on tokens per day (TPD): Limit 200000, Used 193487, Requested 7464. "
               "Please try again in 6m50.832s.")
TPM_MESSAGE = ("Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): "
               "Limit 8000, Used 7900, Requested 500. Please try again in 2.5s.")


def status_error(code, cls=openai.APIStatusError, message=None):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    error = cls(message or f"error {code}", response=httpx.Response(code, request=request), body=None)
    return error


def reply(text, finish="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)])


@pytest.fixture()
def llm(rp, monkeypatch):
    """Install a fake client. Set llm.responder to decide what each call returns or raises."""
    state = SimpleNamespace(calls=[], responder=lambda n, kwargs: reply("an answer"))

    def create(**kwargs):
        state.calls.append(kwargs)
        return state.responder(len(state.calls), kwargs)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(rp, "get_llm_client", lambda: client)
    monkeypatch.delenv("GROQ_FALLBACK_MODEL", raising=False)
    return state


# ------------------------------------------------------------- what is sent -----

def test_request_carries_the_model_context_question_and_reasoning_settings(rp, llm):
    assert rp.original_generate_answer("THE CONTEXT TEXT", "What is the budget?") == "an answer"

    request = llm.calls[0]
    assert request["model"] == "openai/gpt-oss-120b"
    system, user = request["messages"]
    assert system["role"] == "system" and "THE CONTEXT TEXT" in system["content"]
    assert user == {"role": "user", "content": "What is the budget?"}
    assert request["max_completion_tokens"] == rp.GROQ_MAX_COMPLETION_TOKENS == 1500
    assert request["extra_body"] == {"reasoning_effort": "low"}
    assert request["temperature"] == 0
    assert "max_tokens" not in request                  # Groq's name for this setting is max_completion_tokens


def test_the_token_budget_stays_far_below_the_free_per_minute_limit(rp):
    """Groq counts the requested output budget against the 8,000 tokens/minute limit."""
    assert rp.GROQ_MAX_COMPLETION_TOKENS <= 2000


# ------------------------------------------------------------ bad responses -----

def test_an_answer_cut_off_by_the_token_budget_names_the_fix(rp, llm):
    llm.responder = lambda n, kw: reply(None, finish="length")
    with pytest.raises(RuntimeError, match="GROQ_MAX_COMPLETION_TOKENS"):
        rp.original_generate_answer("ctx", "q")


def test_a_partial_answer_is_not_used_as_if_it_were_complete(rp, llm):
    llm.responder = lambda n, kw: reply("The budget is", finish="length")
    with pytest.raises(RuntimeError, match="ran out of tokens"):
        rp.original_generate_answer("ctx", "q")


def test_an_empty_answer_and_a_response_without_choices_are_errors(rp, llm):
    llm.responder = lambda n, kw: reply("   ")
    with pytest.raises(RuntimeError, match="empty answer"):
        rp.original_generate_answer("ctx", "q")
    llm.responder = lambda n, kw: SimpleNamespace(choices=[])
    with pytest.raises(RuntimeError, match="no answer"):
        rp.original_generate_answer("ctx", "q")


# ------------------------------------------------------- errors and fallback -----

def test_a_503_falls_back_to_the_other_model(rp, llm, monkeypatch):
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")

    def responder(n, kw):
        if n == 1:
            raise status_error(503)
        return reply("from the fallback")

    llm.responder = responder
    assert rp.original_generate_answer("ctx", "q") == "from the fallback"
    assert [c["model"] for c in llm.calls] == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]


@pytest.mark.parametrize("code,cls", [(429, openai.RateLimitError), (413, openai.APIStatusError),
                                      (401, openai.AuthenticationError)])
def test_limits_oversized_requests_and_bad_keys_are_raised_not_hidden_by_the_fallback(rp, llm, monkeypatch, code, cls):
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")
    llm.responder = lambda n, kw: (_ for _ in ()).throw(status_error(code, cls))
    with pytest.raises(openai.APIStatusError):
        rp.original_generate_answer("ctx", "q")
    assert len(llm.calls) == 1


# ------------------------------------------------------------------ client -----

def test_client_points_at_groq_and_retries_rate_limits(rp, monkeypatch):
    captured = {}

    class FakeOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(rp, "OpenAI", FakeOpenAI)
    monkeypatch.setattr(rp, "_llm_client", None)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key")
    rp.get_llm_client()
    assert captured["base_url"] == "https://api.groq.com/openai/v1"
    assert captured["api_key"] == "gsk_test_key"
    assert captured["max_retries"] == 3


def test_missing_key_or_a_key_pasted_as_the_model_name_is_rejected(rp, monkeypatch):
    monkeypatch.setattr(rp, "_llm_client", None)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        rp.get_llm_client()

    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key")
    monkeypatch.setattr(rp, "GROQ_MODEL", "gsk_abcdef")
    with pytest.raises(RuntimeError, match="API key instead of a model name"):
        rp.get_llm_client()


# ------------------------------------------------------------ rate limiting -----

def test_pacing_is_off_by_default_but_can_be_switched_on(rp, monkeypatch):
    assert rp.GROQ_MIN_SECONDS_BETWEEN_CALLS == 0

    clock = {"now": 100.0}
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        clock["now"] += seconds

    monkeypatch.setattr(rp, "time", SimpleNamespace(monotonic=lambda: clock["now"], sleep=sleep))
    monkeypatch.setattr(rp, "_last_llm_call", 0.0)
    rp.wait_for_rate_limit()
    rp.wait_for_rate_limit()
    assert sleeps == []

    monkeypatch.setattr(rp, "GROQ_MIN_SECONDS_BETWEEN_CALLS", 10.0)
    rp.wait_for_rate_limit()
    clock["now"] += 4.0
    rp.wait_for_rate_limit()                      # 4 s later: waits the remaining 6 s
    assert sleeps == [pytest.approx(6.0)]


# --------------------------------------------------- eval: saved answers & limits -----

def test_saved_answers_are_not_reused_after_the_llm_settings_change(rp, tmp_path, monkeypatch):
    calls = []
    generate = lambda context, question: calls.append(1) or "answer"
    rag_eval.CachedLLM(generate, path=tmp_path / "c.json")("ctx", "q")
    for setting, value in [("GROQ_REASONING_EFFORT", "high"), ("GROQ_MAX_COMPLETION_TOKENS", 3000)]:
        monkeypatch.setattr(rp, setting, value)
        rag_eval.CachedLLM(generate, path=tmp_path / "c.json")("ctx", "q")
    assert len(calls) == 3


def test_the_eval_recognises_groq_limit_errors():
    assert rag_eval.is_quota_error(status_error(429, openai.RateLimitError, TPM_MESSAGE))
    assert not rag_eval.is_quota_error(status_error(413))                     # too large is not a quota stop
    assert not rag_eval.is_quota_error(status_error(401, openai.AuthenticationError))
    assert not rag_eval.is_quota_error(ValueError("bad request"))


def test_the_stop_message_says_which_limit_and_when_to_retry():
    daily = rag_eval.describe_limit(status_error(429, openai.RateLimitError, TPD_MESSAGE))
    assert "DAILY" in daily and "6m50.832s" in daily
    per_minute = rag_eval.describe_limit(status_error(429, openai.RateLimitError, TPM_MESSAGE))
    assert "per-minute" in per_minute and "2.5s" in per_minute
    assert "limit" in rag_eval.describe_limit(RuntimeError("429"))


# ------------------------------------------------------------------ diagnose -----

def fake_get(status, payload=None):
    def get(url, headers=None, timeout=None):
        get.last_url = url
        return SimpleNamespace(status_code=status, json=lambda: payload or {})
    return get


MODELS = {"data": [{"id": "openai/gpt-oss-120b"}, {"id": "openai/gpt-oss-20b"}]}


def test_diagnose_accepts_a_working_key_and_a_listed_model(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_secret_value")
    getter = fake_get(200, MODELS)
    monkeypatch.setattr(requests, "get", getter)
    check = diagnose.check_llm_key()
    assert check.ok and "gpt-oss-120b" in check.detail and "gsk_secret_value" not in check.detail
    assert getter.last_url == "https://api.groq.com/openai/v1/models"


def test_diagnose_spots_a_model_that_is_not_listed(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_x")
    monkeypatch.setattr(requests, "get", fake_get(200, {"data": [{"id": "some/other-model"}]}))
    check = diagnose.check_llm_key()
    assert not check.ok and "not in Groq's model list" in check.detail


def test_diagnose_explains_a_rejected_key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_bad")
    monkeypatch.setattr(requests, "get", fake_get(401))
    check = diagnose.check_llm_key()
    assert not check.ok and "console.groq.com/keys" in check.fix


def test_diagnose_handles_no_internet(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_x")

    def offline(*args, **kwargs):
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(requests, "get", offline)
    assert not diagnose.check_llm_key().ok


def test_the_api_health_check_does_not_call_groq(rp, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("health checks must not make network calls to Groq")

    monkeypatch.setattr(requests, "get", forbidden)
    assert all(c.name != "Groq key and model" for c in diagnose.run_checks(env_vars=("SPICEDB_TOKEN",)))
