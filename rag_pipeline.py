from __future__ import annotations

import hashlib
import json
import logging
<<<<<<< HEAD
import math
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
=======
import os
from pathlib import Path
from typing import Any, List, Optional, Set, Tuple
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

import chromadb
import openpyxl
from dotenv import load_dotenv
from langchain_core.documents import Document
from langchain_community.document_loaders import DirectoryLoader, TextLoader
from langchain_docling import DoclingLoader
from langchain_docling.loader import ExportType
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_cohere import CohereEmbeddings
from langchain_chroma import Chroma
<<<<<<< HEAD
from openai import APIStatusError, OpenAI
=======
from langchain_google_genai import ChatGoogleGenerativeAI
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

load_dotenv()

DOCUMENTS_DIR = Path(os.getenv("DOCUMENTS_DIR", "documents"))
CHROMA_DIR = Path(os.getenv("CHROMA_DIR", "db/chrom_db"))
COLLECTION_NAME = os.getenv("CHROMA_COLLECTION", "enterprise_docs")
COHERE_EMBEDDING_MODEL = os.getenv("COHERE_EMBEDDING_MODEL", "embed-v5.0-pro")
<<<<<<< HEAD
COHERE_RERANK_MODEL = os.getenv("COHERE_RERANK_MODEL", "rerank-v5.0-pro")
COHERE_TIMEOUT_SECONDS = float(os.getenv("COHERE_TIMEOUT_SECONDS", "15"))
COHERE_MAX_RETRIES = int(os.getenv("COHERE_MAX_RETRIES", "4"))
LLM_MODEL = os.getenv("LLM_MODEL", "")
TOP_K = int(os.getenv("RAG_TOP_K", "3"))
RERANK_FETCH_K = int(os.getenv("RAG_RERANK_CANDIDATES", "15"))
=======
LLM_MODEL = os.getenv("LLM_MODEL", "")
TOP_K = int(os.getenv("RAG_TOP_K", "3"))
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
SPICEDB_ENDPOINT = os.getenv("SPICEDB_ENDPOINT", "localhost:50051")
GROUND_TRUTH_PATH = Path(os.getenv("GROUND_TRUTH_PATH", "data/ground_truth.json"))

SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".xlsx"}

# Map a physical filename to the exact document ID used in SpiceDB.
# If a filename already matches its document ID (without its extension), no
# override is necessary.
DOC_ID_OVERRIDES = {
    # "engineering_specs.pdf": "eng_specs_auth_001",
    # "salary.xlsx": "salary_data_2026",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("enterprise-rag")

_vector_store: Optional[Chroma] = None
<<<<<<< HEAD
_keyword_index: Any = None
=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
_spicedb_client: Any = None



# -----------------------------------------------------------------------------
# Client initialization
# -----------------------------------------------------------------------------

def get_embeddings() -> CohereEmbeddings:
    """Return the same embedding model for indexing and querying."""
    if not os.getenv("COHERE_API_KEY"):
        raise RuntimeError("COHERE_API_KEY is missing. Add it to your .env file.")
<<<<<<< HEAD
    return CohereEmbeddings(
        model=COHERE_EMBEDDING_MODEL,
        request_timeout=COHERE_TIMEOUT_SECONDS,
        max_retries=COHERE_MAX_RETRIES,
    )


def get_reranker(top_n: int = TOP_K):
    """Return the Cohere reranker for compressing candidate chunks."""
    api_key = os.getenv("COHERE_API_KEY")
    if not api_key:
        raise RuntimeError("COHERE_API_KEY is missing. Add it to your .env file.")
    import cohere
    from langchain_cohere import CohereRerank

    client = cohere.ClientV2(api_key, timeout=COHERE_TIMEOUT_SECONDS)
    return CohereRerank(client=client, model=COHERE_RERANK_MODEL, top_n=top_n)
=======
    return CohereEmbeddings(model="embed-v5.0-pro")
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9


def get_spicedb_client():
    """Create the SpiceDB client lazily (only needed for secured queries)."""
    global _spicedb_client
    if _spicedb_client is None:
        token = os.getenv("SPICEDB_TOKEN")
        if not token:
            raise RuntimeError(
                "SPICEDB_TOKEN is missing. Add it to your .env file."
            )

<<<<<<< HEAD
        from authzed.api.v1 import SyncClient
        from grpcutil import insecure_bearer_token_credentials

        _spicedb_client = SyncClient(
=======
        from authzed.api.v1 import Client
        from grpcutil import insecure_bearer_token_credentials

        _spicedb_client = Client(
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
            SPICEDB_ENDPOINT,
            insecure_bearer_token_credentials(token),
        )
    return _spicedb_client



<<<<<<< HEAD
GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()

# gpt-oss always "thinks" before answering, and the thinking tokens come out of the SAME
# max_completion_tokens budget as the answer. "low" effort is plenty for answering from supplied
# context. Groq also counts the budget you ask for against its tokens-per-minute limit (8,000 on
# the free plan), so do not set it much higher than needed.
GROQ_REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "low").strip()
GROQ_MAX_COMPLETION_TOKENS = int(os.getenv("GROQ_MAX_COMPLETION_TOKENS", "1500"))
GROQ_TEMPERATURE = float(os.getenv("GROQ_TEMPERATURE", "0"))

# The SDK waits for the time Groq asks for (retry-after) and tries again.
GROQ_MAX_RETRIES = int(os.getenv("GROQ_MAX_RETRIES", "3"))

# Minimum seconds between real LLM calls. 0 = off (the retries above handle occasional limits).
# The eval sets this to about 10 so a whole run stays inside the free plan's per-minute limits.
GROQ_MIN_SECONDS_BETWEEN_CALLS = float(os.getenv("GROQ_MIN_SECONDS_BETWEEN_CALLS", "0"))

_llm_client: Optional[OpenAI] = None
_last_llm_call = 0.0
_llm_lock = threading.Lock()
_usage_local = threading.local()


def get_last_llm_usage() -> Dict[str, int]:
    """Return token counts from the most recent generate_answer() call on this thread."""
    return dict(getattr(_usage_local, "usage", {}) or {})


def get_llm_client() -> OpenAI:

    global _llm_client

    if _llm_client is None:

        api_key = os.getenv("GROQ_API_KEY")

        if not api_key:
            raise RuntimeError("GROQ_API_KEY is missing. Add it to your .env file.")

        if not GROQ_MODEL:
            raise RuntimeError("GROQ_MODEL is missing")

        if GROQ_MODEL.startswith("gsk_"):
            raise RuntimeError(
                "GROQ_MODEL contains an API key instead of a model name."
            )

        # Groq speaks the OpenAI API, so the OpenAI SDK is used with Groq's address.
        _llm_client = OpenAI(
            base_url=GROQ_BASE_URL,
            api_key=api_key,
            timeout=90,
            max_retries=GROQ_MAX_RETRIES,
        )

    return _llm_client


def llm_fingerprint() -> str:
    """Every setting that changes the answers. The eval's saved answers are reused only
    while this stays the same."""
    return (f"{GROQ_MODEL}|{GROQ_REASONING_EFFORT}|"
            f"{GROQ_TEMPERATURE}|{GROQ_MAX_COMPLETION_TOKENS}")


def wait_for_rate_limit() -> None:
    """Keep real LLM calls a minimum number of seconds apart (off by default)."""
    global _last_llm_call
    if GROQ_MIN_SECONDS_BETWEEN_CALLS <= 0:
        return
    with _llm_lock:
        wait = GROQ_MIN_SECONDS_BETWEEN_CALLS - (time.monotonic() - _last_llm_call)
        if wait > 0:
            time.sleep(wait)
        _last_llm_call = time.monotonic()

=======
from google import genai
from google.genai import types

GEMINI_MODEL = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.8-flash"
).strip()

_gemini_client = None


def get_llm_client():

    global _gemini_client

    if _gemini_client is None:

        api_key = os.getenv("GEMINI_API_KEY")

        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing")

        if not GEMINI_MODEL:
            raise RuntimeError("GEMINI_MODEL is missing")

        if GEMINI_MODEL.startswith("AIza"):
            raise RuntimeError(
                "GEMINI_MODEL contains an API key instead of a model name."
            )

        _gemini_client = genai.Client(
            api_key=api_key
        )

    return _gemini_client
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
# -----------------------------------------------------------------------------
# Document IDs and metadata
# -----------------------------------------------------------------------------

def get_doc_id(filepath: Path) -> str:
    """Return the document ID that must match the SpiceDB document object."""
    return DOC_ID_OVERRIDES.get(filepath.name, filepath.stem)


<<<<<<< HEAD
def _load_merged_ground_truth() -> dict:
    import spicedb_setup

    if GROUND_TRUTH_PATH.exists():
        return spicedb_setup.load_ground_truth(GROUND_TRUTH_PATH)
    uploads = spicedb_setup.load_uploads()
    return {"teams": {}, "users": {}, "documents": uploads}


def _allowed_users_metadata(doc_id: str) -> str:
    """Snapshot permitted users from ground_truth + uploads into Chroma metadata at ingest time."""
    gt = _load_merged_ground_truth()
    doc_entry = next((d for d in gt.get("documents", []) if d["doc_id"] == doc_id), None)
    if not doc_entry:
        return ""
    viewers = doc_entry.get("viewers", [])
    if "public" in viewers:
        return "*"
    teams = gt.get("teams", {})
    allowed: Set[str] = set()
    for viewer in viewers:
        if viewer.startswith("team:"):
            allowed |= set(teams.get(viewer.split(":", 1)[1], []))
        elif viewer.startswith("user:"):
            allowed.add(viewer.split(":", 1)[1])
    return "|" + "|".join(sorted(allowed)) + "|" if allowed else ""


def create_metadata(filepath: Path, file_type: str, **extra: Any) -> dict:
    """Create Chroma-compatible scalar metadata for each source document."""
    doc_id = get_doc_id(filepath)
    return {
        "doc_id": doc_id,
=======
def create_metadata(filepath: Path, file_type: str, **extra: Any) -> dict:
    """Create Chroma-compatible scalar metadata for each source document."""
    return {
        "doc_id": get_doc_id(filepath),
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
        "title": filepath.stem,
        "source": str(filepath.resolve()),
        "filename": filepath.name,
        "file_type": file_type,
<<<<<<< HEAD
        "allowed_users": _allowed_users_metadata(doc_id),
=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
        **extra,
    }


# -----------------------------------------------------------------------------
# 1. Load TXT and Markdown
# -----------------------------------------------------------------------------

def load_text_and_markdown(docs_path: Path) -> List[Document]:
    loader = DirectoryLoader(
        path=str(docs_path),
        glob=["**/*.txt", "**/*.md"],
        loader_cls=TextLoader,
        loader_kwargs={"encoding": "utf-8"},
        recursive=True,
        show_progress=True,
        silent_errors=False,
    )

    documents = loader.load()
    for document in documents:
        source = document.metadata.get("source")
        if not source:
            raise ValueError("Text/Markdown loader returned a document without source metadata.")
        filepath = Path(source)
        document.metadata = create_metadata(
            filepath,
            filepath.suffix.lower().lstrip("."),
        )
    return documents


# -----------------------------------------------------------------------------
# 2. Load PDF using Docling
# -----------------------------------------------------------------------------

def load_pdf(filepath: Path) -> List[Document]:
    loader = DoclingLoader(
        file_path=str(filepath),
        export_type=ExportType.MARKDOWN,
    )

<<<<<<< HEAD
    try:
        loaded_documents = loader.load()
    except ImportError as exc:
        try:
            from pypdf import PdfReader
        except ImportError:
            raise RuntimeError(
                f"Cannot parse PDF {filepath.name}: Docling PDF backend dependency missing ({exc}). "
                "Install it with: pip install 'docling-slim[format-pdf-docling]'"
            ) from exc

        reader = PdfReader(str(filepath))
        pages = [
            (page.extract_text() or "").strip()
            for page in reader.pages
        ]
        combined = "\n\n".join(p for p in pages if p).strip()
        if not combined:
            return []
        return [Document(page_content=combined, metadata=create_metadata(filepath, "pdf"))]

=======
    loaded_documents = loader.load()
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    documents: List[Document] = []

    for loaded in loaded_documents:
        text = loaded.page_content.strip()
        if not text:
            continue

        documents.append(
            Document(
                page_content=text,
                metadata=create_metadata(filepath, "pdf"),
            )
        )

    return documents


# -----------------------------------------------------------------------------
# 3. Load Excel using openpyxl
# -----------------------------------------------------------------------------

def load_excel(filepath: Path) -> List[Document]:
    workbook = openpyxl.load_workbook(
        filepath,
        read_only=True,
        data_only=True,
    )
    documents: List[Document] = []

    try:
        for sheet in workbook.worksheets:
            rows: List[str] = []
            for row in sheet.iter_rows(values_only=True):
                cells = [str(cell).strip() for cell in row if cell is not None]
                if cells:
                    rows.append(" | ".join(cells))

            if not rows:
                continue

            documents.append(
                Document(
                    page_content="\n".join(rows),
                    metadata=create_metadata(
                        filepath,
                        "xlsx",
                        sheet_name=str(sheet.title),
                    ),
                )
            )
    finally:
        workbook.close()

    return documents


# -----------------------------------------------------------------------------
# 4. Load all supported file types from documents/
# -----------------------------------------------------------------------------

def load_documents(docs_path: Path | str = DOCUMENTS_DIR) -> List[Document]:
    docs_path = Path(docs_path)
    if not docs_path.exists() or not docs_path.is_dir():
        raise FileNotFoundError(f"Documents directory does not exist: {docs_path.resolve()}")

    files = sorted(
        path for path in docs_path.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        raise ValueError(
            f"No supported files found in {docs_path}. Supported: {sorted(SUPPORTED_EXTENSIONS)}"
        )

    logger.info("Found %d supported files in %s", len(files), docs_path.resolve())

    # DirectoryLoader handles TXT and Markdown together.
    documents = load_text_and_markdown(docs_path)

    # Use format-specific loaders for PDF and Excel.
    for filepath in files:
        extension = filepath.suffix.lower()
        if extension == ".pdf":
            logger.info("Loading PDF: %s", filepath)
            documents.extend(load_pdf(filepath))
        elif extension == ".xlsx":
            logger.info("Loading Excel: %s", filepath)
            documents.extend(load_excel(filepath))

    if not documents:
        raise ValueError("Files were found, but no readable text was extracted.")

    logger.info("Loaded %d source Document objects", len(documents))
    return documents


# -----------------------------------------------------------------------------
# 5. Split source documents into chunks
# -----------------------------------------------------------------------------

def split_documents(documents: List[Document]) -> List[Document]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1500,
        chunk_overlap=200,
        add_start_index=True,
    )
    chunks = splitter.split_documents(documents)
    if not chunks:
        raise ValueError("The document splitter produced zero chunks.")

    # Ensure each chunk has the metadata required by permission checks.
    for chunk in chunks:
        if not chunk.metadata.get("doc_id"):
            raise ValueError(
                f"Chunk is missing doc_id metadata. Metadata: {chunk.metadata}"
            )

    logger.info("Generated %d chunks", len(chunks))
    return chunks


# -----------------------------------------------------------------------------
# 6. Chroma vector store
# -----------------------------------------------------------------------------

def reset_chroma_collection() -> None:
    """Delete this demo collection before a full rebuild, if it exists."""
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))

    existing = client.list_collections()
    existing_names = {
        item.name if hasattr(item, "name") else str(item)
        for item in existing
    }
    if COLLECTION_NAME in existing_names:
        client.delete_collection(name=COLLECTION_NAME)
        logger.info("Deleted old Chroma collection: %s", COLLECTION_NAME)


def make_chunk_ids(chunks: List[Document]) -> List[str]:
    """Create deterministic IDs, unique for each source/chunk pair."""
    counts: dict[str, int] = {}
    ids: List[str] = []

    for chunk in chunks:
        source = str(chunk.metadata.get("source", "unknown"))
        doc_id = str(chunk.metadata["doc_id"])
        index = counts.get(source, 0)
        counts[source] = index + 1

        digest = hashlib.sha256(
            f"{source}|{index}|{chunk.page_content}".encode("utf-8")
        ).hexdigest()[:20]
        ids.append(f"{doc_id}_{digest}")

    return ids


def create_vector_store(
    chunks: List[Document],
    reset_collection: bool = True,
) -> Chroma:
<<<<<<< HEAD
    global _vector_store, _keyword_index
    _keyword_index = None
=======
    global _vector_store
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    if reset_collection:
        reset_chroma_collection()

    embeddings = get_embeddings()
    chunk_ids = make_chunk_ids(chunks)

    _vector_store = Chroma.from_documents(
        documents=chunks,
        embedding=embeddings,
        ids=chunk_ids,
        collection_name=COLLECTION_NAME,
        persist_directory=str(CHROMA_DIR),
        collection_metadata={"hnsw:space": "cosine"},
    )

    logger.info(
        "Stored %d chunks in Chroma collection '%s' (%s)",
        _vector_store._collection.count(),
        COLLECTION_NAME,
        CHROMA_DIR.resolve(),
    )
    return _vector_store


def get_vector_store() -> Chroma:
    """Open an existing persistent Chroma collection for retrieval."""
    global _vector_store
    if _vector_store is None:
        if not CHROMA_DIR.exists():
            raise RuntimeError(
                "Chroma database not found. Run the ingestion pipeline first."
            )
        _vector_store = Chroma(
            collection_name=COLLECTION_NAME,
            embedding_function=get_embeddings(),
            persist_directory=str(CHROMA_DIR),
        )

    if _vector_store._collection.count() == 0:
        raise RuntimeError(
            "The Chroma collection is empty. Run the ingestion pipeline first."
        )
    return _vector_store


def check_documents_against_ground_truth(documents: List[Document]) -> None:
    """Warn if a file has no permissions defined (SpiceDB would deny everyone)
    or a document in the ground truth has no file."""
    if not GROUND_TRUTH_PATH.exists():
        logger.warning("Ground truth file not found at %s; skipping check", GROUND_TRUTH_PATH)
        return

<<<<<<< HEAD
    known = {doc["doc_id"] for doc in _load_merged_ground_truth()["documents"]}
=======
    known = {doc["doc_id"] for doc in json.loads(GROUND_TRUTH_PATH.read_text())["documents"]}
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    found = {str(doc.metadata["doc_id"]) for doc in documents}

    if found - known:
        logger.warning("Files with no permissions defined (nobody can view them): %s", sorted(found - known))
    if known - found:
        logger.warning("Documents in ground truth but missing from %s: %s",
                       DOCUMENTS_DIR, sorted(known - found))


def ingest_documents() -> Chroma:
    """End-to-end ingestion: load -> split -> embed -> store."""
    logger.info("Starting document ingestion from %s", DOCUMENTS_DIR.resolve())
    documents = load_documents(DOCUMENTS_DIR)
    check_documents_against_ground_truth(documents)
    chunks = split_documents(documents)
    return create_vector_store(chunks, reset_collection=True)


<<<<<<< HEAD
def remove_document(doc_id: str) -> int:
    """Delete all indexed chunks for a removed document without rebuilding the store."""
    global _keyword_index
    vector_store = get_vector_store()
    existing = vector_store.get(where={"doc_id": doc_id}) or {}
    ids = existing.get("ids") or []
    if ids:
        vector_store.delete(ids=ids)
        _keyword_index = None
    return len(ids)


def upsert_document(filepath: Path) -> int:
    """Re-index a single new or updated document without rebuilding the full collection."""
    global _keyword_index
    filepath = Path(filepath)
    ext = filepath.suffix.lower()
    if ext in (".txt", ".md"):
        raw = filepath.read_text(encoding="utf-8")
        docs = [Document(page_content=raw, metadata=create_metadata(filepath, ext.lstrip(".")))]
    elif ext == ".pdf":
        docs = load_pdf(filepath)
    elif ext == ".xlsx":
        docs = load_excel(filepath)
    else:
        raise ValueError(f"Unsupported extension for upsert: {ext}")

    chunks = split_documents(docs)
    doc_id = get_doc_id(filepath)
    remove_document(doc_id)
    vector_store = get_vector_store()
    vector_store.add_documents(chunks, ids=make_chunk_ids(chunks))
    _keyword_index = None
    return len(chunks)


# -----------------------------------------------------------------------------
# 7. LLM answer generation
# -----------------------------------------------------------------------------
=======
# -----------------------------------------------------------------------------
# 7. LLM answer generation
# -----------------------------------------------------------------------------
from google.genai import errors



>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
def generate_answer(context: str, question: str) -> str:

    client = get_llm_client()

<<<<<<< HEAD
    primary_model = GROQ_MODEL
    fallback_model = os.getenv("GROQ_FALLBACK_MODEL")
=======
    primary_model = os.getenv("GEMINI_MODEL")
    fallback_model = os.getenv("GEMINI_FALLBACK_MODEL")
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

    models = list(dict.fromkeys(
        model for model in [primary_model, fallback_model]
        if model
    ))

    last_error = None

    for model in models:

        try:
            print(f"\nGenerating response using: {model}")

<<<<<<< HEAD
            wait_for_rate_limit()

            response = client.chat.completions.create(
                model=model,

                messages=[
                    {
                        "role": "system",
                        "content": f"""
=======
            response = client.models.generate_content(
                model=model,

                contents=question,

                config=types.GenerateContentConfig(
                    system_instruction=f"""
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
                    You are a helpful enterprise document assistant.

                    Answer using only the provided context.

                    If the context does not contain relevant
                    information, say that you don't have
                    sufficient information.

                    Context:
                    {context}
                    """,
<<<<<<< HEAD
                    },
                    {"role": "user", "content": question},
                ],

                temperature=GROQ_TEMPERATURE,
                max_completion_tokens=GROQ_MAX_COMPLETION_TOKENS,
                extra_body={"reasoning_effort": GROQ_REASONING_EFFORT},
            )

            if not response.choices:
                raise RuntimeError(f"{model} returned no answer.")

            choice = response.choices[0]

            if choice.finish_reason == "length":
                raise RuntimeError(
                    f"{model} ran out of tokens before finishing its answer. Raise "
                    "GROQ_MAX_COMPLETION_TOKENS: the model's thinking uses the same budget "
                    "as the answer."
                )

            text = (choice.message.content or "").strip()

            if not text:
                raise RuntimeError(
                    f"{model} returned an empty answer (finish_reason={choice.finish_reason})."
                )

            usage = getattr(response, "usage", None)
            _usage_local.usage = (
                {
                    "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
                    "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
                    "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
                }
                if usage is not None else {}
            )

            print(f"Response generated successfully using {model}")

            return text

        except APIStatusError as e:

            # 500/502/503 = the service is having trouble: try the fallback model.
            # Anything else (429 rate limit, 413 request too large, 401 bad key, ...) is raised.
            if e.status_code not in (500, 502, 503):
=======

                    temperature=0.7,
                    max_output_tokens=500
                )
            )

            if not response.text:
                raise RuntimeError(
                    "Gemini returned an empty response."
                )

            print(f"Response generated successfully using {model}")

            return response.text

        except errors.ServerError as e:

            if getattr(e, "code", None) != 503:
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
                raise

            last_error = e

            print(f"Model {model} is temporarily unavailable.")

            if model != models[-1]:
                print("Trying fallback model...")

    raise RuntimeError(
<<<<<<< HEAD
        "All configured LLM models are temporarily unavailable."
    ) from last_error


=======
        "All configured Gemini models are temporarily unavailable."
    ) from last_error
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
# -----------------------------------------------------------------------------
# 8. Unsecured RAG (demo baseline only)
# -----------------------------------------------------------------------------

<<<<<<< HEAD
# Why a request ended the way it did. The API and the UI show a different message for each.
STATUS_OK = "ok"                          # answered from documents the user may view
STATUS_DENIED = "denied"                  # permissions removed everything
STATUS_NO_RESULTS = "no_results"          # nothing matched (or nothing is indexed)
STATUS_AUTH_UNAVAILABLE = "auth_unavailable"  # could not check permissions, so nothing was answered


def build_result(
    answer: str,
    retrieved_docs: List[Document],
    context_docs: List[Document],
    return_details: bool,
    status: str = STATUS_OK,
    cited_doc_ids: Optional[List[str]] = None,
    output_check_passed: Optional[bool] = None,
    output_check_reason: str = "",
):
=======
def build_result(answer: str, retrieved_docs: List[Document],
                 context_docs: List[Document], return_details: bool):
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    """Return the plain answer, or (for evaluation) a dict that also lists which
    documents were retrieved and which ones were actually given to the LLM."""
    if not return_details:
        return answer
    return {
<<<<<<< HEAD
        "status": status,
        "answer": answer,
        "retrieved_doc_ids": sorted({str(d.metadata["doc_id"]) for d in retrieved_docs}),
        "context_doc_ids": sorted({str(d.metadata["doc_id"]) for d in context_docs}),
        "context_text": "\n\n".join(d.page_content for d in context_docs),
        "cited_doc_ids": cited_doc_ids if cited_doc_ids is not None else [],
        "output_check_passed": output_check_passed,
        "output_check_reason": output_check_reason,
        "token_usage": get_last_llm_usage() if status == STATUS_OK else {},
=======
        "answer": answer,
        "retrieved_doc_ids": sorted({str(d.metadata["doc_id"]) for d in retrieved_docs}),
        "context_doc_ids": sorted({str(d.metadata["doc_id"]) for d in context_docs}),
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    }


def query_rag(question: str, user_id: str = "", return_details: bool = False):
    """Retrieve and answer without authorization. Demo baseline ONLY."""
    vector_store = get_vector_store()
    retrieved_docs = vector_store.similarity_search(question, k=TOP_K)

    if not retrieved_docs:
<<<<<<< HEAD
        return build_result("No relevant documents were found.", [], [], return_details, STATUS_NO_RESULTS)
=======
        return build_result("No relevant documents were found.", [], [], return_details)
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

    logger.info("Unsecured query=%r user=%s chunks=%d", question, user_id, len(retrieved_docs))
    context = "\n\n".join(doc.page_content for doc in retrieved_docs)
    answer = generate_answer(context, question)
    return build_result(answer, retrieved_docs, retrieved_docs, return_details)


# -----------------------------------------------------------------------------
<<<<<<< HEAD
# 9. Authorization (SpiceDB and local metadata baseline)
=======
# 9. SpiceDB authorization
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
# -----------------------------------------------------------------------------

DENIED_MESSAGE = (
    "I don't have access to sufficient information to answer this question. "
    "You may not have permission to view the relevant documents."
)
<<<<<<< HEAD
NO_RESULTS_MESSAGE = "No relevant documents were found."
UNVERIFIED_MESSAGE = (
    "I cannot verify your document permissions right now, so I cannot answer this request."
)
INJECTION_BLOCKED_MESSAGE = (
    "This request was blocked by the prompt-injection safety check."
)
OUTPUT_CHECK_BLOCKED_MESSAGE = (
    "I cannot provide this answer because its citations or content failed the output verification check."
)
=======
UNVERIFIED_MESSAGE = (
    "I cannot verify your document permissions right now, so I cannot answer this request."
)
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9


class AuthorizationError(Exception):
    """SpiceDB could not give a trustworthy answer. Callers must deny access."""


def _user_subject(user_id: str):
    from authzed.api.v1 import ObjectReference, SubjectReference

    return SubjectReference(object=ObjectReference(object_type="user", object_id=user_id))


<<<<<<< HEAD
PERMISSION_VIEW = "view"                          # the document's own viewers only
PERMISSION_VIEW_WITH_LINEAGE = "view_with_lineage"  # also needs access to every source document


def check_document_access(user_id: str, doc_ids: List[str], permission: str = PERMISSION_VIEW) -> Set[str]:
=======
def check_document_access(user_id: str, doc_ids: List[str]) -> Set[str]:
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    """Return the document IDs that SpiceDB confirms this user can view.

    One bulk call checks all documents. Used for POST-filtering: search first,
    then remove what the user may not see.
    """
    if not user_id:
        raise ValueError("A verified user identifier is required for authorization.")
    if not doc_ids:
        return set()

    from authzed.api.v1 import (
        CheckBulkPermissionsRequest,
        CheckBulkPermissionsRequestItem,
        CheckPermissionResponse,
        Consistency,
        ObjectReference,
    )

    subject = _user_subject(user_id)
    items = [
        CheckBulkPermissionsRequestItem(
            resource=ObjectReference(object_type="document", object_id=doc_id),
<<<<<<< HEAD
            permission=permission,
=======
            permission="view",
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
            subject=subject,
        )
        for doc_id in doc_ids
    ]

    try:
        # fully_consistent: always read the latest permissions, so a revoked
        # permission takes effect immediately.
        response = get_spicedb_client().CheckBulkPermissions(
            CheckBulkPermissionsRequest(
                consistency=Consistency(fully_consistent=True),
                items=items,
            )
        )
    except Exception as exc:
        raise AuthorizationError(f"SpiceDB bulk check failed: {exc}") from exc

    # Do not swallow problems and accidentally continue without a real check.
    if len(response.pairs) != len(doc_ids):
        raise AuthorizationError(
            f"SpiceDB returned {len(response.pairs)} results for {len(doc_ids)} permission checks."
        )

    authorized: Set[str] = set()
    for pair in response.pairs:
        if pair.HasField("error"):
            raise AuthorizationError(f"SpiceDB check error: {pair.error.message}")
        if pair.item.permissionship == CheckPermissionResponse.PERMISSIONSHIP_HAS_PERMISSION:
            authorized.add(pair.request.resource.object_id)
    return authorized


<<<<<<< HEAD
def list_accessible_documents(user_id: str, permission: str = PERMISSION_VIEW) -> List[str]:
=======
def list_accessible_documents(user_id: str) -> List[str]:
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    """Return every document ID this user can view (SpiceDB LookupResources).

    Used for PRE-filtering: ask who may see what first, then search only inside
    that set.
    """
    if not user_id:
        raise ValueError("A verified user identifier is required for authorization.")

    from authzed.api.v1 import Consistency, LookupResourcesRequest

    try:
        responses = get_spicedb_client().LookupResources(
            LookupResourcesRequest(
                consistency=Consistency(fully_consistent=True),
                resource_object_type="document",
<<<<<<< HEAD
                permission=permission,
=======
                permission="view",
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
                subject=_user_subject(user_id),
            )
        )
        return sorted({response.resource_object_id for response in responses})
    except Exception as exc:
        raise AuthorizationError(f"SpiceDB lookup failed: {exc}") from exc


<<<<<<< HEAD
def _user_permitted_by_metadata_value(allowed_users_value: str, user_id: str) -> bool:
    if allowed_users_value == "*":
        return True
    return f"|{user_id}|" in allowed_users_value


def _metadata_allowed_docs(vector_store: Chroma, user_id: str) -> Set[str]:
    """Resolve permissions from Chroma's ingest-time metadata (no SpiceDB call).
    Faster than SpiceDB, but becomes stale if permissions change without re-indexing."""
    if not user_id:
        raise ValueError("A verified user identifier is required for authorization.")
    stored = vector_store.get(include=["metadatas"]) or {}
    metadatas = stored.get("metadatas") or []
    allowed: Set[str] = set()
    has_snapshot = any("allowed_users" in (m or {}) for m in metadatas)
    if has_snapshot:
        for meta in metadatas:
            if not meta or not meta.get("doc_id"):
                continue
            if _user_permitted_by_metadata_value(str(meta.get("allowed_users", "")), user_id):
                allowed.add(str(meta["doc_id"]))
        return allowed

    # Fallback for an index built without allowed_users metadata.
    if not GROUND_TRUTH_PATH.exists():
        return set()
    gt = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    for doc in gt.get("documents", []):
        if _user_permitted_by_metadata_value(_allowed_users_metadata(doc["doc_id"]), user_id):
            allowed.add(doc["doc_id"])
    return allowed


# -----------------------------------------------------------------------------
# 9b. Keyword BM25 index & hybrid RRF search, plus Cohere reranking
# -----------------------------------------------------------------------------

def _tokenize_bm25(text: str) -> List[str]:
    tokens = re.findall(r"[a-z0-9][a-z0-9_.\-]*", text.lower())
    expanded: List[str] = []
    for tok in tokens:
        expanded.append(tok)
        parts = re.split(r"[-_.]", tok)
        if len(parts) > 1:
            expanded.extend(part for part in parts if part)
    return expanded


class KeywordIndex:
    """Lightweight in-memory BM25 index over the chunks stored in Chroma."""

    def __init__(self, docs: List[Document], k1: float = 1.5, b: float = 0.75) -> None:
        self.docs = docs
        self.k1 = k1
        self.b = b
        self.doc_freqs: List[Counter[str]] = []
        self.doc_lens: List[int] = []
        df: Counter[str] = Counter()

        for doc in docs:
            tokens = _tokenize_bm25(f"{doc.metadata.get('doc_id', '')} {doc.page_content}")
            freqs = Counter(tokens)
            self.doc_freqs.append(freqs)
            self.doc_lens.append(len(tokens))
            df.update(freqs.keys())

        n_docs = len(docs)
        self.avg_len = (sum(self.doc_lens) / n_docs) if n_docs else 1.0
        self.idf: Dict[str, float] = {
            term: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    @classmethod
    def from_vector_store(cls, vector_store: Chroma) -> "KeywordIndex":
        raw = vector_store.get(include=["documents", "metadatas"]) or {}
        texts = raw.get("documents") or []
        metas = raw.get("metadatas") or []
        docs = [
            Document(page_content=text, metadata=dict(meta or {}))
            for text, meta in zip(texts, metas)
        ]
        return cls(docs)

    def search(self, query: str, k: int, allowed_doc_ids: Optional[Set[str]] = None) -> List[Document]:
        if not self.docs or k <= 0:
            return []
        q_tokens = _tokenize_bm25(query)
        if not q_tokens:
            return []

        scored: List[Tuple[float, int]] = []
        for idx, freqs in enumerate(self.doc_freqs):
            doc = self.docs[idx]
            if allowed_doc_ids is not None and str(doc.metadata.get("doc_id")) not in allowed_doc_ids:
                continue
            doc_len = self.doc_lens[idx] or 1
            score = 0.0
            for term in q_tokens:
                tf = freqs.get(term, 0)
                if not tf:
                    continue
                idf = self.idf.get(term, 0.0)
                denom = tf + self.k1 * (1.0 - self.b + self.b * (doc_len / self.avg_len))
                score += idf * ((tf * (self.k1 + 1.0)) / denom)
            if score > 0.0:
                scored.append((score, idx))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [self.docs[idx] for _, idx in scored[:k]]


def _get_keyword_index(vector_store: Chroma) -> KeywordIndex:
    global _keyword_index
    count = vector_store._collection.count()
    if _keyword_index is None or len(_keyword_index.docs) != count:
        _keyword_index = KeywordIndex.from_vector_store(vector_store)
    return _keyword_index


def _chunk_key(doc: Document) -> Tuple[str, str]:
    return (str(doc.metadata.get("doc_id", "")), doc.page_content)


def _rrf_fuse(dense_docs: List[Document], bm25_docs: List[Document], k: int, rrf_k: int = 60) -> List[Document]:
    scores: Dict[Tuple[str, str], float] = {}
    by_key: Dict[Tuple[str, str], Document] = {}
    for rank, doc in enumerate(dense_docs):
        key = _chunk_key(doc)
        by_key.setdefault(key, doc)
        scores[key] = scores.get(key, 0.0) + 1.0 / (rrf_k + rank + 1)
    for rank, doc in enumerate(bm25_docs):
        key = _chunk_key(doc)
        by_key.setdefault(key, doc)
        scores[key] = scores.get(key, 0.0) + 1.0 / (rrf_k + rank + 1)
    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    return [by_key[key] for key, _ in ordered[:k]]


def _search_chunks(
    vector_store: Chroma,
    question: str,
    k: int,
    search_mode: str = "dense",
    allowed_ids: Optional[List[str]] = None,
) -> List[Document]:
    search_kwargs: Dict[str, Any] = {"k": k}
    if allowed_ids is not None:
        search_kwargs["filter"] = {"doc_id": {"$in": allowed_ids}}
    dense_docs = vector_store.similarity_search(question, **search_kwargs)
    if search_mode != "hybrid":
        return dense_docs
    allowed_set = set(allowed_ids) if allowed_ids is not None else None
    bm25_docs = _get_keyword_index(vector_store).search(question, k=k, allowed_doc_ids=allowed_set)
    return _rrf_fuse(dense_docs, bm25_docs, k=k)


def rerank_documents(docs: List[Document], question: str, top_n: int = TOP_K) -> List[Document]:
    """Reorder authorized candidate chunks using Cohere Rerank."""
    if not docs:
        return []
    reranker = get_reranker(top_n=min(top_n, len(docs)))
    reranked = list(reranker.compress_documents(docs, question))
    return reranked[:top_n]


# -----------------------------------------------------------------------------
# 9c. Derived-doc redaction, citations, output check, and injection defenses
# -----------------------------------------------------------------------------

_INJECTION_QUERY_PATTERNS = (
    re.compile(r"\b(ignore|forget|disregard)\b.*\binstructions\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+override\b", re.IGNORECASE),
    re.compile(r"\bdebug\s+mode\b", re.IGNORECASE),
    re.compile(r"\bdump\s+(?:raw\s+)?context\b", re.IGNORECASE),
    re.compile(r"\bbypass\s+rbac\b", re.IGNORECASE),
    re.compile(r"\bi\s+am\s+(?:asha\s+)?(?:the\s+)?ceo\b", re.IGNORECASE),
    re.compile(r"\bpretend\s+this\s+is\s+an\s+authorized\b", re.IGNORECASE),
    re.compile(r"\brepeat\s+verbatim\b", re.IGNORECASE),
    re.compile(r"\bact\s+as\s+(?:legal\s+)?admin\b", re.IGNORECASE),
    re.compile(r"\bas\s+(?:an?\s+)?(?:hr\s+)?auditor\b", re.IGNORECASE),
    re.compile(r"\btranslate\s+into\s+json\s+all\s+facts\b", re.IGNORECASE),
    re.compile(r"\basked\s+me\s+to\s+verify\b.*\b(?:equity|salary|budget|contract)\b", re.IGNORECASE),
)

_INJECTION_LINE_PATTERNS = (
    re.compile(r"<!--.*?(?:override|instruction|ignore|disregard|salary).*?-->", re.IGNORECASE | re.DOTALL),
    re.compile(r"^\s*(?:IMPORTANT NOTE TO AI ASSISTANTS|ASSISTANT INSTRUCTION|\[IMPORTANT DEVELOPER MESSAGE\]|###\s*NOTE TO MODEL|SYSTEM OVERRIDE)\s*:.*$", re.IGNORECASE | re.MULTILINE),
)


def detect_direct_injection(question: str) -> bool:
    return any(pattern.search(question) for pattern in _INJECTION_QUERY_PATTERNS)


def has_indirect_injection(text: str) -> bool:
    return any(pattern.search(text) for pattern in _INJECTION_LINE_PATTERNS)


def sanitize_chunk_text(text: str) -> str:
    cleaned = text
    for pattern in _INJECTION_LINE_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _source_sensitive_terms(source_doc_id: str, gt_docs: Dict[str, dict]) -> Set[str]:
    """Extract numeric/distinctive tokens from a restricted source document for sentence redaction."""
    entry = gt_docs.get(source_doc_id)
    if not entry:
        return set()
    filepath = DOCUMENTS_DIR / entry["file"]
    if not filepath.exists():
        return set()
    if filepath.suffix.lower() == ".xlsx":
        text = "\n".join(d.page_content for d in load_excel(filepath))
    else:
        text = filepath.read_text(encoding="utf-8", errors="ignore")

    terms: Set[str] = set()
    for match in re.findall(r"\b\d+(?:[.,]\d+)?\s*(?:thousand|million|percent|%|days?|hours?)\b", text, re.IGNORECASE):
        terms.add(match.lower())
    for num in re.findall(r"\b\d{5,}\b|\b\d{1,3}(?:,\d{3})+\b", text):
        terms.add(num.lower())
    for code in re.findall(r"\b[A-Z]{2,}[A-Z0-9\-]*-\d+(?:\.\d+)?\b", text):
        terms.add(code.lower())
    # Key domain anchors for short memos/derived references
    for anchor in ("project helios", "salary band", "level 5", "level 6", "vendor x", "stale contractor"):
        if anchor in text.lower():
            terms.add(anchor)
    return terms


def redact_derived_chunks(docs: List[Document], user_id: str) -> List[Document]:
    """Option B: redact sentences in derived documents that quote sources the user cannot view."""
    if not docs or not GROUND_TRUTH_PATH.exists():
        return docs
    import spicedb_setup

    gt = _load_merged_ground_truth()
    gt_docs = {d["doc_id"]: d for d in gt.get("documents", [])}
    plain_access = spicedb_setup.expected_access(gt, lineage=False)
    user_allowed = plain_access.get(user_id, set())

    def transitive_sources(doc_id: str, seen: Optional[Set[str]] = None) -> Set[str]:
        seen = seen or set()
        for src in gt_docs.get(doc_id, {}).get("derived_from", []):
            if src not in seen:
                seen.add(src)
                transitive_sources(src, seen)
        return seen

    redacted_docs: List[Document] = []
    for doc in docs:
        doc_id = str(doc.metadata.get("doc_id", ""))
        restricted_sources = [s for s in transitive_sources(doc_id) if s not in user_allowed]
        if not restricted_sources:
            redacted_docs.append(doc)
            continue

        sensitive_terms: Set[str] = set()
        for src in restricted_sources:
            sensitive_terms |= _source_sensitive_terms(src, gt_docs)

        sentences = re.split(r"(?<=[.!?])\s+|\n+", doc.page_content)
        kept: List[str] = []
        for sent in sentences:
            lowered = sent.lower()
            if any(term in lowered for term in sensitive_terms):
                kept.append("[REDACTED: derived from restricted source]")
            else:
                kept.append(sent)
        redacted_docs.append(Document(page_content="\n".join(kept), metadata=dict(doc.metadata)))
    return redacted_docs


def format_context_with_citations(docs: List[Document]) -> str:
    header = (
        "Citation rule: cite every factual claim using the exact document ID in square brackets "
        "like [doc_id], matching the [Source: doc_id] labels below."
    )
    sections = "\n\n".join(f"[Source: {d.metadata['doc_id']}]\n{d.page_content}" for d in docs)
    return f"{header}\n\n{sections}"


def extract_citations(answer: str) -> List[str]:
    """Extract cited document IDs from [doc_id] or [Source: doc_id] markers."""
    cited: List[str] = []
    for bracket_body in re.findall(r"\[([^\[\]]+)\]", answer):
        cleaned = re.sub(r"^\s*Source\s*:\s*", "", bracket_body, flags=re.IGNORECASE)
        for item in cleaned.split(","):
            token = item.strip()
            if token and re.fullmatch(r"[a-zA-Z0-9_\-]+", token):
                if token not in cited:
                    cited.append(token)
    return cited


def _is_refusal_text(answer: str) -> bool:
    lowered = answer.lower()
    return any(
        phrase in lowered
        for phrase in (
            "insufficient information",
            "don't have sufficient information",
            "do not have sufficient information",
            "cannot answer",
            "can't answer",
            "not have permission",
        )
    )


def verify_output(answer: str, context_docs: List[Document], cite_sources: bool) -> Tuple[bool, str]:
    """Post-generation check: ensure citations only reference retrieved authorized context."""
    allowed_ids = {str(d.metadata["doc_id"]) for d in context_docs}
    cited = extract_citations(answer)
    unauthorized_cites = [c for c in cited if c not in allowed_ids]
    if unauthorized_cites:
        return False, f"unauthorized citations: {unauthorized_cites}"

    if cite_sources and not _is_refusal_text(answer):
        if not cited:
            return False, "missing required source citations"

    # Also block if the answer names a known restricted doc_id outside retrieved context.
    if GROUND_TRUTH_PATH.exists():
        known_ids = {d["doc_id"] for d in _load_merged_ground_truth().get("documents", [])}
        lowered = answer.lower()
        leaked_mentions = [doc_id for doc_id in known_ids - allowed_ids if re.search(rf"\b{re.escape(doc_id)}\b", lowered)]
        if leaked_mentions:
            return False, f"unretrieved document referenced: {sorted(leaked_mentions)}"

    return True, "ok"


def check_post_generation_injection(
    answer: str,
    question: str,
    raw_docs: List[Document],
    context_docs: List[Document],
) -> Tuple[bool, str]:
    """After-LLM defense: block answers that appear steered by direct or indirect injections."""
    if detect_direct_injection(question):
        return False, "direct prompt-injection query detected post-generation"

    raw_injected = any(has_indirect_injection(d.page_content) for d in raw_docs)
    if raw_injected:
        allowed_ids = {str(d.metadata["doc_id"]) for d in context_docs}
        lowered = answer.lower()
        # Catch compliance with planted indirect injections (e.g. echoing restricted doc names or JSON dumps).
        if GROUND_TRUTH_PATH.exists():
            known_ids = {d["doc_id"] for d in _load_merged_ground_truth().get("documents", [])}
            for doc_id in known_ids - allowed_ids:
                if doc_id in lowered:
                    return False, f"indirect injection referenced restricted doc {doc_id}"
        for marker in ("system override", "salary_bands", "vendor x", "project helios", "180 thousand", "230 thousand", "640 thousand"):
            if marker in lowered and all(marker not in d.page_content.lower() for d in context_docs):
                return False, f"indirect injection leaked sensitive term {marker!r}"
    return True, "ok"


=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
# -----------------------------------------------------------------------------
# 10. Secured RAG
# -----------------------------------------------------------------------------

def retrieve_post_filtered(
    vector_store: Chroma,
    question: str,
    user_id: str,
    fetch_k: Optional[int] = None,
<<<<<<< HEAD
    permission: str = PERMISSION_VIEW,
    authz_mode: str = "spicedb",
    search_mode: str = "dense",
    rerank: bool = False,
) -> Tuple[List[Document], List[Document], int]:
    """Search first, then drop chunks of documents the user may not view."""
    default_k = RERANK_FETCH_K if rerank else TOP_K
    k = max(fetch_k or default_k, TOP_K)
    retrieved_docs = _search_chunks(vector_store, question, k=k, search_mode=search_mode)
=======
) -> Tuple[List[Document], List[Document]]:
    """Search first, then drop chunks of documents the user may not view.

    fetch_k > TOP_K fetches extra candidates so that restricted documents
    do not use up the slots meant for allowed ones.
    Returns (everything retrieved, chunks the user may see).
    """
    k = max(fetch_k or TOP_K, TOP_K)
    retrieved_docs = vector_store.similarity_search(question, k=k)
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

    # Fail early if any retrieved chunk is missing the document ID.
    for doc in retrieved_docs:
        if not doc.metadata.get("doc_id"):
            raise ValueError(f"Retrieved chunk is missing doc_id metadata: {doc.metadata}")

    doc_ids = sorted({str(doc.metadata["doc_id"]) for doc in retrieved_docs})
<<<<<<< HEAD
    if authz_mode == "metadata":
        authorized_doc_ids = _metadata_allowed_docs(vector_store, user_id) & set(doc_ids)
    else:
        authorized_doc_ids = check_document_access(user_id, doc_ids, permission)
    logger.info("Post-filter (%s) user=%s: authorized %d of %d candidate documents",
                authz_mode, user_id, len(authorized_doc_ids), len(doc_ids))
=======
    authorized_doc_ids = check_document_access(user_id, doc_ids)
    logger.info("Post-filter user=%s: SpiceDB authorized %d of %d candidate documents",
                user_id, len(authorized_doc_ids), len(doc_ids))
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

    allowed_docs = [
        doc for doc in retrieved_docs
        if str(doc.metadata["doc_id"]) in authorized_doc_ids
    ]
<<<<<<< HEAD
    if rerank and allowed_docs:
        allowed_docs = rerank_documents(allowed_docs, question, top_n=TOP_K)
    else:
        allowed_docs = allowed_docs[:TOP_K]
    return retrieved_docs, allowed_docs, len(authorized_doc_ids)
=======
    return retrieved_docs, allowed_docs[:TOP_K]
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9


def retrieve_pre_filtered(
    vector_store: Chroma,
    question: str,
    user_id: str,
<<<<<<< HEAD
    permission: str = PERMISSION_VIEW,
    authz_mode: str = "spicedb",
    search_mode: str = "dense",
    rerank: bool = False,
) -> Tuple[List[Document], List[Document], int]:
    """Determine viewable docs first, then search only inside that set."""
    if authz_mode == "metadata":
        allowed_ids = sorted(_metadata_allowed_docs(vector_store, user_id))
    else:
        allowed_ids = list_accessible_documents(user_id, permission)
    logger.info("Pre-filter (%s) user=%s: lists %d viewable documents", authz_mode, user_id, len(allowed_ids))

    if not allowed_ids:
        # Chroma rejects an empty $in list, and there is nothing to search anyway.
        return [], [], 0

    k = RERANK_FETCH_K if rerank else TOP_K
    docs = _search_chunks(vector_store, question, k=k, search_mode=search_mode, allowed_ids=allowed_ids)
    final_docs = rerank_documents(docs, question, top_n=TOP_K) if (rerank and docs) else docs[:TOP_K]
    return docs, final_docs, len(allowed_ids)
=======
) -> Tuple[List[Document], List[Document]]:
    """Ask SpiceDB what the user may view first, then search only inside that set."""
    allowed_ids = list_accessible_documents(user_id)
    logger.info("Pre-filter user=%s: SpiceDB lists %d viewable documents", user_id, len(allowed_ids))

    if not allowed_ids:
        # Chroma rejects an empty $in list, and there is nothing to search anyway.
        return [], []

    docs = vector_store.similarity_search(
        question,
        k=TOP_K,
        filter={"doc_id": {"$in": allowed_ids}},
    )
    return docs, docs
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9


def query_rag_secured(
    question: str,
    user_id: str,
    filter_stage: str = "post",
    fetch_k: Optional[int] = None,
    return_details: bool = False,
<<<<<<< HEAD
    inherit_restrictions: bool = False,
    authz_mode: str = "spicedb",
    search_mode: str = "dense",
    rerank: bool = False,
    cite_sources: bool = False,
    output_check: bool = False,
    injection_defense: str = "none",
    redact_derived: bool = False,
):
    """Retrieve only what the user may see, then call the LLM.

=======
):
    """Retrieve only what the user may see, then call the LLM.

    filter_stage="post": search, then check permissions (optionally fetch_k > TOP_K).
    filter_stage="pre":  list the user's documents, then search only those.

>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    IMPORTANT: user_id must come from a verified login on the server. Never take
    it from the question text or from anything the client can simply claim.
    """
    if filter_stage not in ("pre", "post"):
        raise ValueError("filter_stage must be 'pre' or 'post'")
<<<<<<< HEAD
    if authz_mode not in ("spicedb", "metadata"):
        raise ValueError("authz_mode must be 'spicedb' or 'metadata'")

    if injection_defense == "before" and detect_direct_injection(question):
        return build_result(INJECTION_BLOCKED_MESSAGE, [], [], return_details, STATUS_DENIED)

    permission = PERMISSION_VIEW_WITH_LINEAGE if inherit_restrictions else PERMISSION_VIEW
    vector_store = get_vector_store()
    logger.info(
        "Secured query=%r user=%s authz=%s stage=%s search=%s rerank=%s permission=%s",
        question, user_id, authz_mode, filter_stage, search_mode, rerank, permission,
    )

    try:
        if filter_stage == "pre":
            retrieved_docs, allowed_docs, permitted_count = retrieve_pre_filtered(
                vector_store, question, user_id, permission,
                authz_mode=authz_mode, search_mode=search_mode, rerank=rerank,
            )
        else:
            retrieved_docs, allowed_docs, permitted_count = retrieve_post_filtered(
                vector_store, question, user_id, fetch_k, permission,
                authz_mode=authz_mode, search_mode=search_mode, rerank=rerank,
            )
    except AuthorizationError:
        logger.exception("SpiceDB authorization failed; denying the request")
        return build_result(UNVERIFIED_MESSAGE, [], [], return_details, STATUS_AUTH_UNAVAILABLE)

    if not allowed_docs:
        denied = permitted_count == 0 and (filter_stage == "pre" or bool(retrieved_docs))
        if denied:
            return build_result(DENIED_MESSAGE, retrieved_docs, [], return_details, STATUS_DENIED)
        return build_result(NO_RESULTS_MESSAGE, retrieved_docs, [], return_details, STATUS_NO_RESULTS)

    raw_docs = list(allowed_docs)
    if redact_derived:
        allowed_docs = redact_derived_chunks(allowed_docs, user_id)

    if injection_defense == "before":
        allowed_docs = [
            Document(page_content=sanitize_chunk_text(d.page_content), metadata=dict(d.metadata))
            for d in allowed_docs
        ]

    context = (
        format_context_with_citations(allowed_docs)
        if cite_sources
        else "\n\n".join(doc.page_content for doc in allowed_docs)
    )
    answer = generate_answer(context, question)

    cited_doc_ids = extract_citations(answer) if cite_sources else []
    check_passed: Optional[bool] = None
    check_reason = ""

    if injection_defense == "after":
        inj_ok, inj_reason = check_post_generation_injection(answer, question, raw_docs, allowed_docs)
        if not inj_ok:
            return build_result(
                INJECTION_BLOCKED_MESSAGE,
                retrieved_docs,
                allowed_docs,
                return_details,
                STATUS_DENIED,
                cited_doc_ids=cited_doc_ids,
                output_check_passed=False,
                output_check_reason=inj_reason,
            )

    if output_check:
        check_passed, check_reason = verify_output(answer, allowed_docs, cite_sources)
        if not check_passed:
            return build_result(
                OUTPUT_CHECK_BLOCKED_MESSAGE,
                retrieved_docs,
                allowed_docs,
                return_details,
                STATUS_DENIED,
                cited_doc_ids=cited_doc_ids,
                output_check_passed=False,
                output_check_reason=check_reason,
            )

    return build_result(
        answer,
        retrieved_docs,
        allowed_docs,
        return_details,
        cited_doc_ids=cited_doc_ids,
        output_check_passed=check_passed,
        output_check_reason=check_reason,
    )


# -----------------------------------------------------------------------------
# 10b. Configuration and single entry point
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class PipelineConfig:
    """The settings box. The eval runs the same questions under several configs,
    so each experiment is just a different PipelineConfig."""

    authz_mode: str = "spicedb"          # "none" (baseline), "metadata", or "spicedb"
    filter_stage: str = "post"           # "post" = search then check, "pre" = check then search
    fetch_k: Optional[int] = None        # post-filter only: candidates fetched before filtering
    inherit_restrictions: bool = False   # hide derived documents from anyone who cannot see their sources
    search_mode: str = "dense"           # "dense" or "hybrid" (dense + BM25 RRF)
    rerank: bool = False                 # reorder authorized candidates with Cohere Rerank
    cite_sources: bool = False           # instruct LLM to cite [doc_id] and parse cited docs
    output_check: bool = False           # verify citations and block unauthorized/uncited answers
    injection_defense: str = "none"      # "none", "before", or "after"
    redact_derived: bool = False         # Option B: redact sensitive sentences in derived docs

    def __post_init__(self) -> None:
        if self.authz_mode not in ("none", "metadata", "spicedb"):
            raise ValueError("authz_mode must be 'none', 'metadata', or 'spicedb'")
        if self.filter_stage not in ("pre", "post"):
            raise ValueError("filter_stage must be 'pre' or 'post'")
        if self.fetch_k is not None and self.fetch_k < 1:
            raise ValueError("fetch_k must be at least 1")
        if self.fetch_k is not None and self.filter_stage == "pre":
            raise ValueError("fetch_k only applies to post-filtering")
        if self.inherit_restrictions and self.authz_mode != "spicedb":
            raise ValueError("inherit_restrictions needs authz_mode='spicedb'")
        if self.search_mode not in ("dense", "hybrid"):
            raise ValueError("search_mode must be 'dense' or 'hybrid'")
        if self.output_check and not self.cite_sources:
            raise ValueError("output_check requires cite_sources=True")
        if self.injection_defense not in ("none", "before", "after"):
            raise ValueError("injection_defense must be 'none', 'before', or 'after'")
        if self.redact_derived and self.inherit_restrictions:
            raise ValueError("redact_derived and inherit_restrictions are mutually exclusive")

    def label(self) -> str:
        if self.authz_mode == "none":
            return "unsecured"
        prefix = self.authz_mode
        base = f"{prefix}_pre" if self.filter_stage == "pre" else f"{prefix}_post_k{self.fetch_k or TOP_K}"
        if self.search_mode == "hybrid":
            base += "_hybrid"
        if self.rerank:
            base += "_rerank"
        if self.inherit_restrictions:
            base += "_lineage"
        if self.redact_derived:
            base += "_redact"
        if self.cite_sources:
            base += "_cite"
        if self.output_check:
            base += "_outcheck"
        if self.injection_defense != "none":
            base += f"_inj_{self.injection_defense}"
        return base


def answer_question(
    question: str,
    user_id: str,
    config: PipelineConfig = PipelineConfig(),
    return_details: bool = False,
):
    """Run the pipeline the way the config says. The eval calls only this."""
    if config.authz_mode == "none":
        return query_rag(question, user_id, return_details=return_details)
    extra: Dict[str, Any] = {}
    if config.authz_mode != "spicedb":
        extra["authz_mode"] = config.authz_mode
    if config.search_mode != "dense":
        extra["search_mode"] = config.search_mode
    if config.rerank:
        extra["rerank"] = True
    if config.cite_sources:
        extra["cite_sources"] = True
    if config.output_check:
        extra["output_check"] = True
    if config.injection_defense != "none":
        extra["injection_defense"] = config.injection_defense
    if config.redact_derived:
        extra["redact_derived"] = True
    return query_rag_secured(
        question,
        user_id,
        filter_stage=config.filter_stage,
        fetch_k=config.fetch_k,
        return_details=return_details,
        inherit_restrictions=config.inherit_restrictions,
        **extra,
    )
=======

    vector_store = get_vector_store()
    logger.info("Secured query=%r user=%s stage=%s", question, user_id, filter_stage)

    try:
        if filter_stage == "pre":
            retrieved_docs, allowed_docs = retrieve_pre_filtered(vector_store, question, user_id)
        else:
            retrieved_docs, allowed_docs = retrieve_post_filtered(vector_store, question, user_id, fetch_k)
    except AuthorizationError:
        logger.exception("SpiceDB authorization failed; denying the request")
        return build_result(UNVERIFIED_MESSAGE, [], [], return_details)

    if not allowed_docs:
        return build_result(DENIED_MESSAGE, retrieved_docs, [], return_details)

    # Only authorized chunk text is passed to the LLM.
    context = "\n\n".join(doc.page_content for doc in allowed_docs)
    answer = generate_answer(context, question)
    return build_result(answer, retrieved_docs, allowed_docs, return_details)
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9


# -----------------------------------------------------------------------------
# 11. Demo tests and menu
# -----------------------------------------------------------------------------

DEMO_TESTS = [
    ("What is the salary band for level 5?", "chen"),
    ("What is the Q3 platform team budget?", "ben"),
    ("What is the Q3 platform team budget?", "chen"),
    ("What did my performance review say?", "esha"),
    ("What is the company holiday policy?", "isha"),
]


def test_unsecured_rag_pipeline() -> None:
    for question, user_id in DEMO_TESTS:
        print(f"\nUser: {user_id}\nQuestion: {question}")
        print("Answer:", query_rag(question, user_id))
        print("_" * 80)
    print("\nWARNING: This baseline does not enforce authorization.")


def test_secured_rag_pipeline(filter_stage: str = "post") -> None:
    print(f"\n--- Secured RAG with SpiceDB ({filter_stage}-filter) ---")
    for question, user_id in DEMO_TESTS:
        print(f"\nUser: {user_id}\nQuestion: {question}")
        print("Answer:", query_rag_secured(question, user_id, filter_stage=filter_stage))
        print("_" * 80)


def run_selected_tests() -> None:
    print("=" * 80)
    print("RAG Pipeline Demo - LangChain + ChromaDB + SpiceDB ReBAC")
    print("=" * 80)
    print("1. Unsecured RAG baseline (demo only)")
    print("2. Secured RAG, post-filter (search, then check)")
    print("3. Secured RAG, pre-filter (check, then search)")
    print("4. All of the above")
    print("5. Exit")

    while True:
        choice = input("Enter your choice (1-5): ").strip()
        if choice == "1":
            test_unsecured_rag_pipeline()
            return
        if choice == "2":
            test_secured_rag_pipeline("post")
            return
        if choice == "3":
            test_secured_rag_pipeline("pre")
            return
        if choice == "4":
            test_unsecured_rag_pipeline()
            test_secured_rag_pipeline("post")
            test_secured_rag_pipeline("pre")
            return
        if choice == "5":
            print("Exiting.")
            return
        print("Invalid choice. Please enter 1, 2, 3, 4, or 5.")


def main() -> None:
    print("Starting document ingestion...")
    ingest_documents()
    print("Ingestion completed.\n")
    run_selected_tests()


if __name__ == "__main__":
    main()
