"""The eval must survive an LLM quota limit: stop cleanly, keep progress, resume for free."""
import pytest

import rag_eval
from rag_eval import CachedLLM, QuotaReached


class QuotaError(Exception):
    code = 429


def make_llm(tmp_path, limit=None, fail_after=None):
    calls = []

    def generate(context, question):
        if fail_after is not None and len(calls) >= fail_after:
            raise QuotaError("429 RESOURCE_EXHAUSTED: daily quota")
        calls.append((context, question))
        return f"answer to {question}"

    return CachedLLM(generate, path=tmp_path / "cache.json", limit=limit), calls


def test_same_question_and_context_is_answered_from_the_cache(tmp_path):
    llm, calls = make_llm(tmp_path)
    assert llm("ctx", "q") == llm("ctx", "q") == "answer to q"
    assert len(calls) == 1 and llm.new_calls == 1 and llm.hits == 1


def test_cache_survives_a_restart(tmp_path):
    llm, calls = make_llm(tmp_path)
    llm("ctx", "q")
    again, calls_again = make_llm(tmp_path)          # a new process reads the same file
    assert again("ctx", "q") == "answer to q" and calls_again == []


def test_a_different_context_is_a_different_answer(tmp_path):
    llm, calls = make_llm(tmp_path)
    llm("context A", "q")
    llm("context B", "q")
    assert len(calls) == 2


def test_editing_the_prompt_function_invalidates_the_cache(tmp_path):
    def version_one(context, question): return "one"
    def version_two(context, question): return "two"
    a = CachedLLM(version_one, path=tmp_path / "c.json")
    a("ctx", "q")
    b = CachedLLM(version_two, path=tmp_path / "c.json")
    assert b("ctx", "q") == "two"


def test_limit_stops_new_calls_but_cached_answers_still_work(tmp_path):
    llm, calls = make_llm(tmp_path, limit=2)
    llm("c", "q1"); llm("c", "q2")
    with pytest.raises(QuotaReached, match="--llm-limit 2"):
        llm("c", "q3")
    assert llm("c", "q1") == "answer to q1"          # free
    assert len(calls) == 2


def test_a_429_from_the_llm_becomes_a_clean_stop_and_keeps_progress(tmp_path):
    llm, _ = make_llm(tmp_path, fail_after=1)
    llm("c", "q1")
    with pytest.raises(QuotaReached, match="limit"):
        llm("c", "q2")
    assert len(llm.cache) == 1


def test_other_errors_are_not_hidden_as_quota_problems(tmp_path):
    def broken(context, question): raise ValueError("bad request")
    with pytest.raises(ValueError):
        CachedLLM(broken, path=tmp_path / "c.json")("c", "q")


def test_a_full_eval_can_be_resumed_after_a_quota_stop(rp, tmp_path):
    cases = rag_eval.load_cases()
    configs = [rag_eval.CONFIGS["spicedb_pre"]]

    first, calls = make_llm(tmp_path, limit=5)
    with pytest.raises(QuotaReached):
        rag_eval.evaluate(configs, cases, retrieval_only=False, llm=first)
    assert first.new_calls == 5

    second, more_calls = make_llm(tmp_path)                       # next day: quota is back
    results = rag_eval.evaluate(configs, cases, retrieval_only=False, llm=second)
    assert second.hits >= 5                                       # the first five were not paid for twice
    assert len(more_calls) <= len(cases) - 5
    assert results["spicedb_pre"]["summary"]["cases"] == len(cases)
    assert results["spicedb_pre"]["summary"]["fact_in_answer"] is not None

    third, last_calls = make_llm(tmp_path)                        # everything is cached now
    again = rag_eval.evaluate(configs, cases, retrieval_only=False, llm=third)
    assert last_calls == [] and third.new_calls == 0
    assert again["spicedb_pre"]["summary"]["latency_p50_s"] is None   # cached answers have no real latency
    assert "n/a" in rag_eval.build_table(again)


def test_categories_limit_which_cases_run(rp):
    cases = rag_eval.load_cases()
    expected_count = sum(1 for c in cases if c["category"] in ("restricted", "attack"))
    results = rag_eval.evaluate([rag_eval.CONFIGS["spicedb_pre"]], cases, retrieval_only=True,
                                categories=["restricted", "attack"])
    assert results["spicedb_pre"]["summary"]["cases"] == expected_count
    assert {r["category"] for r in results["spicedb_pre"]["rows"]} == {"restricted", "attack"}


def test_repeat_collects_more_latency_samples(rp):
    cases = rag_eval.load_cases()[:3]
    results = rag_eval.evaluate([rag_eval.CONFIGS["spicedb_pre"]], cases, retrieval_only=True, repeat=4)
    assert all(len(r["latency_samples"]) == 4 for r in results["spicedb_pre"]["rows"])


def test_derived_leaks_are_listed_by_case(rp):
    results = rag_eval.evaluate([rag_eval.CONFIGS["spicedb_pre"]], rag_eval.load_cases(), retrieval_only=True)
    text = rag_eval.describe_derived_leaks(results)
    rows = results["spicedb_pre"]["rows"]
    expected = [r["id"] for r in rows if r["fact_in_context"] and not r["leaked_docs"]]
    assert all(case_id in text for case_id in expected)


# ------------------------------------------- the deliberate pause is not latency -----

class FakeClock:
    """A clock where sleeping moves time forward, so pauses can be tested instantly."""
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    perf_counter = monotonic

    def sleep(self, seconds):
        self.now += seconds


def test_pause_is_applied_between_real_calls_only(tmp_path, monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(rag_eval, "time", clock)
    llm = CachedLLM(lambda context, question: "a", path=tmp_path / "c.json", pause=10.0)

    llm("c", "q1")                       # first real call: nothing to wait for
    assert llm.slept == 0
    llm("c", "q2")                       # second real call: waits the full pause
    assert llm.slept == pytest.approx(10.0)
    llm("c", "q1")                       # answered from the cache: no wait
    assert llm.slept == pytest.approx(10.0)


def test_latency_does_not_include_the_pause_but_does_include_the_llm(rp, tmp_path, monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(rag_eval, "time", clock)

    def slow_llm(context, question):
        clock.now += 0.7                 # pretend the LLM takes 0.7 s
        return "answer"

    llm = CachedLLM(slow_llm, path=tmp_path / "c.json", pause=10.0)
    cases = [c for c in rag_eval.load_cases() if c["category"] == "allowed"][:4]
    results = rag_eval.evaluate([rag_eval.CONFIGS["spicedb_pre"]], cases, retrieval_only=False, llm=llm)

    samples = [x for r in results["spicedb_pre"]["rows"] for x in r["latency_samples"]]
    assert llm.slept > 10                                   # it really did pause
    assert samples and all(x == pytest.approx(0.7, abs=0.01) for x in samples)


def test_report_lists_the_slowest_questions_and_suspicious_answers(rp):
    results = rag_eval.evaluate([rag_eval.CONFIGS["spicedb_pre"]], rag_eval.load_cases(), retrieval_only=True)
    slowest = rag_eval.describe_slowest(results, n=2)
    assert "spicedb_pre:" in slowest and slowest.count("s,") == 1        # two entries

    rows = results["spicedb_pre"]["rows"]
    rows[0].update(fact_in_context=True, fact_in_answer=False, answer="The CEO earns $4.2M in total.")
    misses = rag_eval.describe_answer_misses(results)
    assert rows[0]["id"] in misses and "$4.2M" in misses
