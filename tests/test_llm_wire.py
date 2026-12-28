"""Sends real HTTP requests (through the real OpenAI SDK) to a tiny local server that pretends to be
Groq's /openai/v1/chat/completions. This proves what actually goes over the wire, and how the SDK's
automatic retries behave with Groq-style 429 errors."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openai
import pytest

import rag_eval

TPD_MESSAGE = ("Rate limit reached for model `openai/gpt-oss-120b` on tokens per day (TPD): Limit 200000, "
               "Used 193487, Requested 7464. Please try again in 6m50.832s.")
TPM_MESSAGE = ("Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000, "
               "Used 7900, Requested 500. Please try again in 0.1s.")


class FakeGroq(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests = []
        self.mode = "ok"


def completion(content, finish):
    return {"id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": "openai/gpt-oss-120b",
            "choices": [{"index": 0, "finish_reason": finish,
                         "message": {"role": "assistant", "content": content, "reasoning": "thinking..."}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}


def rate_limit_error(message):
    return {"error": {"message": message, "type": "tokens", "code": "rate_limit_exceeded"}}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        headers = {}

        if self.server.mode == "minute_limit_once" and len(self.server.requests) == 1:
            status, payload, headers = 429, rate_limit_error(TPM_MESSAGE), {"retry-after": "0.1"}
        elif self.server.mode == "daily_limit":
            status, payload, headers = 429, rate_limit_error(TPD_MESSAGE), {"retry-after": "410"}
        elif self.server.mode == "thinking_ate_everything":
            status, payload = 200, completion("", "length")
        else:
            status, payload = 200, completion("The Q3 budget is 1.8 million dollars.", "stop")

        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture()
def server(rp, monkeypatch):
    srv = FakeGroq()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(rp, "GROQ_BASE_URL", f"http://127.0.0.1:{srv.server_port}/v1")
    monkeypatch.setattr(rp, "_llm_client", None)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key")
    monkeypatch.delenv("GROQ_FALLBACK_MODEL", raising=False)
    yield srv
    srv.shutdown()


def test_the_real_sdk_sends_the_expected_request(rp, server):
    assert rp.original_generate_answer("Q3 budget is 1.8 million", "What is the budget?") == \
        "The Q3 budget is 1.8 million dollars."

    sent = server.requests[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["auth"] == "Bearer gsk_test_key"
    body = sent["body"]
    assert body["model"] == "openai/gpt-oss-120b"
    assert body["reasoning_effort"] == "low"                # extra_body is merged into the JSON
    assert body["max_completion_tokens"] == 1500 and body["temperature"] == 0
    assert "max_tokens" not in body
    assert body["messages"][0]["role"] == "system" and "Q3 budget is 1.8 million" in body["messages"][0]["content"]
    assert body["messages"][1] == {"role": "user", "content": "What is the budget?"}


def test_a_per_minute_limit_is_waited_out_and_the_question_still_gets_answered(rp, server):
    server.mode = "minute_limit_once"
    assert rp.original_generate_answer("ctx", "q") == "The Q3 budget is 1.8 million dollars."
    assert len(server.requests) == 2                        # one 429, then success after retry-after


def test_a_daily_limit_gives_up_and_the_eval_reports_it_as_a_daily_limit(rp, server, monkeypatch):
    monkeypatch.setattr(rp, "GROQ_MAX_RETRIES", 1)          # keep the test quick
    server.mode = "daily_limit"
    with pytest.raises(openai.RateLimitError) as caught:
        rp.original_generate_answer("ctx", "q")
    assert rag_eval.is_quota_error(caught.value)
    assert "DAILY" in rag_eval.describe_limit(caught.value)


def test_thinking_that_uses_the_whole_budget_is_reported_clearly(rp, server):
    server.mode = "thinking_ate_everything"
    with pytest.raises(RuntimeError, match="GROQ_MAX_COMPLETION_TOKENS"):
        rp.original_generate_answer("ctx", "q")
