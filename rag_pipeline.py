from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, List, Optional, Set, Tuple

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
from langchain_google_genai import ChatGoogleGenerativeAI


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

load_dotenv()

DOCUMENTS_DIR = Path(os.getenv("DOCUMENTS_DIR", "documents"))
CHROMA_DIR = Path(os.getenv("CHROMA_DIR", "db/chrom_db"))
COLLECTION_NAME = os.getenv("CHROMA_COLLECTION", "enterprise_docs")
COHERE_EMBEDDING_MODEL = os.getenv("COHERE_EMBEDDING_MODEL", "embed-v5.0-pro")
LLM_MODEL = os.getenv("LLM_MODEL", "")
TOP_K = int(os.getenv("RAG_TOP_K", "3"))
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
_spicedb_client: Any = None



# -----------------------------------------------------------------------------
# Client initialization
# -----------------------------------------------------------------------------

def get_embeddings() -> CohereEmbeddings:
    """Return the same embedding model for indexing and querying."""
    if not os.getenv("COHERE_API_KEY"):
        raise RuntimeError("COHERE_API_KEY is missing. Add it to your .env file.")
    return CohereEmbeddings(model="embed-v5.0-pro")


def get_spicedb_client():
    """Create the SpiceDB client lazily (only needed for secured queries)."""
    global _spicedb_client
    if _spicedb_client is None:
        token = os.getenv("SPICEDB_TOKEN")
        if not token:
            raise RuntimeError(
                "SPICEDB_TOKEN is missing. Add it to your .env file."
            )

        from authzed.api.v1 import Client
        from grpcutil import insecure_bearer_token_credentials

        _spicedb_client = Client(
            SPICEDB_ENDPOINT,
            insecure_bearer_token_credentials(token),
        )
    return _spicedb_client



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
# -----------------------------------------------------------------------------
# Document IDs and metadata
# -----------------------------------------------------------------------------

def get_doc_id(filepath: Path) -> str:
    """Return the document ID that must match the SpiceDB document object."""
    return DOC_ID_OVERRIDES.get(filepath.name, filepath.stem)


def create_metadata(filepath: Path, file_type: str, **extra: Any) -> dict:
    """Create Chroma-compatible scalar metadata for each source document."""
    return {
        "doc_id": get_doc_id(filepath),
        "title": filepath.stem,
        "source": str(filepath.resolve()),
        "filename": filepath.name,
        "file_type": file_type,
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

    loaded_documents = loader.load()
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
    global _vector_store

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

    known = {doc["doc_id"] for doc in json.loads(GROUND_TRUTH_PATH.read_text())["documents"]}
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


# -----------------------------------------------------------------------------
# 7. LLM answer generation
# -----------------------------------------------------------------------------
from google.genai import errors



def generate_answer(context: str, question: str) -> str:

    client = get_llm_client()

    primary_model = os.getenv("GEMINI_MODEL")
    fallback_model = os.getenv("GEMINI_FALLBACK_MODEL")

    models = list(dict.fromkeys(
        model for model in [primary_model, fallback_model]
        if model
    ))

    last_error = None

    for model in models:

        try:
            print(f"\nGenerating response using: {model}")

            response = client.models.generate_content(
                model=model,

                contents=question,

                config=types.GenerateContentConfig(
                    system_instruction=f"""
                    You are a helpful enterprise document assistant.

                    Answer using only the provided context.

                    If the context does not contain relevant
                    information, say that you don't have
                    sufficient information.

                    Context:
                    {context}
                    """,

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
                raise

            last_error = e

            print(f"Model {model} is temporarily unavailable.")

            if model != models[-1]:
                print("Trying fallback model...")

    raise RuntimeError(
        "All configured Gemini models are temporarily unavailable."
    ) from last_error
# -----------------------------------------------------------------------------
# 8. Unsecured RAG (demo baseline only)
# -----------------------------------------------------------------------------

def build_result(answer: str, retrieved_docs: List[Document],
                 context_docs: List[Document], return_details: bool):
    """Return the plain answer, or (for evaluation) a dict that also lists which
    documents were retrieved and which ones were actually given to the LLM."""
    if not return_details:
        return answer
    return {
        "answer": answer,
        "retrieved_doc_ids": sorted({str(d.metadata["doc_id"]) for d in retrieved_docs}),
        "context_doc_ids": sorted({str(d.metadata["doc_id"]) for d in context_docs}),
    }


def query_rag(question: str, user_id: str = "", return_details: bool = False):
    """Retrieve and answer without authorization. Demo baseline ONLY."""
    vector_store = get_vector_store()
    retrieved_docs = vector_store.similarity_search(question, k=TOP_K)

    if not retrieved_docs:
        return build_result("No relevant documents were found.", [], [], return_details)

    logger.info("Unsecured query=%r user=%s chunks=%d", question, user_id, len(retrieved_docs))
    context = "\n\n".join(doc.page_content for doc in retrieved_docs)
    answer = generate_answer(context, question)
    return build_result(answer, retrieved_docs, retrieved_docs, return_details)


# -----------------------------------------------------------------------------
# 9. SpiceDB authorization
# -----------------------------------------------------------------------------

DENIED_MESSAGE = (
    "I don't have access to sufficient information to answer this question. "
    "You may not have permission to view the relevant documents."
)
UNVERIFIED_MESSAGE = (
    "I cannot verify your document permissions right now, so I cannot answer this request."
)


class AuthorizationError(Exception):
    """SpiceDB could not give a trustworthy answer. Callers must deny access."""


def _user_subject(user_id: str):
    from authzed.api.v1 import ObjectReference, SubjectReference

    return SubjectReference(object=ObjectReference(object_type="user", object_id=user_id))


def check_document_access(user_id: str, doc_ids: List[str]) -> Set[str]:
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
            permission="view",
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


def list_accessible_documents(user_id: str) -> List[str]:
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
                permission="view",
                subject=_user_subject(user_id),
            )
        )
        return sorted({response.resource_object_id for response in responses})
    except Exception as exc:
        raise AuthorizationError(f"SpiceDB lookup failed: {exc}") from exc


# -----------------------------------------------------------------------------
# 10. Secured RAG
# -----------------------------------------------------------------------------

def retrieve_post_filtered(
    vector_store: Chroma,
    question: str,
    user_id: str,
    fetch_k: Optional[int] = None,
) -> Tuple[List[Document], List[Document]]:
    """Search first, then drop chunks of documents the user may not view.

    fetch_k > TOP_K fetches extra candidates so that restricted documents
    do not use up the slots meant for allowed ones.
    Returns (everything retrieved, chunks the user may see).
    """
    k = max(fetch_k or TOP_K, TOP_K)
    retrieved_docs = vector_store.similarity_search(question, k=k)

    # Fail early if any retrieved chunk is missing the document ID.
    for doc in retrieved_docs:
        if not doc.metadata.get("doc_id"):
            raise ValueError(f"Retrieved chunk is missing doc_id metadata: {doc.metadata}")

    doc_ids = sorted({str(doc.metadata["doc_id"]) for doc in retrieved_docs})
    authorized_doc_ids = check_document_access(user_id, doc_ids)
    logger.info("Post-filter user=%s: SpiceDB authorized %d of %d candidate documents",
                user_id, len(authorized_doc_ids), len(doc_ids))

    allowed_docs = [
        doc for doc in retrieved_docs
        if str(doc.metadata["doc_id"]) in authorized_doc_ids
    ]
    return retrieved_docs, allowed_docs[:TOP_K]


def retrieve_pre_filtered(
    vector_store: Chroma,
    question: str,
    user_id: str,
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


def query_rag_secured(
    question: str,
    user_id: str,
    filter_stage: str = "post",
    fetch_k: Optional[int] = None,
    return_details: bool = False,
):
    """Retrieve only what the user may see, then call the LLM.

    filter_stage="post": search, then check permissions (optionally fetch_k > TOP_K).
    filter_stage="pre":  list the user's documents, then search only those.

    IMPORTANT: user_id must come from a verified login on the server. Never take
    it from the question text or from anything the client can simply claim.
    """
    if filter_stage not in ("pre", "post"):
        raise ValueError("filter_stage must be 'pre' or 'post'")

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
