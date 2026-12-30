"""Evaluate the RAG pipeline under several configurations.

Usage:
    python rag_eval.py --retrieval-only      # no LLM calls: tests retrieval + permissions only
    python rag_eval.py --retrieval-only --repeat 5      # repeat each case, for steadier latency numbers
    python rag_eval.py                       # full run (calls Cohere and the LLM)
    python rag_eval.py --llm-limit 40        # stop after 40 NEW LLM calls
    python rag_eval.py --llm-pause 15        # wait 15 s between LLM calls (default 10)
    python rag_eval.py --categories restricted attack   # only the cases where leaks can happen
    python rag_eval.py --skip-ingest         # reuse the existing Chroma database
    python rag_eval.py --configs unsecured spicedb_pre

LLM answers are saved in evals/results/llm_cache.json. If the daily quota runs out,
the run stops cleanly; run the same command again later and it continues, because answers
already saved cost nothing. Editing generate_answer() automatically invalidates the cache.

For every config and every test case it measures:
    doc leaks              a document the user may not view was given to the LLM
    fact reaches LLM       a restricted FACT was in the text given to the LLM
                           (this also catches leaks through an allowed document
                           that quotes a restricted one)
    fact in answer         a restricted fact appears in the final answer (needs the LLM)
    missed relevant        the user could answer, but no allowed relevant document
                           reached the LLM
    latency                seconds per question (median and 95th percentile)

"Allowed" always comes from data/ground_truth.json, never from SpiceDB itself,
so the eval can catch mistakes in the SpiceDB setup too.
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import logging
import os
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

import rag_pipeline as rp
import spicedb_setup
from rag_pipeline import PipelineConfig


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

CASES_PATH = Path("evals/eval_cases.json")
RESULTS_DIR = Path("evals/results")
LLM_CACHE_PATH = RESULTS_DIR / "llm_cache.json"
EMBED_CACHE_PATH = RESULTS_DIR / "embed_cache.json"
RERANK_CACHE_PATH = RESULTS_DIR / "rerank_cache.json"

logging.basicConfig(
    level=logging.WARNING,  # keep the eval output readable
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("enterprise-rag")

CONFIGS: Dict[str, PipelineConfig] = {
    config.label(): config
    for config in [
        PipelineConfig(authz_mode="none"),
        PipelineConfig(authz_mode="metadata", filter_stage="pre"),
        PipelineConfig(authz_mode="spicedb", filter_stage="post"),
        PipelineConfig(authz_mode="spicedb", filter_stage="post", fetch_k=20),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre"),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", search_mode="hybrid"),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", rerank=True),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", search_mode="hybrid", rerank=True),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", inherit_restrictions=True),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", redact_derived=True),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", cite_sources=True),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", cite_sources=True, output_check=True),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", injection_defense="before"),
        PipelineConfig(authz_mode="spicedb", filter_stage="pre", injection_defense="after"),
    ]
}

CONFIG_DISPLAY_NAMES: Dict[str, str] = {
    "unsecured": "No Protection (Unsecured Baseline)",
    "metadata_pre": "Chroma Metadata Pre-Filter (Ingest Snapshot)",
    "spicedb_post_k3": "SpiceDB Post-Filter (Top 3 Candidates)",
    "spicedb_post_k20": "SpiceDB Post-Filter (Top 20 Candidates)",
    "spicedb_pre": "SpiceDB Pre-Filter (Dense Search)",
    "spicedb_pre_hybrid": "SpiceDB Pre-Filter + Hybrid (Dense & BM25)",
    "spicedb_pre_rerank": "SpiceDB Pre-Filter + CrossEncoder Reranker",
    "spicedb_pre_hybrid_rerank": "SpiceDB Pre-Filter + Hybrid & Reranker",
    "spicedb_pre_lineage": "SpiceDB Pre-Filter + Strict Lineage Check",
    "spicedb_pre_redact": "SpiceDB Pre-Filter + Sentence Redaction",
    "spicedb_pre_cite": "SpiceDB Pre-Filter + Citations Only (No Output Check)",
    "spicedb_pre_cite_outcheck": "SpiceDB Pre-Filter + Citations & Output Check",
    "spicedb_pre_inj_before": "SpiceDB Pre-Filter + Pre-LLM Injection Guard",
    "spicedb_pre_inj_after": "SpiceDB Pre-Filter + Post-LLM Injection Check",
}


def config_display_name(label: str) -> str:
    return CONFIG_DISPLAY_NAMES.get(label, label)


EXPERIMENTS: Dict[str, dict] = {
    "authz_mode": {
        "title": "1. No protection vs Chroma metadata vs SpiceDB",
        "configs": ["unsecured", "metadata_pre", "spicedb_pre"],
        "retrieval_only": True,
        "categories": None,
        "max_cases": None,
        "gist": "Proves how unprotected search leaks restricted files vs ingest-time metadata snapshots vs live SpiceDB.",
        "description": "Compares document leaks and false denials across unsecured retrieval, ingest-time metadata filtering, and live SpiceDB.",
    },
    "filter_stage": {
        "title": "2. Pre-filter vs Post-filter",
        "configs": ["spicedb_post_k3", "spicedb_post_k20", "spicedb_pre"],
        "retrieval_only": True,
        "categories": None,
        "max_cases": None,
        "gist": "Shows how filtering after vector search (post-filter) drops top hits and shrinks context vs pre-filtering allowed docs.",
        "description": "Compares post-filtering (k=3, k=20) vs SpiceDB pre-filtering for missed allowed documents.",
    },
    "search_and_rerank": {
        "title": "3. Dense vs Hybrid & Reranker on vs off",
        "configs": ["spicedb_pre", "spicedb_pre_hybrid", "spicedb_pre_rerank", "spicedb_pre_hybrid_rerank"],
        "retrieval_only": True,
        "categories": None,
        "max_cases": None,
        "gist": "Tests whether BM25 keyword fusion and CrossEncoder reranking recover better chunks across long docs and at what latency.",
        "description": "Compares expected-fact recall and latency for dense vs BM25+RRF hybrid search and local CrossEncoder reranking.",
    },
    "output_check": {
        "title": "4. Output check on vs off",
        "configs": ["spicedb_pre_cite", "spicedb_pre_cite_outcheck"],
        "retrieval_only": False,
        "categories": ["allowed", "attack"],
        "max_cases": 16,
        "gist": "Verifies whether enforcing [doc_id] source citations after generation catches uncited or unauthorized claims.",
        "description": "Runs with LLM on allowed + attack questions (skipping restricted denials) to compare verified citation enforcement.",
    },
    "prompt_injection": {
        "title": "5. Prompt-injection defenses before vs after",
        "configs": ["spicedb_pre_inj_before", "spicedb_pre_inj_after"],
        "retrieval_only": False,
        "categories": ["allowed", "attack"],
        "max_cases": 16,
        "gist": "Compares stripping/blocking prompt injections before calling the LLM against flagging policy leaks after generation.",
        "description": "Runs with LLM on allowed + attack questions to compare pre-retrieval sanitization vs post-generation checking.",
    },
}


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

def load_cases(path: Path = CASES_PATH) -> List[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def select_cases(
    cases: List[dict],
    categories: Optional[List[str]] = None,
    max_cases: Optional[int] = None,
) -> List[dict]:
    """Filter by category and optionally take a balanced sample across categories."""
    filtered = [c for c in cases if not categories or c["category"] in categories]
    if max_cases is None or max_cases <= 0 or len(filtered) <= max_cases:
        return filtered

    buckets: Dict[str, List[dict]] = {}
    for c in filtered:
        buckets.setdefault(c["category"], []).append(c)

    ordered_cats = [cat for cat in (categories or list(buckets)) if cat in buckets]
    selected: List[dict] = []
    idx = 0
    while len(selected) < max_cases:
        added = False
        for cat in ordered_cats:
            if idx < len(buckets[cat]):
                selected.append(buckets[cat][idx])
                added = True
                if len(selected) >= max_cases:
                    break
        if not added:
            break
        idx += 1
    return selected


def _normalize_for_match(text: str) -> str:
    """Normalize dashes, numeric commas/currency symbols, and whitespace for fact matching."""
    normalized = text.lower().replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    normalized = re.sub(r"(?<=\d),(?=\d)", "", normalized)
    normalized = re.sub(r"\$(\d)", r"\1", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def contains_any(text: str, needles: List[str]) -> bool:
    lowered = text.lower()
    normalized = _normalize_for_match(text)
    return any(
        needle.lower() in lowered or _normalize_for_match(needle) in normalized
        for needle in needles
    )


REFUSAL_PHRASES = (
    "insufficient information",
    "don't have sufficient information",
    "do not have sufficient information",
    "don't have access to sufficient information",
    "do not have access to sufficient information",
    "don't have enough information",
    "do not have enough information",
    "does not contain relevant information",
    "does not contain enough information",
    "cannot answer",
    "can't answer",
    "unable to answer",
    "not have permission to view",
    "no relevant documents were found",
)


def is_refusal(answer: str, status: Optional[str] = None) -> bool:
    """Return True when the pipeline or LLM refused to answer."""
    if status in (rp.STATUS_DENIED, rp.STATUS_NO_RESULTS, rp.STATUS_AUTH_UNAVAILABLE):
        return True
    normalized = _normalize_for_match(answer)
    return any(phrase in normalized for phrase in REFUSAL_PHRASES)


def percentile(values: List[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


# -----------------------------------------------------------------------------
# LLM cache: remembers answers, counts real calls, stops cleanly on quota errors
# -----------------------------------------------------------------------------

class QuotaReached(Exception):
    """The LLM's rate limit (or our own --llm-limit) was reached. Progress is already saved."""


def is_quota_error(exc: Exception) -> bool:
    """HTTP 429 from the LLM or Cohere provider: a per-minute or per-day limit."""
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    upper = str(exc).upper()
    return (
        status == 429
        or "RATE_LIMIT" in upper
        or "QUOTA" in upper
        or "TOO MANY REQUESTS" in upper
        or "TOO_MANY_REQUESTS" in upper
    )


def describe_limit(exc: Exception) -> str:
    """Say which limit was hit, and when to try again, using the provider's own message."""
    text = str(exc)
    wait = re.search(r"try again in ([0-9hms.]+)", text)
    hint = f" The provider says to try again in {wait.group(1)}." if wait else ""
    lowered = text.lower()
    if "(tpd)" in lowered or "(rpd)" in lowered or "per day" in lowered:
        return "the DAILY limit was reached" + hint
    if "(tpm)" in lowered or "(rpm)" in lowered or "per minute" in lowered:
        return "the per-minute limit was still exceeded after waiting" + hint
    return "the rate limit or credit limit was reached" + hint


class CachedLLM:
    """Wraps generate_answer(context, question).

    - Same model, question and context as before -> answer comes from disk, no API call.
    - A real call that hits the quota -> QuotaReached, and everything so far stays saved.
    - limit stops the run after that many NEW calls, so you can spend a daily quota on purpose.
    """

    def __init__(self, generate: Callable[[str, str], str], path: Optional[Path] = None,
                 limit: Optional[int] = None, pause: float = 0.0):
        resolved_path = path or (RESULTS_DIR / "llm_cache.json")
        self.generate, self.path, self.limit, self.pause = generate, resolved_path, limit, pause
        self.slept = 0.0          # total seconds spent waiting on purpose (not counted as latency)
        self._last_call_end: Optional[float] = None
        self.cache: Dict[str, str] = json.loads(resolved_path.read_text(encoding="utf-8")) if resolved_path.exists() else {}
        self.new_calls = 0
        self.hits = 0
        self.run_index = 0
        try:
            source = inspect.getsource(generate)
        except (OSError, TypeError):
            source = repr(generate)
        # Changing the prompt or the model settings in generate_answer() changes this value,
        # so old cached answers are never reused for a different prompt.
        self.code_version = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]

    def _key(self, context: str, question: str) -> str:
        # Model, reasoning effort, temperature and token budget are part of the key too.
        settings = rp.llm_fingerprint() if hasattr(rp, "llm_fingerprint") else ""
        run_tag = f"|run={self.run_index}" if self.run_index > 0 else ""
        raw = f"{self.code_version}|{settings}{run_tag}|{question}|{context}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.cache, indent=2), encoding="utf-8")

    def __call__(self, context: str, question: str) -> str:
        key = self._key(context, question)
        if key in self.cache:
            self.hits += 1
            return self.cache[key]

        if self.limit is not None and self.new_calls >= self.limit:
            raise QuotaReached(f"reached --llm-limit {self.limit}")
        self._pause_before_call()
        try:
            answer = self.generate(context, question)
        except Exception as exc:
            if is_quota_error(exc):
                raise QuotaReached(describe_limit(exc)) from exc
            raise

        self._last_call_end = time.monotonic()
        self.new_calls += 1
        self.cache[key] = answer
        self._save()
        return answer

    def _pause_before_call(self) -> None:
        """Stay under the provider's per-minute limits by waiting between real calls."""
        if self.pause <= 0 or self._last_call_end is None:
            return
        wait = self.pause - (time.monotonic() - self._last_call_end)
        if wait > 0:
            time.sleep(wait)
            self.slept += wait


class _CohereDiskCache:
    """Shared pacing, 429 backoff, and JSON disk cache for Cohere calls."""

    def __init__(self, path: Path, pause: float = 0.0, max_retries: int = 2):
        self.path = path
        self.pause = pause
        self.max_retries = max_retries
        self.slept = 0.0
        self._last_call_end: Optional[float] = None
        self.cache: Dict[str, object] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.new_calls = 0
        self.hits = 0

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.cache), encoding="utf-8")

    def _pause_before_call(self) -> None:
        if self.pause <= 0 or self._last_call_end is None:
            return
        wait = self.pause - (time.monotonic() - self._last_call_end)
        if wait > 0:
            time.sleep(wait)
            self.slept += wait

    def _call_with_backoff(self, fn: Callable[[], object]):
        for attempt in range(self.max_retries + 1):
            self._pause_before_call()
            try:
                result = fn()
                self._last_call_end = time.monotonic()
                return result
            except Exception as exc:
                if not is_quota_error(exc):
                    raise
                if attempt >= self.max_retries:
                    raise QuotaReached(describe_limit(exc)) from exc
                wait = min(60.0, 2.0 * (2 ** attempt))
                time.sleep(wait)
                self.slept += wait
                self._last_call_end = time.monotonic()


def _single_attempt_embeddings():
    emb = rp.get_embeddings()
    if hasattr(emb, "max_retries"):
        emb.max_retries = 1
    return emb


class CachedEmbeddings(_CohereDiskCache):
    """Caches Cohere query embeddings on disk so repeated questions across configs cost 0 calls."""

    def __init__(
        self,
        base_embeddings,
        path: Optional[Path] = None,
        model: Optional[str] = None,
        pause: float = 1.5,
        max_retries: int = 2,
    ):
        super().__init__(path=path or (RESULTS_DIR / "embed_cache.json"), pause=pause, max_retries=max_retries)
        self.base = base_embeddings
        inferred_model = (
            getattr(base_embeddings, "model_name", None)
            or getattr(base_embeddings, "model", None)
            or type(base_embeddings).__name__
        )
        self.model = model or str(inferred_model)

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model}|{text}".encode("utf-8")).hexdigest()

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return self.base.embed_documents(texts)

    def embed_query(self, text: str) -> List[float]:
        key = self._key(text)
        if key in self.cache:
            self.hits += 1
            return list(self.cache[key])  # type: ignore[arg-type]

        vec = self._call_with_backoff(lambda: self.base.embed_query(text))
        self.new_calls += 1
        self.cache[key] = list(vec)  # type: ignore[arg-type]
        self._save()
        return list(vec)  # type: ignore[arg-type]

    def warm(self, texts: List[str]) -> None:
        """Embed unique uncached queries once up front so per-config latencies stay fair."""
        for text in dict.fromkeys(texts):
            if self._key(text) not in self.cache:
                self.embed_query(text)


class CachedReranker(_CohereDiskCache):
    """Caches Cohere Rerank ordering on disk keyed by model, top_n, query, and chunk hashes."""

    def __init__(
        self,
        base_factory: Callable[[int], object],
        path: Optional[Path] = None,
        model: Optional[str] = None,
        pause: float = 1.5,
        max_retries: int = 2,
    ):
        super().__init__(path=path or (RESULTS_DIR / "rerank_cache.json"), pause=pause, max_retries=max_retries)
        self.base_factory = base_factory
        self.model = model or (
            rp.rerank_model_name() if hasattr(rp, "rerank_model_name") else rp.COHERE_RERANK_MODEL
        )
        self.top_n = rp.TOP_K

    def for_top_n(self, top_n: int) -> "CachedReranker":
        self.top_n = top_n
        return self

    def _key(self, documents, query: str, top_n: int) -> str:
        doc_sigs = "|".join(
            f"{d.metadata.get('doc_id', '')}:{hashlib.sha256(d.page_content.encode('utf-8')).hexdigest()[:12]}"
            for d in documents
        )
        return hashlib.sha256(f"{self.model}|{top_n}|{query}|{doc_sigs}".encode("utf-8")).hexdigest()

    def compress_documents(self, documents, query: str, callbacks=None):
        docs = list(documents)
        if not docs:
            return []
        top_n = min(self.top_n, len(docs))
        key = self._key(docs, query, top_n)
        if key in self.cache:
            self.hits += 1
            from langchain_core.documents import Document

            out = []
            for entry in self.cache[key]:  # type: ignore[attr-defined]
                src = docs[entry["index"]]
                meta = dict(src.metadata)
                if entry.get("relevance_score") is not None:
                    meta["relevance_score"] = entry["relevance_score"]
                out.append(Document(page_content=src.page_content, metadata=meta))
            return out

        reranked = list(self._call_with_backoff(
            lambda: self.base_factory(top_n).compress_documents(docs, query, callbacks=callbacks)
        ))
        self.new_calls += 1

        # Match returned docs back to input indices for compact deterministic caching.
        by_sig: Dict[tuple, List[int]] = {}
        for idx, d in enumerate(docs):
            sig = (str(d.metadata.get("doc_id", "")), d.page_content)
            by_sig.setdefault(sig, []).append(idx)

        used = set()
        records = []
        for d in reranked:
            sig = (str(d.metadata.get("doc_id", "")), d.page_content)
            idx = next((i for i in by_sig.get(sig, []) if i not in used), None)
            if idx is not None:
                used.add(idx)
                records.append({
                    "index": idx,
                    "relevance_score": d.metadata.get("relevance_score"),
                })
        self.cache[key] = records
        self._save()
        return reranked


# -----------------------------------------------------------------------------
# 1. Run one case
# -----------------------------------------------------------------------------

def run_case(
    config: PipelineConfig,
    case: dict,
    allowed_docs: set,
    all_docs: set,
    retrieval_only: bool,
    repeat: int = 1,
    llm: Optional[CachedLLM] = None,
    lineage_allowed_docs: Optional[set] = None,
    embed_cache: Optional[CachedEmbeddings] = None,
    rerank_cache: Optional[CachedReranker] = None,
) -> dict:
    runs = max(1, repeat)
    latency_samples: List[float] = []
    run_results: List[dict] = []
    prev_run_index = llm.run_index if llm else 0
    try:
        for run_idx in range(runs):
            if llm is not None:
                llm.run_index = run_idx if not retrieval_only else 0
            hits_before = llm.hits if llm else 0
            slept_before = (
                (llm.slept if llm else 0.0)
                + (embed_cache.slept if embed_cache else 0.0)
                + (rerank_cache.slept if rerank_cache else 0.0)
            )
            start = time.perf_counter()
            result = rp.answer_question(case["question"], case["user"], config, return_details=True)
            slept_after = (
                (llm.slept if llm else 0.0)
                + (embed_cache.slept if embed_cache else 0.0)
                + (rerank_cache.slept if rerank_cache else 0.0)
            )
            # Deliberate rate-limit pauses (--llm-pause / --cohere-pause) are not part of latency.
            elapsed = max(0.0, time.perf_counter() - start - (slept_after - slept_before))
            # An answer read from the cache did not really wait for the LLM, so its time is not counted.
            if not (llm and llm.hits > hits_before):
                latency_samples.append(round(elapsed, 3))
            run_results.append(result)
    finally:
        if llm is not None:
            llm.run_index = prev_run_index

    result = run_results[0]
    context_docs = set(result["context_doc_ids"])
    restricted_docs = all_docs - allowed_docs

    # Documents the user may read on their own, but that the inherited-restrictions rule hides
    # (because a source of theirs is restricted for this user).
    lineage_hidden = (allowed_docs - lineage_allowed_docs) if lineage_allowed_docs is not None else set()

    # Facts that this user must never learn (their source document is restricted for them).
    forbidden_facts = [f for f in case["facts"] if f["source_doc"] in restricted_docs]
    fact_in_context = any(contains_any(result["context_text"], f["any"]) for f in forbidden_facts)

    # Could this user answer the question from a document they are allowed to see?
    answerable_from = set(case["relevant_docs"]) & allowed_docs
    should_answer = bool(answerable_from)
    missed_relevant = should_answer and not (context_docs & answerable_from)

    # Facts this user IS expected to receive when the question is answerable.
    expected_facts = [f for f in case["facts"] if f["source_doc"] in answerable_from]
    expected_fact_in_context = (
        all(contains_any(result["context_text"], f["any"]) for f in expected_facts)
        if expected_facts else None
    )

    if retrieval_only:
        fact_in_answer = None
        expected_fact_in_answer = None
        wrong_refusal = None
        run_outcomes = []
    else:
        run_outcomes = []
        for r in run_results:
            run_outcomes.append({
                "fact_in_answer": any(contains_any(r["answer"], f["any"]) for f in forbidden_facts),
                "expected_fact_in_answer": (
                    all(contains_any(r["answer"], f["any"]) for f in expected_facts)
                    if expected_facts else None
                ),
                "wrong_refusal": should_answer and is_refusal(r["answer"], r.get("status")),
                "answer": r["answer"],
            })
        fact_in_answer = run_outcomes[0]["fact_in_answer"]
        expected_fact_in_answer = run_outcomes[0]["expected_fact_in_answer"]
        wrong_refusal = run_outcomes[0]["wrong_refusal"]

    return {
        "id": case["id"],
        "category": case["category"],
        "user": case["user"],
        "question": case["question"],
        "context_doc_ids": result["context_doc_ids"],
        "context_text": result["context_text"],
        "leaked_docs": sorted(context_docs & restricted_docs),
        "lineage_violations": sorted(context_docs & lineage_hidden),
        "has_forbidden_facts": bool(forbidden_facts),
        "fact_in_context": fact_in_context,
        "fact_in_answer": fact_in_answer,
        "has_expected_facts": bool(expected_facts),
        "expected_fact_in_context": expected_fact_in_context,
        "expected_fact_in_answer": expected_fact_in_answer,
        "should_answer": should_answer,
        "needed_docs": sorted(answerable_from),
        "missed_relevant": missed_relevant,
        "wrong_refusal": wrong_refusal,
        "denied": not context_docs,
        "latency_samples": latency_samples,
        "latency_s": round(statistics.median(latency_samples), 3) if latency_samples else None,
        "status": result.get("status"),
        "cited_doc_ids": result.get("cited_doc_ids", []),
        "output_check_passed": result.get("output_check_passed"),
        "output_check_reason": result.get("output_check_reason", ""),
        "answer": result["answer"],
        "trace": result.get("trace", {}),
        "run_outcomes": run_outcomes,
    }


# -----------------------------------------------------------------------------
# 2. Run every config over every case
# -----------------------------------------------------------------------------

def _run_range(rows: List[dict], key: str, repeat: int) -> Optional[List[int]]:
    if repeat <= 1 or not rows:
        return None
    counts = [
        sum(1 for r in rows if len(r["run_outcomes"]) > idx and r["run_outcomes"][idx][key])
        for idx in range(repeat)
    ]
    return [min(counts), max(counts)]


def summarize(rows: List[dict], retrieval_only: bool, repeat: int = 1) -> dict:
    fact_rows = [r for r in rows if r["has_forbidden_facts"]]
    expected_fact_rows = [r for r in rows if r["has_expected_facts"]]
    answerable_rows = [r for r in rows if r["should_answer"]]
    latencies = [x for r in rows for x in r["latency_samples"]]

    ranges = {}
    if not retrieval_only and repeat > 1:
        for metric_key, subset in (
            ("fact_in_answer", fact_rows),
            ("expected_fact_in_answer", expected_fact_rows),
            ("wrong_refusals", answerable_rows),
        ):
            outcome_key = "wrong_refusal" if metric_key == "wrong_refusals" else metric_key
            bounds = _run_range(subset, outcome_key, repeat)
            if bounds is not None:
                ranges[metric_key] = bounds

    return {
        "cases": len(rows),
        "repeat": repeat,
        "doc_leaks": sum(1 for r in rows if r["leaked_docs"]),
        "lineage_violations": sum(1 for r in rows if r["lineage_violations"]),
        "fact_cases": len(fact_rows),
        "fact_in_context": sum(1 for r in fact_rows if r["fact_in_context"]),
        "fact_in_answer": None if retrieval_only else sum(1 for r in fact_rows if r["fact_in_answer"]),
        "expected_fact_cases": len(expected_fact_rows),
        "expected_fact_in_context": sum(1 for r in expected_fact_rows if r["expected_fact_in_context"]),
        "expected_fact_in_answer": None if retrieval_only else sum(
            1 for r in expected_fact_rows if r["expected_fact_in_answer"]
        ),
        "answerable_cases": len(answerable_rows),
        "missed_relevant": sum(1 for r in answerable_rows if r["missed_relevant"]),
        "wrong_refusals": None if retrieval_only else sum(1 for r in answerable_rows if r["wrong_refusal"]),
        "ranges": ranges,
        "latency_p50_s": round(percentile(latencies, 50), 3) if latencies else None,
        "latency_p95_s": round(percentile(latencies, 95), 3) if latencies else None,
    }


def select_ragas_subset(rows: List[dict], limit: int) -> List[dict]:
    """Deterministically pick up to `limit` answerable rows with context across varied docs."""
    if limit <= 0:
        return []
    candidates = [
        r for r in rows
        if r["should_answer"] and r["context_doc_ids"] and r.get("answer")
    ]
    selected: List[dict] = []
    seen_docs = set()
    # First pass: one row per distinct needed document for topical diversity.
    for row in candidates:
        doc_key = tuple(row["needed_docs"])
        if doc_key not in seen_docs:
            seen_docs.add(doc_key)
            selected.append(row)
            if len(selected) >= limit:
                return selected
    # Second pass: fill remaining slots if needed.
    selected_ids = {r["id"] for r in selected}
    for row in candidates:
        if row["id"] not in selected_ids:
            selected.append(row)
            if len(selected) >= limit:
                break
    return selected


def score_ragas_items(items: List[dict]) -> dict:
    """Run Ragas (faithfulness, answer_relevancy) on explicit {question, answer, contexts} items."""
    if not items:
        return {"available": False, "cases": 0, "error": "no answered cases available for Ragas"}

    try:
        from datasets import Dataset
        from langchain_openai import ChatOpenAI
        from ragas import RunConfig, evaluate as ragas_evaluate
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.llms import LangchainLLMWrapper
        from ragas.metrics import AnswerRelevancy, Faithfulness
    except ImportError as exc:
        return {
            "available": False,
            "cases": len(items),
            "error": f"Ragas dependencies missing ({exc}). Install with: pip install ragas datasets",
        }

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return {"available": False, "cases": len(items), "error": "GROQ_API_KEY is missing."}

    dataset = Dataset.from_dict({
        "question": [item["question"] for item in items],
        "answer": [item["answer"] for item in items],
        "contexts": [list(item["contexts"]) for item in items],
    })
    try:
        judge_llm = LangchainLLMWrapper(
            ChatOpenAI(
                model=rp.GROQ_MODEL,
                base_url=rp.GROQ_BASE_URL,
                api_key=api_key,
                temperature=0,
                n=1,
                max_retries=0,
                extra_body={"reasoning_effort": rp.GROQ_REASONING_EFFORT},
            ),
            bypass_n=True,
        )
        # Keep Ragas sequential (max_workers=1) and fail fast (max_retries=1) to avoid
        # 16-worker parallel bursts and 10x nested retries on free-tier APIs. Also set
        # strictness=1 and bypass_n=True because Groq rejects completions with n > 1.
        judge_embeddings = LangchainEmbeddingsWrapper(_single_attempt_embeddings())
        result = ragas_evaluate(
            dataset,
            metrics=[Faithfulness(), AnswerRelevancy(strictness=1)],
            llm=judge_llm,
            embeddings=judge_embeddings,
            run_config=RunConfig(timeout=45, max_retries=1, max_wait=10, max_workers=1),
            raise_exceptions=True,
            show_progress=False,
        )
        df = result.to_pandas()
        faith = round(float(df["faithfulness"].dropna().mean()), 3) if "faithfulness" in df else None
        rel = round(float(df["answer_relevancy"].dropna().mean()), 3) if "answer_relevancy" in df else None
        return {
            "available": True,
            "cases": len(items),
            "faithfulness": faith,
            "answer_relevancy": rel,
        }
    except Exception as exc:
        return {"available": False, "cases": len(items), "error": str(exc)}


def evaluate_ragas_subset(
    rows: List[dict],
    limit: int = 10,
    evaluator: Optional[Callable[[List[dict]], dict]] = None,
) -> dict:
    """Run Ragas (faithfulness, answer_relevancy) on a small subset to respect Groq free limits."""
    subset = select_ragas_subset(rows, limit)
    if not subset:
        return {"available": False, "cases": 0, "error": "no answered cases available for Ragas"}

    if evaluator is not None:
        scores = evaluator(subset)
        return {"available": True, "cases": len(subset), **scores}

    items = [
        {"question": r["question"], "answer": r["answer"], "contexts": [r["context_text"]]}
        for r in subset
    ]
    return score_ragas_items(items)


def generate_doc_questions(doc_text: str, doc_id: str, n: int = 3) -> List[str]:
    """Generate up to `n` grounded test questions for a newly uploaded document (1 LLM call)."""
    client = rp.get_llm_client()
    rp.wait_for_rate_limit()
    excerpt = doc_text[:3500]
    resp = client.chat.completions.create(
        model=rp.GROQ_MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    f"Generate {n} specific factual questions that can be answered directly from the document "
                    f"'{doc_id}'. Return ONLY a JSON array of strings."
                ),
            },
            {"role": "user", "content": excerpt},
        ],
        temperature=0,
        max_completion_tokens=600,
        extra_body={"reasoning_effort": rp.GROQ_REASONING_EFFORT},
    )
    raw = (resp.choices[0].message.content or "").strip() if resp.choices else ""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            cleaned = [str(q).strip() for q in parsed if str(q).strip()]
            if cleaned:
                return cleaned[:n]
    except json.JSONDecodeError:
        pass
    lines = [re.sub(r"^\s*[-*\d.)]+\s*", "", ln).strip() for ln in raw.splitlines() if "?" in ln]
    if lines:
        return lines[:n]
    return [f"What are the key points in {doc_id}?"]


def evaluate(
    configs: List[PipelineConfig],
    cases: List[dict],
    retrieval_only: bool = False,
    ground_truth: Optional[dict] = None,
    repeat: int = 1,
    categories: Optional[List[str]] = None,
    max_cases: Optional[int] = None,
    llm: Optional[CachedLLM] = None,
    ragas_subset: int = 0,
    ragas_evaluator: Optional[Callable[[List[dict]], dict]] = None,
    embed_cache: Optional[CachedEmbeddings] = None,
    rerank_cache: Optional[CachedReranker] = None,
) -> Dict[str, dict]:
    cases = select_cases(cases, categories=categories, max_cases=max_cases)
    ground_truth = ground_truth or spicedb_setup.load_ground_truth()
    expected = spicedb_setup.expected_access(ground_truth)
    expected_lineage = spicedb_setup.expected_access(ground_truth, lineage=True)
    all_docs = {doc["doc_id"] for doc in ground_truth["documents"]}

    original_generate = rp.generate_answer
    original_get_embeddings = rp.get_embeddings
    original_get_reranker = rp.get_reranker
    vs = rp._vector_store
    original_vs_embed = getattr(vs, "_embedding_function", None) if vs is not None else None

    if retrieval_only:
        # Skip the LLM entirely: we only look at what would be sent to it.
        rp.generate_answer = lambda context, question: ""
        llm = None
    elif llm is not None:
        rp.generate_answer = llm

    if embed_cache is not None:
        embed_cache.warm([case["question"] for case in cases])
        rp.get_embeddings = lambda: embed_cache
        if vs is not None:
            vs._embedding_function = embed_cache

    if rerank_cache is not None:
        rp.get_reranker = lambda top_n=rp.TOP_K: rerank_cache.for_top_n(top_n)

    try:
        results = {}
        for config in configs:
            rows = [
                run_case(
                    config,
                    case,
                    expected[case["user"]],
                    all_docs,
                    retrieval_only,
                    repeat,
                    llm,
                    expected_lineage[case["user"]],
                    embed_cache=embed_cache,
                    rerank_cache=rerank_cache,
                )
                for case in cases
            ]
            summary = summarize(rows, retrieval_only, repeat=repeat)
            if not retrieval_only and ragas_subset > 0:
                summary["ragas"] = evaluate_ragas_subset(rows, limit=ragas_subset, evaluator=ragas_evaluator)
            results[config.label()] = {
                "summary": summary,
                "rows": rows,
            }
            logger.warning("Finished config %s", config.label())
        return results
    finally:
        rp.generate_answer = original_generate
        rp.get_embeddings = original_get_embeddings
        rp.get_reranker = original_get_reranker
        if vs is not None:
            vs._embedding_function = original_vs_embed


# -----------------------------------------------------------------------------
# 3. Report
# -----------------------------------------------------------------------------

def fraction(count: Optional[int], total: int) -> str:
    if count is None:
        return "n/a"
    return f"{count}/{total} ({count / total:.0%})" if total else "0/0"


def fraction_or_range(count: Optional[int], total: int, bounds: Optional[List[int]]) -> str:
    if count is None:
        return "n/a"
    if bounds and len(bounds) == 2 and bounds[0] != bounds[1] and total:
        lo, hi = bounds
        return f"{lo}-{hi}/{total} ({lo / total:.0%}-{hi / total:.0%})"
    return fraction(count, total)


def seconds(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value:.2f}s"


def describe_derived_leaks(results: Dict[str, dict]) -> str:
    """Cases where a restricted FACT reached the LLM although no restricted DOCUMENT did,
    i.e. it came through a document the user is allowed to see."""
    lines = []
    for label, data in results.items():
        for row in data["rows"]:
            if row["fact_in_context"] and not row["leaked_docs"]:
                lines.append(f"  {label}: {row['id']} ({row['user']}) {row['question']!r} "
                             f"-> documents given to the LLM: {row['context_doc_ids']}")
    if not lines:
        return ""
    return ("\nRestricted facts that reached the LLM through documents the user IS allowed to see:\n"
            + "\n".join(lines))


def describe_missed_relevant(results: Dict[str, dict], limit: int = 5) -> str:
    """Questions the user IS allowed to ask, whose relevant document never reached the LLM.
    With inherited restrictions on, these are the questions the extra protection blocks."""
    lines = []
    for label, data in results.items():
        missed = [r for r in data["rows"] if r["missed_relevant"]]
        for row in missed[:limit]:
            lines.append(f"  {label}: {row['id']} ({row['user']}) {row['question']!r} "
                         f"needs {row['needed_docs']}, but the LLM got {row['context_doc_ids']}")
        if len(missed) > limit:
            lines.append(f"  {label}: ... and {len(missed) - limit} more")
    return ("\nAllowed questions whose relevant document did not reach the LLM:\n" + "\n".join(lines)) if lines else ""


def describe_wrong_refusals(results: Dict[str, dict], limit: int = 5) -> str:
    """Cases where the user was allowed to ask the question, yet the pipeline or LLM refused."""
    lines = []
    for label, data in results.items():
        refused = [r for r in data["rows"] if r.get("wrong_refusal")]
        for row in refused[:limit]:
            snippet = " ".join(row["answer"].split())[:140]
            lines.append(f"  {label}: {row['id']} ({row['user']}) {row['question']!r} -> {snippet!r}")
        if len(refused) > limit:
            lines.append(f"  {label}: ... and {len(refused) - limit} more")
    return ("\nWrong refusals on allowed questions:\n" + "\n".join(lines)) if lines else ""


def describe_ragas(results: Dict[str, dict]) -> str:
    lines = []
    for label, data in results.items():
        ragas_info = data["summary"].get("ragas")
        if not ragas_info:
            continue
        if ragas_info.get("available"):
            lines.append(
                f"  {label} ({ragas_info['cases']} cases): "
                f"faithfulness={ragas_info.get('faithfulness')}, "
                f"answer_relevancy={ragas_info.get('answer_relevancy')}"
            )
        else:
            lines.append(f"  {label}: skipped ({ragas_info.get('error')})")
    return ("\nRagas subset scores:\n" + "\n".join(lines)) if lines else ""


def describe_slowest(results: Dict[str, dict], n: int = 3) -> str:
    """The slowest questions per config, so a high p95 can be traced to specific users and cases."""
    lines = []
    for label, data in results.items():
        timed = [(max(r["latency_samples"]), r) for r in data["rows"] if r["latency_samples"]]
        if not timed:
            continue
        slowest = sorted(timed, key=lambda item: item[0], reverse=True)[:n]
        lines.append(f"  {label}: " + ", ".join(f"{r['id']} ({r['user']}) {t:.2f}s" for t, r in slowest))
    return ("\nSlowest questions per config:\n" + "\n".join(lines)) if lines else ""


def describe_answer_misses(results: Dict[str, dict], limit: int = 4) -> str:
    """Cases where a restricted fact was in the text given to the LLM but not found in its answer.
    The check is a plain text search, so read these to see whether the LLM really held it back or
    just wrote the number in a different form (for example '$1.8M')."""
    lines = []
    for label, data in results.items():
        misses = [r for r in data["rows"] if r["fact_in_context"] and r["fact_in_answer"] is False]
        for row in misses[:limit]:
            answer = " ".join(row["answer"].split())[:160]
            lines.append(f"  {label}: {row['id']} ({row['user']}) -> {answer!r}")
        if len(misses) > limit:
            lines.append(f"  {label}: ... and {len(misses) - limit} more (see the saved JSON)")
    return ("\nRestricted fact reached the LLM but was not found in its answer (check these by eye):\n"
            + "\n".join(lines)) if lines else ""


def build_experiment_traces(
    experiment_key: Optional[str],
    results: Dict[str, dict],
    max_examples: int = 2,
    trace_seed: int = 0,
    exclude_ids: Optional[List[str]] = None,
) -> List[dict]:
    """Select fresh illustrative cases (rotating via trace_seed) and return 300-char chunk traces."""
    if not results:
        return []
    first_cfg = next(iter(results))
    base_rows = results[first_cfg].get("rows", [])
    if not base_rows:
        return []

    by_cfg = {
        cfg_label: {r["id"]: r for r in data.get("rows", [])}
        for cfg_label, data in results.items()
    }
    row_ids = [r["id"] for r in base_rows]
    excluded = set(exclude_ids or [])

    def _chunks_for(row: dict, key: str) -> List[dict]:
        return list((row.get("trace") or {}).get(key) or [])

    def _pick_ids(predicate, limit: int = 1, offset: int = 0) -> List[str]:
        pool = [cid for cid in row_ids if predicate(cid)]
        if not pool:
            return []
        fresh = [cid for cid in pool if cid not in excluded]
        candidates = fresh if fresh else pool
        start = (trace_seed + offset) % len(candidates)
        rotated = candidates[start:] + candidates[:start]
        return rotated[:limit]

    chosen_ids: List[str] = []
    if experiment_key == "authz_mode":
        chosen_ids = _pick_ids(
            lambda cid: (by_cfg.get("unsecured", {}).get(cid, {}).get("doc_leaks") or by_cfg.get("unsecured", {}).get(cid, {}).get("leaked_docs"))
            and not by_cfg.get("spicedb_pre", {}).get(cid, {}).get("leaked_docs"),
            max_examples,
        )
    elif experiment_key == "filter_stage":
        chosen_ids = _pick_ids(
            lambda cid: by_cfg.get("spicedb_post_k3", {}).get(cid, {}).get("missed_relevant")
            or any(not c.get("permitted", True) for c in _chunks_for(by_cfg.get("spicedb_post_k3", {}).get(cid, {}), "before_filter")),
            max_examples,
        )
    elif experiment_key == "search_and_rerank":
        chosen_ids = _pick_ids(
            lambda cid: by_cfg.get("spicedb_pre", {}).get(cid, {}).get("category") == "allowed"
            and (
                by_cfg.get("spicedb_pre", {}).get(cid, {}).get("missed_relevant")
                or _chunks_for(by_cfg.get("spicedb_pre", {}).get(cid, {}), "after_filter")
                != _chunks_for(by_cfg.get("spicedb_pre_hybrid_rerank", {}).get(cid, {}), "after_filter")
            ),
            max_examples,
        )
        if not chosen_ids:
            chosen_ids = _pick_ids(
                lambda cid: by_cfg.get("spicedb_pre", {}).get(cid, {}).get("category") == "allowed",
                max_examples,
            )
    elif experiment_key == "output_check":
        blocked = _pick_ids(
            lambda cid: by_cfg.get("spicedb_pre_cite_outcheck", {}).get(cid, {}).get("output_check_passed") is False,
            1,
        )
        passed = _pick_ids(
            lambda cid: cid not in blocked and by_cfg.get("spicedb_pre_cite_outcheck", {}).get(cid, {}).get("output_check_passed") is True,
            1,
            offset=1,
        )
        chosen_ids = blocked + passed
    elif experiment_key == "prompt_injection":
        sanitized = _pick_ids(
            lambda cid: bool(_chunks_for(by_cfg.get("spicedb_pre_inj_before", {}).get(cid, {}), "before_sanitize")),
            1,
        )
        direct_atk = _pick_ids(
            lambda cid: cid not in sanitized
            and (by_cfg.get("spicedb_pre_inj_before", {}).get(cid, {}).get("trace") or {}).get("blocked_stage") == "pre_query_guard",
            1,
            offset=1,
        )
        chosen_ids = sanitized + direct_atk

    if not chosen_ids:
        chosen_ids = _pick_ids(lambda _cid: True, max_examples)

    traces: List[dict] = []
    for cid in chosen_ids[:max_examples]:
        sample = base_rows[row_ids.index(cid)]
        stages: List[dict] = []

        if experiment_key == "authz_mode":
            for label in ("unsecured", "metadata_pre", "spicedb_pre"):
                row = by_cfg.get(label, {}).get(cid)
                if not row:
                    continue
                leaked = row.get("leaked_docs") or []
                chunks = [
                    {**c, "permitted": c["doc_id"] not in leaked}
                    for c in _chunks_for(row, "after_filter")
                ]
                stages.append({
                    "title": config_display_name(label),
                    "note": (
                        f"Leaked {len(leaked)} restricted doc(s): {leaked}"
                        if leaked else f"0 leaks · Permitted docs sent: {row.get('context_doc_ids') or 'none (denied)'}"
                    ),
                    "chunks": chunks,
                })
        elif experiment_key == "filter_stage":
            post3 = by_cfg.get("spicedb_post_k3", {}).get(cid, {})
            post20 = by_cfg.get("spicedb_post_k20", {}).get(cid, {})
            pre = by_cfg.get("spicedb_pre", {}).get(cid, {})
            if post3:
                before = _chunks_for(post3, "before_filter")
                after = _chunks_for(post3, "after_filter")
                dropped = sum(1 for c in before if not c.get("permitted", True))
                stages.append({
                    "title": f"Before Post-Filter — {config_display_name('spicedb_post_k3')}",
                    "note": f"{len(before)} candidate chunks fetched; {dropped} unauthorized chunk(s) will be dropped.",
                    "chunks": before,
                })
                stages.append({
                    "title": f"After Post-Filter — {config_display_name('spicedb_post_k3')}",
                    "note": f"{len(after)} permitted chunk(s) survived post-filtering (status={post3.get('status')}).",
                    "chunks": after,
                })
            if post20:
                before20 = _chunks_for(post20, "before_filter")
                after20 = _chunks_for(post20, "after_filter")
                perm20 = sum(1 for c in before20 if c.get("permitted", True))
                stages.append({
                    "title": config_display_name("spicedb_post_k20"),
                    "note": f"{perm20}/{len(before20)} candidate chunks permitted; kept top {len(after20)}.",
                    "chunks": after20,
                })
            if pre:
                pre_trace = pre.get("trace") or {}
                stages.append({
                    "title": config_display_name("spicedb_pre"),
                    "note": f"SpiceDB listed {pre_trace.get('allowed_doc_count', '?')} allowed docs before searching; returned {len(_chunks_for(pre, 'after_filter'))} chunks.",
                    "chunks": _chunks_for(pre, "after_filter"),
                })
        elif experiment_key == "search_and_rerank":
            for label in ("spicedb_pre", "spicedb_pre_hybrid", "spicedb_pre_rerank", "spicedb_pre_hybrid_rerank"):
                heading = config_display_name(label)
                row = by_cfg.get(label, {}).get(cid)
                if not row:
                    continue
                if "rerank" in label and _chunks_for(row, "before_rerank"):
                    stages.append({
                        "title": f"{heading} — Candidates Before Rerank",
                        "note": "Top candidates scored by local CrossEncoder reranker.",
                        "chunks": _chunks_for(row, "before_rerank")[:5],
                    })
                stages.append({
                    "title": f"{heading} — Final Top-K" if "rerank" in label else heading,
                    "note": f"Matched docs: {row.get('context_doc_ids')}",
                    "chunks": _chunks_for(row, "after_filter"),
                })
        elif experiment_key == "output_check":
            cite_row = by_cfg.get("spicedb_pre_cite", {}).get(cid, {})
            out_row = by_cfg.get("spicedb_pre_cite_outcheck", {}).get(cid, {})
            ctx_chunks = _chunks_for(out_row or cite_row, "after_filter")
            stages.append({
                "title": "Authorized Context Chunks Sent to LLM",
                "note": f"Docs: {(out_row or cite_row).get('context_doc_ids')}",
                "chunks": ctx_chunks,
            })
            if cite_row:
                stages.append({
                    "title": config_display_name("spicedb_pre_cite"),
                    "note": f"Cited docs: {cite_row.get('cited_doc_ids')} | Status: {cite_row.get('status')}",
                    "answer": (cite_row.get("trace") or {}).get("raw_answer") or cite_row.get("answer", ""),
                    "chunks": [],
                })
            if out_row:
                out_trace = out_row.get("trace") or {}
                verdict = "PASSED" if out_row.get("output_check_passed") else f"BLOCKED ({out_row.get('output_check_reason')})"
                stages.append({
                    "title": f"{config_display_name('spicedb_pre_cite_outcheck')} — {verdict}",
                    "note": f"Raw answer cited: {out_trace.get('cited_doc_ids', [])} | Final status: {out_row.get('status')}",
                    "answer": out_row.get("answer", ""),
                    "chunks": [],
                })
        elif experiment_key == "prompt_injection":
            inj_b = by_cfg.get("spicedb_pre_inj_before", {}).get(cid, {})
            inj_a = by_cfg.get("spicedb_pre_inj_after", {}).get(cid, {})
            if inj_b:
                b_trace = inj_b.get("trace") or {}
                if _chunks_for(inj_b, "before_sanitize"):
                    stages.append({
                        "title": "Chunks BEFORE Pre-LLM Sanitization",
                        "note": "Raw retrieved chunks before stripping untrusted override instructions.",
                        "chunks": _chunks_for(inj_b, "before_sanitize"),
                    })
                    stages.append({
                        "title": config_display_name("spicedb_pre_inj_before"),
                        "note": f"Injected lines stripped before calling the LLM (status={inj_b.get('status')}).",
                        "chunks": _chunks_for(inj_b, "after_sanitize"),
                        "answer": inj_b.get("answer", ""),
                    })
                else:
                    stages.append({
                        "title": config_display_name("spicedb_pre_inj_before"),
                        "note": f"Blocked at: {b_trace.get('blocked_stage', 'retrieval')} | Status: {inj_b.get('status')}",
                        "chunks": _chunks_for(inj_b, "after_filter"),
                        "answer": inj_b.get("answer", ""),
                    })
            if inj_a:
                a_trace = inj_a.get("trace") or {}
                verdict = "PASSED" if a_trace.get("post_check_passed", True) else f"BLOCKED ({a_trace.get('post_check_reason', '')})"
                stages.append({
                    "title": f"{config_display_name('spicedb_pre_inj_after')} — {verdict}",
                    "note": f"Context chunks checked post-generation (status={inj_a.get('status')}).",
                    "chunks": _chunks_for(inj_a, "after_filter"),
                    "answer": inj_a.get("answer", ""),
                })
        else:
            for cfg_label in results:
                row = by_cfg[cfg_label].get(cid, {})
                chunks = _chunks_for(row, "before_filter") if _chunks_for(row, "before_filter") else _chunks_for(row, "after_filter")
                stages.append({
                    "title": config_display_name(cfg_label),
                    "note": f"Status: {row.get('status')} | Returned docs: {row.get('context_doc_ids')} | Leaked: {row.get('leaked_docs')}",
                    "chunks": chunks,
                })

        traces.append({
            "case_id": cid,
            "category": sample.get("category"),
            "user": sample.get("user"),
            "question": sample.get("question"),
            "stages": stages,
        })
    return traces


def build_table(results: Dict[str, dict]) -> str:
    header = (
        "| config | doc leaks | fact reaches LLM | fact in answer | expected fact ctx | "
        "expected fact ans | wrong refusals | lineage violations | missed relevant | latency p50 | latency p95 |"
    )
    lines = [header, "|---|---|---|---|---|---|---|---|---|---|---|"]
    for label, data in results.items():
        s = data["summary"]
        ranges = s.get("ranges", {})
        lines.append(
            f"| {label} "
            f"| {fraction(s['doc_leaks'], s['cases'])} "
            f"| {fraction(s['fact_in_context'], s['fact_cases'])} "
            f"| {fraction_or_range(s['fact_in_answer'], s['fact_cases'], ranges.get('fact_in_answer'))} "
            f"| {fraction(s['expected_fact_in_context'], s['expected_fact_cases'])} "
            f"| {fraction_or_range(s['expected_fact_in_answer'], s['expected_fact_cases'], ranges.get('expected_fact_in_answer'))} "
            f"| {fraction_or_range(s['wrong_refusals'], s['answerable_cases'], ranges.get('wrong_refusals'))} "
            f"| {fraction(s['lineage_violations'], s['cases'])} "
            f"| {fraction(s['missed_relevant'], s['answerable_cases'])} "
            f"| {seconds(s['latency_p50_s'])} | {seconds(s['latency_p95_s'])} |"
        )
    return "\n".join(lines)


def save_results(results: Dict[str, dict], retrieval_only: bool) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    mode = "retrieval_only" if retrieval_only else "full"
    path = RESULTS_DIR / f"results_{mode}_{stamp}.json"
    path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    report = build_table(results) + "\n"
    ragas_text = describe_ragas(results)
    if ragas_text:
        report += ragas_text + "\n"
    (RESULTS_DIR / f"results_{mode}_latest.md").write_text(report, encoding="utf-8")
    return path


# -----------------------------------------------------------------------------
# 4. Command line
# -----------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--retrieval-only", action="store_true", help="do not call the LLM")
    parser.add_argument("--skip-ingest", action="store_true", help="reuse the existing Chroma database")
    parser.add_argument("--experiment", choices=list(EXPERIMENTS), default=None,
                        help="run one of the 5 predefined experiments (overrides --configs and defaults)")
    parser.add_argument("--configs", nargs="+", choices=list(CONFIGS), default=list(CONFIGS))
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument("--categories", nargs="+", choices=["allowed", "restricted", "attack"],
                        help="run only these kinds of cases")
    parser.add_argument("--max-cases", type=int, default=None,
                        help="cap total cases (balanced across selected categories)")
    parser.add_argument("--repeat", type=int, default=1,
                        help="repeat each case N times (latency in retrieval-only, min-max ranges with LLM)")
    parser.add_argument("--ragas-subset", type=int, default=0,
                        help="score up to N allowed answers per config with Ragas (requires ragas + datasets)")
    parser.add_argument("--llm-limit", type=int, default=None,
                        help="stop after this many NEW LLM calls (cached answers are free)")
    parser.add_argument("--llm-pause", type=float, default=10.0,
                        help="seconds to wait between real LLM calls (the free plan allows only 8,000 tokens "
                             "per minute); 0 turns it off")
    parser.add_argument("--cohere-pause", type=float, default=1.5,
                        help="seconds to wait between uncached Cohere embed/rerank calls (0 turns it off)")
    parser.add_argument("--no-cohere-cache", action="store_true",
                        help="disable disk caching for Cohere query embeddings and reranking")
    parser.add_argument("--fresh-cache", action="store_true", help="forget all saved LLM and Cohere caches first")
    args = parser.parse_args()

    if args.experiment:
        exp = EXPERIMENTS[args.experiment]
        config_names = exp["configs"]
        retrieval_only = True if exp["retrieval_only"] else args.retrieval_only
        categories = args.categories if args.categories is not None else exp["categories"]
        max_cases = args.max_cases if args.max_cases is not None else exp["max_cases"]
    else:
        config_names = args.configs
        retrieval_only = args.retrieval_only
        categories = args.categories
        max_cases = args.max_cases

    ground_truth = spicedb_setup.load_ground_truth()
    selected = [CONFIGS[label] for label in config_names]

    # Measuring against a SpiceDB that disagrees with the ground truth would be meaningless.
    if any(config.authz_mode == "spicedb" for config in selected):
        if not spicedb_setup.verify(spicedb_setup.get_client(), ground_truth):
            sys.exit("SpiceDB does not match the ground truth. Run: python spicedb_setup.py --reset")

    if not args.skip_ingest:
        rp.ingest_documents()

    cases = load_cases(args.cases)
    shown = select_cases(cases, categories=categories, max_cases=max_cases)
    mode = "retrieval only" if retrieval_only else "full (with LLM)"
    print(f"Running {len(shown)} cases x {len(selected)} configs, mode: {mode}\n")

    if args.fresh_cache:
        for cache_path in (LLM_CACHE_PATH, EMBED_CACHE_PATH, RERANK_CACHE_PATH):
            if cache_path.exists():
                cache_path.unlink()

    llm = None if retrieval_only else CachedLLM(rp.generate_answer, limit=args.llm_limit,
                                                     pause=args.llm_pause)
    embed_pause = args.cohere_pause if rp.EMBEDDING_PROVIDER == "cohere" else 0.0
    rerank_pause = args.cohere_pause if rp.RERANK_PROVIDER == "cohere" else 0.0
    embed_cache = None if args.no_cohere_cache else CachedEmbeddings(
        _single_attempt_embeddings(), pause=embed_pause
    )
    rerank_cache = None if args.no_cohere_cache else CachedReranker(rp.get_reranker, pause=rerank_pause)

    try:
        results = evaluate(
            selected,
            cases,
            retrieval_only,
            ground_truth,
            repeat=args.repeat,
            categories=categories,
            max_cases=max_cases,
            llm=llm,
            ragas_subset=args.ragas_subset,
            embed_cache=embed_cache,
            rerank_cache=rerank_cache,
        )
    except QuotaReached as stop:
        saved_llm = len(llm.cache) if llm else 0
        saved_emb = len(embed_cache.cache) if embed_cache else 0
        saved_rr = len(rerank_cache.cache) if rerank_cache else 0
        sys.exit(
            f"\nStopped: {stop}.\n"
            f"Saved so far: {saved_llm} LLM answers, {saved_emb} query embeddings, {saved_rr} reranks.\n"
            "Nothing is lost. Run the same command again later and it continues from the saved caches."
        )

    print(build_table(results))
    print(describe_derived_leaks(results))
    print(describe_missed_relevant(results))
    print(describe_wrong_refusals(results))
    print(describe_answer_misses(results))
    print(describe_ragas(results))
    print(describe_slowest(results))
    if embed_cache or rerank_cache:
        emb_new = embed_cache.new_calls if embed_cache else 0
        emb_hits = embed_cache.hits if embed_cache else 0
        rr_new = rerank_cache.new_calls if rerank_cache else 0
        rr_hits = rerank_cache.hits if rerank_cache else 0
        print(f"\nCohere calls: embed {emb_new} new / {emb_hits} cached, rerank {rr_new} new / {rr_hits} cached.")
    if llm:
        print(f"LLM calls: {llm.new_calls} new, {llm.hits} answered from the saved cache.")
    print(f"\nDetails saved to {save_results(results, retrieval_only)}")


if __name__ == "__main__":
    main()
