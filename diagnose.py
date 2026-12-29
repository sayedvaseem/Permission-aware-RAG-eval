"""Check that everything the system depends on is in place, and say how to fix what isn't.

Usage:
    python diagnose.py

Run it whenever something odd happens, for example when every user is denied.
"""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from typing import List, Optional, Sequence

from dotenv import load_dotenv

load_dotenv()

import rag_pipeline as rp  # noqa: E402  (after load_dotenv so the settings are read)
import spicedb_setup  # noqa: E402


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

def default_env_vars() -> Sequence[str]:
    base = ["SPICEDB_TOKEN", "JWT_SECRET", "DEMO_PASSWORD", "GROQ_API_KEY"]
    if rp.EMBEDDING_PROVIDER == "cohere" or rp.RERANK_PROVIDER == "cohere":
        base.append("COHERE_API_KEY")
    return tuple(base)


DEFAULT_ENV_VARS = ("SPICEDB_TOKEN", "JWT_SECRET", "DEMO_PASSWORD", "GROQ_API_KEY")
GRPC_TIMEOUT_SECONDS = 5

logger = logging.getLogger("enterprise-rag")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""


# -----------------------------------------------------------------------------
# 1. Individual checks
# -----------------------------------------------------------------------------

def check_environment(env_vars: Sequence[str] = DEFAULT_ENV_VARS) -> Check:
    missing = [name for name in env_vars if not os.getenv(name)]
    if missing:
        return Check("Settings in .env", False, f"missing: {', '.join(missing)}",
                     "Copy .env.example to .env and fill in the missing values.")
    return Check("Settings in .env", True, "all required values are present")


def check_spicedb_reachable() -> Check:
    from authzed.api.v1 import ReadSchemaRequest

    try:
        spicedb_setup.get_client().ReadSchema(ReadSchemaRequest(), timeout=GRPC_TIMEOUT_SECONDS)
    except Exception as exc:
        text = str(exc)
        if "No schema has been defined" in text or "NOT_FOUND" in text:
            return Check("SpiceDB is running", True, f"reachable at {spicedb_setup.SPICEDB_ENDPOINT}")
        if "UNAVAILABLE" in text or "refused" in text.lower() or "Deadline" in text:
            return Check("SpiceDB is running", False,
                         f"nothing is listening at {spicedb_setup.SPICEDB_ENDPOINT}",
                         "Start Docker Desktop, then run: docker compose up -d")
        if "UNAUTHENTICATED" in text or "preshared" in text.lower():
            return Check("SpiceDB is running", False, "SpiceDB rejected the token",
                         "SPICEDB_TOKEN in .env must match the key SpiceDB was started with (devkey by default).")
        return Check("SpiceDB is running", False, f"unexpected error: {text[:150]}",
                     "Run: docker compose logs spicedb")
    return Check("SpiceDB is running", True, f"reachable at {spicedb_setup.SPICEDB_ENDPOINT}")


def check_spicedb_loaded() -> Check:
    """Is the schema there, and do the permissions match the ground truth?"""
    from authzed.api.v1 import ReadSchemaRequest

    client = spicedb_setup.get_client()
    try:
        client.ReadSchema(ReadSchemaRequest(), timeout=GRPC_TIMEOUT_SECONDS)
    except Exception:
        return Check("Permissions loaded in SpiceDB", False, "SpiceDB has no schema (it was just started or restarted)",
                     "Run: python spicedb_setup.py   (SpiceDB forgets everything when it restarts)")

    ground_truth = spicedb_setup.load_ground_truth()
    previous_level = logger.level
    logger.setLevel(logging.CRITICAL)  # verify() logs details; we summarize instead
    try:
        matches = spicedb_setup.verify(client, ground_truth)
    except Exception as exc:
        return Check("Permissions loaded in SpiceDB", False, f"could not check: {str(exc)[:150]}",
                     "Run: python spicedb_setup.py")
    finally:
        logger.setLevel(previous_level)

    if matches:
        return Check("Permissions loaded in SpiceDB", True, "matches data/ground_truth.json for every user and document")
    return Check("Permissions loaded in SpiceDB", False, "SpiceDB disagrees with data/ground_truth.json",
                 "Run: python spicedb_setup.py --reset")


def check_search_index() -> Check:
    """Is the Chroma index built, and do its document IDs match the ground truth?"""
    import chromadb

    if not rp.CHROMA_DIR.exists():
        return Check("Search index (Chroma)", False, f"folder {rp.CHROMA_DIR} does not exist",
                     'Run: python -c "import rag_pipeline; rag_pipeline.ingest_documents()"')
    try:
        collection = chromadb.PersistentClient(path=str(rp.CHROMA_DIR)).get_collection(rp.COLLECTION_NAME)
        stored = collection.get(include=["metadatas"])["metadatas"]
    except Exception:
        return Check("Search index (Chroma)", False, f"collection '{rp.COLLECTION_NAME}' not found",
                     'Run: python -c "import rag_pipeline; rag_pipeline.ingest_documents()"')
    if not stored:
        return Check("Search index (Chroma)", False, "the index is empty",
                     'Run: python -c "import rag_pipeline; rag_pipeline.ingest_documents()"')

    stored_ids = {str(m.get("doc_id")) for m in stored}
    known_ids = {d["doc_id"] for d in spicedb_setup.load_ground_truth()["documents"]}
    extra, missing = sorted(stored_ids - known_ids), sorted(known_ids - stored_ids)
    if extra or missing:
        parts = []
        if extra:
            parts.append(f"indexed but has no permissions (nobody can see them): {extra}")
        if missing:
            parts.append(f"has permissions but is not indexed: {missing}")
        return Check("Search index (Chroma)", False, "; ".join(parts),
                     "Delete the db folder and re-run ingestion, so the index matches the documents/ folder.")
    return Check("Search index (Chroma)", True, f"{len(stored)} chunks from {len(stored_ids)} documents, IDs match the ground truth")


def check_llm_key() -> Check:
    """Does Groq accept the key, and is the model on its list? (Listing models costs nothing
    and does not use your request limits' tokens.)"""
    import requests

    name = "Groq key and model"
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return Check(name, False, "GROQ_API_KEY is not set", "Add it to .env.")

    try:
        response = requests.get(f"{rp.GROQ_BASE_URL.rstrip('/')}/models",
                                headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
    except requests.RequestException as exc:
        return Check(name, False, f"cannot reach Groq: {str(exc)[:100]}", "Check your internet connection.")

    if response.status_code == 401:
        return Check(name, False, "Groq rejected the key", "Create a new key at console.groq.com/keys and put it in .env.")
    if response.status_code != 200:
        return Check(name, False, f"unexpected response (HTTP {response.status_code})", "Try again in a minute.")

    available = {model.get("id") for model in response.json().get("data", [])}
    if rp.GROQ_MODEL not in available:
        return Check(name, False, f"model {rp.GROQ_MODEL} is not in Groq's model list",
                     "Check GROQ_MODEL against console.groq.com/docs/models.")
    return Check(name, True, f"key accepted; model {rp.GROQ_MODEL} is available")


# -----------------------------------------------------------------------------
# 2. Run everything
# -----------------------------------------------------------------------------

def run_checks(env_vars: Optional[Sequence[str]] = None, include_llm: bool = False) -> List[Check]:
    checks = [check_environment(env_vars if env_vars is not None else default_env_vars())]

    reachable = check_spicedb_reachable()
    checks.append(reachable)
    if reachable.ok:
        checks.append(check_spicedb_loaded())
    else:
        checks.append(Check("Permissions loaded in SpiceDB", False, "skipped (SpiceDB is not reachable)",
                            "Fix the SpiceDB problem above first."))

    checks.append(check_search_index())
    if include_llm:
        checks.append(check_llm_key())
    return checks


def main() -> None:
    checks = run_checks(include_llm=True)
    print()
    for check in checks:
        print(f"[{'OK  ' if check.ok else 'FAIL'}] {check.name}: {check.detail}")
        if not check.ok and check.fix:
            print(f"       fix: {check.fix}")
    print()

    if all(check.ok for check in checks):
        print("Everything looks good.")
    else:
        print("Fix the first FAIL above, then run this again.")
        sys.exit(1)


if __name__ == "__main__":
    main()
