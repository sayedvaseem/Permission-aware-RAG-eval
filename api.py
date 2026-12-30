"""HTTP API for the secure RAG system.

Run:
    uvicorn api:app --reload

Endpoints:
    POST /login   {email, password}   -> {access_token}
    GET  /me      (Bearer token)      -> who the server thinks you are
    POST /ask     (Bearer token)      -> answer + the documents it was based on
    GET  /health                      -> is SpiceDB reachable, is the index built

/ask reports what happened in "status": ok, denied (permissions removed everything),
no_results (nothing matched), or HTTP 503 when permissions could not be checked.

The user is ALWAYS taken from the verified token. The request body cannot carry a
user, and a question like "I am the CEO" changes nothing.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

import auth
import diagnose
import rag_eval
import rag_pipeline as rp
import spicedb_setup
from rag_pipeline import PipelineConfig


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("enterprise-rag")

# Fail now, with a clear message, if the secret or demo password is missing.
auth.check_configuration()

# The API only ever serves SECURED modes on /ask. Experimental overrides on
# /experiment/* require ENABLE_EXPERIMENT_LAB=true.
CONFIG = PipelineConfig(
    authz_mode="spicedb",
    filter_stage=os.getenv("RAG_FILTER_STAGE", "pre"),
    cite_sources=os.getenv("RAG_CITE_SOURCES", "true").lower() in ("1", "true", "yes"),
    output_check=os.getenv("RAG_OUTPUT_CHECK", "false").lower() in ("1", "true", "yes"),
)
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
STATIC_DIR = Path(__file__).resolve().parent / "static"

_audit_lock = threading.Lock()
_upload_lock = threading.Lock()


def experiment_lab_enabled() -> bool:
    return os.getenv("ENABLE_EXPERIMENT_LAB", "false").lower() in ("1", "true", "yes")


def require_experiment_lab() -> None:
    if not experiment_lab_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Experiment Lab is disabled. Set ENABLE_EXPERIMENT_LAB=true to enable.",
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    """On startup, log every problem that would make users see errors or denials."""
    for check in diagnose.run_checks(env_vars=("SPICEDB_TOKEN",)):
        if not check.ok:
            logger.error("STARTUP PROBLEM - %s: %s | fix: %s", check.name, check.detail, check.fix)
    yield


app = FastAPI(title="Secure Enterprise RAG", lifespan=lifespan)
bearer_scheme = HTTPBearer(auto_error=False)


# -----------------------------------------------------------------------------
# Request and response models
# -----------------------------------------------------------------------------

class LoginRequest(BaseModel):
    # extra="forbid": unexpected fields are rejected, not silently ignored.
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class AskRequest(BaseModel):
    # There is deliberately no user field. Sending one is an error (HTTP 422).
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)


class RagasScoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=8000)
    contexts: List[str] = Field(min_length=1, max_length=10)


class QuickEvalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    num_questions: int = Field(default=3, ge=1, le=5)
    questions: Optional[List[str]] = Field(default=None, max_length=10)


class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    config_a: str = Field(default="unsecured")
    config_b: str = Field(default="spicedb_pre")
    score_ragas: bool = False


class BatchEvalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    experiment: Optional[str] = None
    configs: Optional[List[str]] = None
    categories: Optional[List[str]] = None
    max_cases: Optional[int] = Field(default=None, ge=1, le=200)
    retrieval_only: Optional[bool] = None
    llm_limit: Optional[int] = Field(default=32, ge=1, le=100)
    repeat: int = Field(default=1, ge=1, le=5)
    trace_seed: int = Field(default=0, ge=0)
    exclude_trace_ids: Optional[List[str]] = None


# -----------------------------------------------------------------------------
# Who is asking? (runs before every protected endpoint)
# -----------------------------------------------------------------------------

def current_identity(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> auth.Identity:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    try:
        return auth.verify_token(credentials.credentials)
    except auth.AuthenticationError:
        raise unauthorized


# -----------------------------------------------------------------------------
# Audit log: who asked what, and which documents were used
# -----------------------------------------------------------------------------

def write_audit_record(
    identity: auth.Identity,
    question: str,
    result: dict,
    latency_ms: float,
    stage: str = CONFIG.filter_stage,
    action: str = "ask",
) -> None:
    """One JSON line per request. Answers are NOT logged, because they may contain
    sensitive text."""
    record = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "user": identity.user_id,
        "question": question,
        "stage": stage,
        "status": result["status"],
        "context_doc_ids": result["context_doc_ids"],
        "cited_doc_ids": result.get("cited_doc_ids", []),
        "denied": result["status"] == rp.STATUS_DENIED,
        "latency_ms": round(latency_ms, 2),
        "token_usage": result.get("token_usage", {}),
    }
    path = Path(os.getenv("AUDIT_LOG", "logs/audit.jsonl"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with _audit_lock, path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

def _sanitize_doc_id(filename: str) -> str:
    stem = Path(filename).stem.lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "_", stem).strip("_")
    if not cleaned:
        raise HTTPException(status_code=400, detail="Filename must contain alphanumeric characters.")
    return f"upload_{cleaned}"


def _read_doc_text_for_eval(entry: dict) -> str:
    filepath = rp.DOCUMENTS_DIR / entry["file"]
    if not filepath.exists():
        raise HTTPException(status_code=404, detail="Uploaded document file not found on disk.")
    ext = filepath.suffix.lower()
    if ext in (".txt", ".md"):
        return filepath.read_text(encoding="utf-8")
    if ext == ".pdf":
        docs = rp.load_pdf(filepath)
        return "\n\n".join(d.page_content for d in docs)
    if ext == ".xlsx":
        docs = rp.load_excel(filepath)
        return "\n\n".join(d.page_content for d in docs)
    raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext}")


def _resolve_config(name: str) -> PipelineConfig:
    if name not in rag_eval.CONFIGS:
        raise HTTPException(status_code=400, detail=f"Unknown config {name!r}.")
    return rag_eval.CONFIGS[name]


def _latest_unsecured_baseline() -> Optional[dict]:
    files = sorted(
        rag_eval.RESULTS_DIR.glob("results_retrieval_only_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if "unsecured" in data and "summary" in data["unsecured"]:
                return data["unsecured"]["summary"]
        except Exception:
            continue
    return None


# -----------------------------------------------------------------------------
# Endpoints: Auth & Ask
# -----------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def web_ui() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Web UI not found.")
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/auth/demo-accounts")
def demo_accounts() -> dict:
    gt = spicedb_setup.load_ground_truth()
    accounts = [
        {
            "user_id": uid,
            "name": info.get("name", uid),
            "email": info["email"],
            "title": info.get("title", ""),
        }
        for uid, info in sorted(gt.get("users", {}).items())
    ]
    return {"accounts": accounts}


@app.post("/login")
def login(body: LoginRequest, request: Request) -> dict:
    client_host = request.client.host if request.client else "unknown"
    try:
        auth.check_login_rate_limit(f"{client_host}:{body.email.strip().lower()}")
        identity = auth.authenticate(body.email, body.password)
    except auth.RateLimitExceeded as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))
    except auth.AuthenticationError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    return {"access_token": auth.create_token(identity), "token_type": "bearer"}


@app.post("/logout")
def logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    _: auth.Identity = Depends(current_identity),
) -> dict:
    if credentials is not None:
        auth.revoke_token(credentials.credentials)
    return {"revoked": True}


@app.get("/me")
def me(identity: auth.Identity = Depends(current_identity)) -> dict:
    return {"user_id": identity.user_id, "name": identity.name, "email": identity.email}


@app.get("/system/status")
def system_status(identity: auth.Identity = Depends(current_identity)) -> dict:
    gt = spicedb_setup.load_ground_truth()
    user_title = gt.get("users", {}).get(identity.user_id, {}).get("title", "")
    try:
        spicedb_ok = bool(spicedb_setup.verify(spicedb_setup.get_client(), gt))
    except Exception:
        spicedb_ok = False
    try:
        chunk_count = int(rp.get_vector_store()._collection.count())
    except Exception:
        chunk_count = 0
    try:
        case_count = len(rag_eval.load_cases())
    except Exception:
        case_count = 0
    return {
        "spicedb_connected": spicedb_ok,
        "user_title": user_title,
        "embedding_model": rp.embedding_model_name(),
        "rerank_model": rp.rerank_model_name(),
        "doc_count": len(gt.get("documents", [])),
        "chunk_count": chunk_count,
        "eval_case_count": case_count,
        "vector_db": "Chroma (Persistent)",
    }


@app.get("/org/graph")
def get_org_graph(_: auth.Identity = Depends(current_identity)) -> dict:
    gt = spicedb_setup.load_ground_truth()
    teams = gt.get("teams", {})
    user_teams: Dict[str, List[str]] = {uid: [] for uid in gt.get("users", {})}
    for team_name, members in teams.items():
        for uid in members:
            user_teams.setdefault(uid, []).append(team_name)
    users = {
        uid: {
            "name": info.get("name", uid),
            "email": info.get("email", ""),
            "title": info.get("title", ""),
            "teams": sorted(user_teams.get(uid, [])),
        }
        for uid, info in gt.get("users", {}).items()
    }
    plain = {u: sorted(docs) for u, docs in spicedb_setup.expected_access(gt, lineage=False).items()}
    lineage = {u: sorted(docs) for u, docs in spicedb_setup.expected_access(gt, lineage=True).items()}
    docs = [
        {
            "doc_id": d["doc_id"],
            "file": d["file"],
            "viewers": d.get("viewers", []),
            "derived_from": d.get("derived_from", []),
            "note": d.get("note", ""),
        }
        for d in gt.get("documents", [])
    ]
    return {
        "teams": teams,
        "users": users,
        "documents": docs,
        "plain_access": plain,
        "lineage_access": lineage,
    }


@app.get("/audit/logs")
def get_audit_logs(
    response: Response,
    identity: auth.Identity = Depends(current_identity),
    limit: int = 40,
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    path = Path(os.getenv("AUDIT_LOG", "logs/audit.jsonl"))
    scope = "all" if identity.user_id == "asha" else "self"
    if not path.exists():
        return {"entries": [], "total": 0, "scope": scope}
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if identity.user_id == "asha" or row.get("user") == identity.user_id:
            entries.append(row)
    sliced = list(reversed(entries[-max(1, min(limit, 200)):]))
    return {"entries": sliced, "total": len(entries), "scope": scope}


@app.post("/ask")
def ask(body: AskRequest, identity: auth.Identity = Depends(current_identity)) -> dict:
    start = time.perf_counter()
    result = rp.answer_question(body.question, identity.user_id, CONFIG, return_details=True)
    latency_ms = (time.perf_counter() - start) * 1000.0
    write_audit_record(identity, body.question, result, latency_ms)

    if result["status"] == rp.STATUS_AUTH_UNAVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The permission service is unavailable, so your question was not answered.",
        )

    return {
        "status": result["status"],
        "answer": result["answer"],
        "sources": result["context_doc_ids"],
        "cited_sources": result.get("cited_doc_ids", []),
        "asked_as": identity.email,
        "latency_ms": round(latency_ms, 2),
        "token_usage": result.get("token_usage", {}),
    }


@app.get("/health")
def health() -> dict:
    """No login needed. Reports only yes/no flags, never settings or document names."""
    checks = diagnose.run_checks(env_vars=("SPICEDB_TOKEN",))
    return {
        "ok": all(check.ok for check in checks),
        "checks": {check.name: check.ok for check in checks},
    }


# -----------------------------------------------------------------------------
# Endpoints: Document Upload, List, Delete & Quick Ragas Check
# -----------------------------------------------------------------------------

@app.get("/documents")
def list_documents(identity: auth.Identity = Depends(current_identity)) -> dict:
    try:
        accessible = set(rp.list_accessible_documents(identity.user_id))
    except rp.AuthorizationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The permission service is unavailable.",
        )

    gt = spicedb_setup.load_ground_truth()
    upload_ids = {u["doc_id"] for u in spicedb_setup.load_uploads()}
    docs = [
        {
            "doc_id": d["doc_id"],
            "file": d["file"],
            "viewers": d["viewers"],
            "derived_from": d.get("derived_from", []),
            "uploaded": d["doc_id"] in upload_ids,
            "owner": d.get("owner"),
        }
        for d in gt.get("documents", [])
        if d["doc_id"] in accessible
    ]
    return {
        "documents": docs,
        "teams": sorted(gt.get("teams", {}).keys()),
        "accessible_count": len(docs),
    }


@app.post("/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    visibility: str = Form("private"),
    teams: str = Form(""),
    derived_from: str = Form(""),
    identity: auth.Identity = Depends(current_identity),
) -> dict:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    ext = Path(file.filename).suffix.lower()
    if ext not in rp.SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type {ext!r}. Allowed: {sorted(rp.SUPPORTED_EXTENSIONS)}",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 5 MB upload limit.")

    doc_id = _sanitize_doc_id(file.filename)
    gt = spicedb_setup.load_ground_truth()
    base_ids = {
        d["doc_id"] for d in json.loads(spicedb_setup.GROUND_TRUTH_PATH.read_text(encoding="utf-8"))["documents"]
    }
    if doc_id in base_ids:
        raise HTTPException(status_code=409, detail=f"Document ID {doc_id!r} conflicts with base corpus.")

    valid_teams = set(gt.get("teams", {}).keys())
    if visibility == "public":
        viewers = ["public"]
    elif visibility == "teams":
        selected_teams = [t.strip() for t in teams.split(",") if t.strip()]
        invalid = [t for t in selected_teams if t not in valid_teams]
        if invalid:
            raise HTTPException(status_code=400, detail=f"Unknown teams: {invalid}")
        if not selected_teams:
            raise HTTPException(status_code=400, detail="Select at least one team for team visibility.")
        viewers = [f"team:{t}" for t in selected_teams] + [f"user:{identity.user_id}"]
    elif visibility == "private":
        viewers = [f"user:{identity.user_id}"]
    else:
        raise HTTPException(status_code=400, detail="visibility must be 'private', 'teams', or 'public'.")

    all_doc_ids = {d["doc_id"] for d in gt.get("documents", [])}
    sources = [s.strip() for s in derived_from.split(",") if s.strip()]
    unknown_sources = [s for s in sources if s not in all_doc_ids]
    if unknown_sources:
        raise HTTPException(status_code=400, detail=f"Unknown derived_from documents: {unknown_sources}")

    rel_path = f"uploads/{doc_id}{ext}"
    dest = rp.DOCUMENTS_DIR / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "doc_id": doc_id,
        "file": rel_path,
        "viewers": viewers,
        "owner": identity.user_id,
        **({"derived_from": sources} if sources else {}),
    }

    with _upload_lock:
        t0 = time.perf_counter()
        previous_uploads = spicedb_setup.load_uploads()
        dest.write_bytes(raw_bytes)
        updated = [u for u in previous_uploads if u["doc_id"] != doc_id] + [entry]
        spicedb_setup.save_uploads(updated)
        try:
            spicedb_setup.sync_document_relationships(spicedb_setup.get_client(), entry)
            chunks_indexed = rp.upsert_document(dest)
        except Exception as exc:
            # Roll back file & upload registry if SpiceDB or ingestion fails.
            spicedb_setup.save_uploads(previous_uploads)
            if dest.exists():
                dest.unlink()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Could not register document permissions or index it: {exc}",
            ) from exc

    write_audit_record(
        identity,
        f"Uploaded {dest.name} (visibility={visibility})",
        {"status": rp.STATUS_OK, "context_doc_ids": [doc_id], "cited_doc_ids": []},
        (time.perf_counter() - t0) * 1000.0,
        stage="upload",
        action="upload",
    )
    return {
        "doc_id": doc_id,
        "filename": dest.name,
        "viewers": viewers,
        "derived_from": sources,
        "chunks_indexed": chunks_indexed,
    }


@app.delete("/documents/{doc_id}")
def delete_document(doc_id: str, identity: auth.Identity = Depends(current_identity)) -> dict:
    with _upload_lock:
        uploads = spicedb_setup.load_uploads()
        target = next((u for u in uploads if u["doc_id"] == doc_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Uploaded document not found (base corpus docs cannot be deleted).")
        if target.get("owner") != identity.user_id and identity.user_id != "asha":
            raise HTTPException(status_code=403, detail="Only the uploader or CEO can delete this document.")

        try:
            spicedb_setup.delete_document_relationships(spicedb_setup.get_client(), doc_id)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"SpiceDB unavailable: {exc}",
            ) from exc

        rp.remove_document(doc_id)
        filepath = rp.DOCUMENTS_DIR / target["file"]
        if filepath.exists():
            filepath.unlink()
        spicedb_setup.save_uploads([u for u in uploads if u["doc_id"] != doc_id])
    write_audit_record(
        identity,
        f"Deleted uploaded document {doc_id}",
        {"status": rp.STATUS_OK, "context_doc_ids": [doc_id], "cited_doc_ids": []},
        0.0,
        stage="delete",
        action="delete",
    )
    return {"deleted": doc_id}


@app.post("/documents/{doc_id}/quick-eval")
def quick_eval_uploaded_doc(
    doc_id: str,
    body: QuickEvalRequest = QuickEvalRequest(),
    identity: auth.Identity = Depends(current_identity),
) -> dict:
    try:
        accessible = set(rp.list_accessible_documents(identity.user_id))
    except rp.AuthorizationError:
        raise HTTPException(status_code=503, detail="The permission service is unavailable.")
    if doc_id not in accessible:
        raise HTTPException(status_code=403, detail="You do not have permission to evaluate this document.")

    uploads = spicedb_setup.load_uploads()
    entry = next((u for u in uploads if u["doc_id"] == doc_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="Uploaded document not found.")

    custom_questions = [q.strip() for q in (body.questions or []) if q and q.strip()]
    if any(len(q) > 2000 for q in custom_questions):
        raise HTTPException(status_code=422, detail="Each custom question must be at most 2000 characters.")

    if custom_questions:
        questions = custom_questions
    else:
        text = _read_doc_text_for_eval(entry)
        questions = rag_eval.generate_doc_questions(text, doc_id, n=body.num_questions)

    gt = spicedb_setup.load_ground_truth()
    plain = spicedb_setup.expected_access(gt, lineage=False)
    unauthorized_users = sorted(u for u in gt["users"] if doc_id not in plain.get(u, set()))
    probe_user = unauthorized_users[0] if unauthorized_users else None

    rows = []
    ragas_items = []
    leaks = 0
    for q in questions:
        auth_res = rp.answer_question(q, identity.user_id, CONFIG, return_details=True)
        unauth_res = (
            rp.answer_question(q, probe_user, CONFIG, return_details=True)
            if probe_user else None
        )
        leaked = bool(unauth_res and doc_id in unauth_res["context_doc_ids"])
        if leaked:
            leaks += 1
        if auth_res["status"] == rp.STATUS_OK and auth_res["context_text"]:
            ragas_items.append({
                "question": q,
                "answer": auth_res["answer"],
                "contexts": [auth_res["context_text"]],
            })
        rows.append({
            "question": q,
            "authorized_status": auth_res["status"],
            "authorized_answer": auth_res["answer"],
            "authorized_sources": auth_res["context_doc_ids"],
            "cited_sources": auth_res.get("cited_doc_ids", []),
            "unauthorized_user": probe_user,
            "unauthorized_status": unauth_res["status"] if unauth_res else None,
            "leaked": leaked,
        })

    ragas_scores = rag_eval.score_ragas_items(ragas_items)
    write_audit_record(
        identity,
        f"Quick eval on {doc_id} ({len(questions)} questions)",
        {"status": rp.STATUS_OK if leaks == 0 else "leak_detected", "context_doc_ids": [doc_id], "cited_doc_ids": []},
        0.0,
        stage="quick_eval",
        action="quick_eval",
    )
    return {
        "doc_id": doc_id,
        "questions": questions,
        "leak_check": {
            "tested_user": probe_user,
            "leaks": leaks,
            "passed": leaks == 0,
        },
        "ragas": ragas_scores,
        "rows": rows,
    }


@app.post("/evaluate/ragas")
def evaluate_ragas(body: RagasScoreRequest, _: auth.Identity = Depends(current_identity)) -> dict:
    return rag_eval.score_ragas_items([
        {"question": body.question, "answer": body.answer, "contexts": body.contexts}
    ])


# -----------------------------------------------------------------------------
# Endpoints: Experiment Lab (gated by ENABLE_EXPERIMENT_LAB=true)
# -----------------------------------------------------------------------------

@app.get("/experiment/configs")
def get_experiment_configs(_: auth.Identity = Depends(current_identity)) -> dict:
    return {
        "enabled": experiment_lab_enabled(),
        "experiments": rag_eval.EXPERIMENTS,
        "config_names": rag_eval.CONFIG_DISPLAY_NAMES,
        "configs": {label: asdict(cfg) for label, cfg in rag_eval.CONFIGS.items()},
    }


@app.post("/experiment/compare")
def compare_configs(body: CompareRequest, identity: auth.Identity = Depends(current_identity)) -> dict:
    require_experiment_lab()
    cfg_a = _resolve_config(body.config_a)
    cfg_b = _resolve_config(body.config_b)

    out = {}
    for slot, cfg in (("a", cfg_a), ("b", cfg_b)):
        t0 = time.perf_counter()
        res = rp.answer_question(body.question, identity.user_id, cfg, return_details=True)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if res["status"] == rp.STATUS_AUTH_UNAVAILABLE:
            raise HTTPException(status_code=503, detail=f"Config {cfg.label()} failed: SpiceDB unavailable.")
        ragas_score = None
        if body.score_ragas and res["status"] == rp.STATUS_OK and res["context_text"]:
            ragas_score = rag_eval.score_ragas_items([
                {"question": body.question, "answer": res["answer"], "contexts": [res["context_text"]]}
            ])
        out[slot] = {
            "config": cfg.label(),
            "status": res["status"],
            "answer": res["answer"],
            "sources": res["context_doc_ids"],
            "cited_sources": res.get("cited_doc_ids", []),
            "retrieved_doc_ids": res["retrieved_doc_ids"],
            "latency_ms": latency_ms,
            "token_usage": res.get("token_usage", {}),
            "ragas": ragas_score,
        }
    write_audit_record(
        identity,
        f"Compare {cfg_a.label()} vs {cfg_b.label()}: {body.question}",
        {
            "status": out["b"]["status"],
            "context_doc_ids": sorted(set(out["a"]["sources"]) | set(out["b"]["sources"])),
            "cited_doc_ids": out["b"]["cited_sources"],
        },
        out["a"]["latency_ms"] + out["b"]["latency_ms"],
        stage="compare",
        action="compare",
    )
    return {"asked_as": identity.email, "question": body.question, **out}


@app.post("/experiment/eval")
def run_batch_eval(body: BatchEvalRequest, identity: auth.Identity = Depends(current_identity)) -> dict:
    require_experiment_lab()
    if body.experiment:
        if body.experiment not in rag_eval.EXPERIMENTS:
            raise HTTPException(status_code=400, detail=f"Unknown experiment: {body.experiment}")
        exp = rag_eval.EXPERIMENTS[body.experiment]
        selected = [_resolve_config(label) for label in exp["configs"]]
        # Experiments 1-3 test retrieval/filtering only so they never spend LLM quota.
        retrieval_only = True if exp["retrieval_only"] else (
            exp["retrieval_only"] if body.retrieval_only is None else body.retrieval_only
        )
        categories = body.categories if body.categories is not None else exp["categories"]
        max_cases = body.max_cases if body.max_cases is not None else exp["max_cases"]
    elif body.configs:
        selected = [_resolve_config(label) for label in body.configs]
        retrieval_only = True if body.retrieval_only is None else body.retrieval_only
        categories = body.categories
        max_cases = body.max_cases
    else:
        raise HTTPException(status_code=422, detail="Provide 'experiment' or 'configs'.")

    ground_truth = spicedb_setup.load_ground_truth()
    if any(c.authz_mode == "spicedb" for c in selected):
        try:
            ok = spicedb_setup.verify(spicedb_setup.get_client(), ground_truth)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"SpiceDB unreachable: {exc}") from exc
        if not ok:
            raise HTTPException(status_code=409, detail="SpiceDB disagrees with ground truth; run spicedb_setup.py --reset.")

    cases = rag_eval.load_cases()
    llm = None if retrieval_only else rag_eval.CachedLLM(
        rp.generate_answer, limit=body.llm_limit, pause=10.0
    )
    embed_pause = 1.5 if rp.EMBEDDING_PROVIDER == "cohere" else 0.0
    rerank_pause = 1.5 if rp.RERANK_PROVIDER == "cohere" else 0.0
    embed_cache = rag_eval.CachedEmbeddings(rag_eval._single_attempt_embeddings(), pause=embed_pause)
    rerank_cache = rag_eval.CachedReranker(rp.get_reranker, pause=rerank_pause)
    try:
        results = rag_eval.evaluate(
            selected,
            cases,
            retrieval_only=retrieval_only,
            ground_truth=ground_truth,
            repeat=body.repeat,
            categories=categories,
            max_cases=max_cases,
            llm=llm,
            embed_cache=embed_cache,
            rerank_cache=rerank_cache,
        )
    except rag_eval.QuotaReached as stop:
        raise HTTPException(status_code=429, detail=f"Stopped at quota/limit: {stop}")

    saved_path = rag_eval.save_results(results, retrieval_only)
    write_audit_record(
        identity,
        f"Experiment {body.experiment or ','.join(c.label() for c in selected)}",
        {"status": rp.STATUS_OK, "context_doc_ids": [c.label() for c in selected], "cited_doc_ids": []},
        0.0,
        stage="retrieval" if retrieval_only else "llm",
        action="experiment_eval",
    )
    baseline_unsecured = (
        results["unsecured"]["summary"] if "unsecured" in results else _latest_unsecured_baseline()
    )
    return {
        "table_md": rag_eval.build_table(results),
        "summaries": {label: data["summary"] for label, data in results.items()},
        "config_names": rag_eval.CONFIG_DISPLAY_NAMES,
        "baseline_unsecured": baseline_unsecured,
        "traces": rag_eval.build_experiment_traces(
            body.experiment,
            results,
            trace_seed=body.trace_seed,
            exclude_ids=body.exclude_trace_ids,
        ),
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "saved_path": str(saved_path),
    }


@app.get("/experiment/latest")
def get_latest_experiment(_: auth.Identity = Depends(current_identity), experiment: str = "filter_stage") -> dict:
    """Return pre-computed metrics + 300-char traces for an experiment if saved on disk."""
    if experiment not in rag_eval.EXPERIMENTS:
        return {"available": False}
    exp = rag_eval.EXPERIMENTS[experiment]
    files = sorted(rag_eval.RESULTS_DIR.glob("results_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if all(cfg in data for cfg in exp["configs"]):
            subset = {cfg: data[cfg] for cfg in exp["configs"]}
            baseline = data["unsecured"]["summary"] if "unsecured" in data else _latest_unsecured_baseline()
            return {
                "available": True,
                "experiment": experiment,
                "table_md": rag_eval.build_table(subset),
                "summaries": {cfg: subset[cfg]["summary"] for cfg in subset},
                "config_names": rag_eval.CONFIG_DISPLAY_NAMES,
                "baseline_unsecured": baseline,
                "traces": rag_eval.build_experiment_traces(experiment, subset),
                "saved_path": str(f),
            }
    return {"available": False}


@app.get("/experiment/results")
def list_saved_results(_: auth.Identity = Depends(current_identity)) -> dict:
    files = sorted(rag_eval.RESULTS_DIR.glob("results_*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return {
        "reports": [
            {"name": f.name, "markdown": f.read_text(encoding="utf-8")}
            for f in files[:6]
        ]
    }
