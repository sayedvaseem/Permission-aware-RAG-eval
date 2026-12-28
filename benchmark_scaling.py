"""Measure pre-filter Chroma $in and hybrid BM25 scaling from 10 to 1,000+ documents.

Usage:
    python benchmark_scaling.py
    python benchmark_scaling.py --sizes 10 100 500 1000 --repeat 5
"""
from __future__ import annotations

import argparse
import statistics
import tempfile
import time
from pathlib import Path
from typing import List

from langchain_core.documents import Document

import rag_pipeline as rp
from tests.conftest import HashingEmbeddings


def run_benchmark(sizes: List[int], repeat: int = 5) -> List[dict]:
    max_n = max(sizes)
    docs = [
        Document(
            page_content=f"Enterprise record {i} for department {i % 10} with tracking code PRJ-{i:04d}.",
            metadata={"doc_id": f"doc_{i:04d}", "source": f"doc_{i:04d}.md", "allowed_users": "*"},
        )
        for i in range(max_n)
    ]

    orig_dir, orig_col = rp.CHROMA_DIR, rp.COLLECTION_NAME
    orig_emb, orig_vs, orig_kw = rp.get_embeddings, rp._vector_store, rp._keyword_index

    td = tempfile.TemporaryDirectory()
    try:
        rp.CHROMA_DIR = Path(td.name)
        rp.COLLECTION_NAME = "scaling_bench"
        rp.get_embeddings = lambda: HashingEmbeddings()
        rp._vector_store = None
        rp._keyword_index = None
        vs = rp.create_vector_store(docs, reset_collection=True)

        rows: List[dict] = []
        for n in sizes:
            allowed_ids = [f"doc_{i:04d}" for i in range(n)]
            dense_ms: List[float] = []
            hybrid_ms: List[float] = []
            for _ in range(repeat):
                t0 = time.perf_counter()
                rp._search_chunks(vs, "What is PRJ-0005?", k=3, search_mode="dense", allowed_ids=allowed_ids)
                dense_ms.append((time.perf_counter() - t0) * 1000.0)

                t1 = time.perf_counter()
                rp._search_chunks(vs, "What is PRJ-0005?", k=3, search_mode="hybrid", allowed_ids=allowed_ids)
                hybrid_ms.append((time.perf_counter() - t1) * 1000.0)

            rows.append({
                "allowed_docs": n,
                "dense_p50_ms": round(statistics.median(dense_ms), 2),
                "dense_max_ms": round(max(dense_ms), 2),
                "hybrid_p50_ms": round(statistics.median(hybrid_ms), 2),
                "hybrid_max_ms": round(max(hybrid_ms), 2),
            })
        return rows
    finally:
        rp.CHROMA_DIR, rp.COLLECTION_NAME = orig_dir, orig_col
        rp.get_embeddings, rp._vector_store, rp._keyword_index = orig_emb, orig_vs, orig_kw
        try:
            td.cleanup()
        except OSError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[10, 100, 500, 1000])
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()

    rows = run_benchmark(args.sizes, repeat=args.repeat)
    print("| allowed docs | dense p50 (ms) | dense max (ms) | hybrid p50 (ms) | hybrid max (ms) |")
    print("|---|---|---|---|---|")
    for r in rows:
        print(
            f"| {r['allowed_docs']} | {r['dense_p50_ms']:.2f} | {r['dense_max_ms']:.2f} "
            f"| {r['hybrid_p50_ms']:.2f} | {r['hybrid_max_ms']:.2f} |"
        )


if __name__ == "__main__":
    main()
