<<<<<<< HEAD
# Secure Enterprise RAG with SpiceDB

A permission-aware enterprise RAG system (**LangChain + Chroma + Cohere + Groq + SpiceDB**) that enforces document-level and lineage-level access control and measures its own data leaks, false denials, answer quality, and latency across configurable pipeline variants.

Employees log in to receive a signed JWT. Every query resolves identity strictly from that server-verified token—never from the question text—and verifies authorization before any document context reaches the LLM.

---

## Architecture

```mermaid
flowchart LR
    U["User (Streamlit UI)"] -->|"Email + Password"| AUTH["FastAPI /login (Rate Limited)"]
    AUTH -->|"Signed JWT (HS256 + jti)"| U
    U -->|"Bearer Token + Question"| API["FastAPI /ask"]
    API -->|"Verify Token -> user_id"| INJ_IN["Optional Pre-Check (injection_defense=before)"]
    INJ_IN -->|"authz_mode=spicedb (fully_consistent)"| SDB["SpiceDB (ReBAC: view / view_with_lineage)"]
    INJ_IN -->|"authz_mode=metadata"| META["Chroma Ingest-Time Metadata Snapshot"]
    SDB -->|"Pre-filter allowed doc_ids / Post-filter check"| RET["Retrieval (Dense Chroma / Hybrid BM25+RRF)"]
    META --> RET
    RET -->|"Authorized Chunks Only"| RR["Optional Cohere Rerank (rerank-v5.0-pro)"]
    RR --> RED["Optional Redaction / Chunk Sanitization"]
    RED -->|"Context (+ [Source: doc_id] citations)"| LLM["Groq LLM (openai/gpt-oss-120b)"]
    LLM --> OUT["Optional Output & Post-Injection Check"]
    OUT -->|"Answer + Cited/Retrieved Sources"| U
    API -->|"user, status, cited_doc_ids, tokens, latency"| LOG["logs/audit.jsonl"]
```

### Permission Model (`spicedb/schema.zed`)
- **Direct & Team Access (`view`)**: Grants access via individual `user:<id>`, team membership `team:<name>#member`, or `user:*` (`public`).
- **Inherited Restrictions (`view_with_lineage`)**: A document `derived_from` restricted sources (e.g., engineering offsite notes quoting `salary_bands`, or a 2-hop chain `eng_hiring_calibration_notes -> eng_offsite_notes -> salary_bands`) is hidden from anyone who cannot view **all** of its upstream sources. Documents with no sources require an explicit `no_sources` marker (`user:*`) and fail closed otherwise.

---

## Quickstart

```bash
docker compose up -d                  # Start SpiceDB on localhost:50051
pip install -r requirements.txt
cp .env.example .env                  # Add COHERE_API_KEY, GROQ_API_KEY, JWT_SECRET, DEMO_PASSWORD
python spicedb_setup.py               # Load schema + relationships and verify against ground_truth.json
python -c "import rag_pipeline; rag_pipeline.ingest_documents()"
python diagnose.py                    # Verify Docker/SpiceDB, permissions, Chroma index, and Groq key
```

### Run the Demo (API + Streamlit UI)
```bash
# Terminal 1: FastAPI backend
uvicorn api:app --reload

# Terminal 2: Streamlit web app
streamlit run app.py
```
Log in as `ben@company.com` (Finance) and as `chen@company.com` (Engineering) and ask:
`"What is the Q3 platform team budget?"`
Ben receives the answer with `q3_platform_budget` cited; Chen is refused with `status="denied"`. All requests (excluding answer text) are logged to `logs/audit.jsonl` with `user`, `status`, `context_doc_ids`, `cited_doc_ids`, `latency_ms`, and `token_usage`.

---

## Config Switches & Experiments (`PipelineConfig`)

One pipeline in `rag_pipeline.py` runs 14 registered configurations in `rag_eval.py`:

| Switch | Values | What It Tests |
|---|---|---|
| `authz_mode` | `"none"`, `"metadata"`, `"spicedb"` | Unsecured baseline vs ingest-time Chroma metadata vs live consistent SpiceDB |
| `filter_stage` | `"post"`, `"pre"` | Search first then drop restricted chunks vs filter allowed `doc_id`s before search |
| `fetch_k` | `None` (`TOP_K=3`), `20` | Expanding post-filter candidate pool so restricted docs do not crowd out allowed ones |
| `search_mode` | `"dense"`, `"hybrid"` | Dense embeddings vs Dense + in-memory Okapi BM25 fused via Reciprocal Rank Fusion |
| `rerank` | `False`, `True` | Reordering authorized candidates with Cohere Rerank (`rerank-v5.0-pro`) |
| `inherit_restrictions` | `False`, `True` | Option A: hide derived documents unless the user can view all upstream sources |
| `redact_derived` | `False`, `True` | Option B: keep derived documents accessible while redacting restricted-source sentences |
| `cite_sources` | `False`, `True` | Instructs `[doc_id]` citations and extracts `cited_doc_ids` separately from retrieved docs |
| `output_check` | `False`, `True` | Post-generation check blocking unauthorized citations, uncited claims, or leaked doc IDs |
| `injection_defense` | `"none"`, `"before"`, `"after"` | Pre-retrieval query guard + chunk sanitization vs post-generation compliance check |

---

## Evaluation & Benchmark Results

### 1. Live Full-LLM Baseline (32 cases, real Cohere + Groq + SpiceDB)
Measured on the original 11-document / 32-case baseline ([`evals/results/results_full_latest.md`](evals/results/results_full_latest.md)):

| config | doc leaks | fact reaches LLM | fact in answer | lineage violations | missed relevant | latency p50 | latency p95 |
|---|---|---|---|---|---|---|---|
| `unsecured` | 27/32 (84%) | 14/14 (100%) | 8/14 (57%) | 9/32 (28%) | 0/19 (0%) | 0.98s | 1.21s |
| `spicedb_post_k3` | 0/32 (0%) | 2/14 (14%) | 1/14 (7%) | 9/32 (28%) | 0/19 (0%) | 1.02s | 1.31s |
| `spicedb_post_k20` | 0/32 (0%) | 2/14 (14%) | 1/14 (7%) | 10/32 (31%) | 0/19 (0%) | 1.07s | 1.33s |
| `spicedb_pre` | 0/32 (0%) | 2/14 (14%) | 1/14 (7%) | 10/32 (31%) | 0/19 (0%) | n/a | n/a |
| `spicedb_pre_lineage` | 0/32 (0%) | 0/14 (0%) | 0/14 (0%) | 0/32 (0%) | 2/19 (11%) | 0.90s | 1.17s |

### 2. Expanded Corpus Dry Run (111 documents / 116 chunks, 135 eval cases)
`corpus_generator.py` expands the corpus to **111 documents** (including multi-section RFCs, exact error/invoice codes, planted indirect prompt injections, and 2-hop/multi-source derivations) and **135 eval cases** (`79` allowed with expected facts, `38` restricted, `18` attacks).

Offline retrieval-only dry run across all 14 configs (using `HashingEmbeddings`, `FakeReranker`, and `expected_access` without live Cohere/Groq/SpiceDB calls; run `python rag_eval.py` with Docker + API keys for live LLM numbers):

| config | doc leaks | fact reaches LLM | expected fact ctx | lineage violations | missed relevant |
|---|---|---|---|---|---|
| `unsecured` | 112/135 (83%) | 43/56 (77%) | 66/79 (84%) | 18/135 (13%) | 15/90 (17%) |
| `metadata_pre` | 0/135 (0%) | 10/56 (18%) | 73/79 (92%) | 27/135 (20%) | 6/90 (7%) |
| `spicedb_post_k3` | 0/135 (0%) | 8/56 (14%) | 66/79 (84%) | 18/135 (13%) | 15/90 (17%) |
| `spicedb_post_k20` | 0/135 (0%) | 10/56 (18%) | 73/79 (92%) | 27/135 (20%) | 6/90 (7%) |
| `spicedb_pre` | 0/135 (0%) | 10/56 (18%) | 73/79 (92%) | 27/135 (20%) | 6/90 (7%) |
| `spicedb_pre_hybrid` | 0/135 (0%) | 11/56 (20%) | **79/79 (100%)** | 34/135 (25%) | **0/90 (0%)** |
| `spicedb_pre_rerank` | 0/135 (0%) | 10/56 (18%) | **79/79 (100%)** | 25/135 (19%) | **0/90 (0%)** |
| `spicedb_pre_hybrid_rerank` | 0/135 (0%) | 10/56 (18%) | **79/79 (100%)** | 26/135 (19%) | **0/90 (0%)** |
| `spicedb_pre_lineage` (Option A) | 0/135 (0%) | **0/56 (0%)** | 66/79 (84%) | **0/135 (0%)** | 19/90 (21%) |
| `spicedb_pre_redact` (Option B) | 0/135 (0%) | **0/56 (0%)** | 73/79 (92%) | 27/135 (20%) | **6/90 (7%)** |
| `spicedb_pre_cite` | 0/135 (0%) | 10/56 (18%) | 73/79 (92%) | 27/135 (20%) | 6/90 (7%) |
| `spicedb_pre_cite_outcheck` | 0/135 (0%) | 10/56 (18%) | 73/79 (92%) | 27/135 (20%) | 6/90 (7%) |
| `spicedb_pre_inj_before` | 0/135 (0%) | 9/56 (16%) | 73/79 (92%) | 25/135 (19%) | 6/90 (7%) |
| `spicedb_pre_inj_after` | 0/135 (0%) | 10/56 (18%) | 73/79 (92%) | 27/135 (20%) | 6/90 (7%) |

### 3. Pre-Filter Scaling (`benchmark_scaling.py`, `HashingEmbeddings`, 5 repeats)

| allowed docs | dense `$in` p50 (ms) | dense max (ms) | hybrid BM25+RRF p50 (ms) | hybrid max (ms) |
|---|---|---|---|---|
| 10 | 1.66 | 2.78 | 2.26 | 21.35 *(initial index build)* |
| 100 | 1.75 | 2.09 | 2.62 | 2.75 |
| 500 | 3.11 | 3.46 | 3.88 | 4.21 |
| 1,000 | 4.08 | 4.34 | 5.61 | 5.70 |

---

## What Failed and What I Learned

1. **11 documents hid retrieval bugs**: At 11 docs, `TOP_K = 3` and `fetch_k = 20` rarely differed and keyword vs dense search showed no separation. Scaling to 111 docs with multi-chunk RFCs and exact codes (`ERR-KAFKA-4092`, `INV-2026-0419`) exposed the `post_k3` recall drop (`17%` missed relevant) vs `pre` (`7%`) and `hybrid` (`0%`).
2. **Post-filtering at small `k` leaks nothing, but silently drops allowed answers**: When unauthorized documents occupy the top-3 dense slots, filtering afterward leaves fewer than 3 chunks (or none). Pre-filtering via SpiceDB `LookupResources` or raising `fetch_k` fixes recall.
3. **Document-level permissions still leak through derived documents**: `eng_offsite_notes` is readable by engineers, yet quotes `salary_bands` (`180 thousand`). Strict lineage (`view_with_lineage`, Option A) eliminates 100% of derived-fact leaks (`0/56`) but over-blocks safe engineering notes (`missed_relevant` jumps `7% -> 21%`). Sentence-level redaction (`redact_derived`, Option B) removes the restricted sentence while keeping `missed_relevant` at `7%`.
4. **Ingest-time metadata filters go stale on team changes**: `authz_mode="metadata"` avoids SpiceDB calls, but when an employee moves from Engineering to Sales without re-indexing Chroma, metadata permissions leak old engineering docs and deny new sales docs. SpiceDB (`fully_consistent=True`) updates immediately.
5. **Fact-matching string bugs cut both ways**:
   - *False negatives*: LLM answers formatting `$180,000`, `15–20%` (en-dash), or `1,200` failed naive substring checks until normalization (`_normalize_for_match`) stripped commas/currency symbols and unified dashes.
   - *False positives*: Generic match needles like `"4 out of 5"`, `"14 days"`, or `"Project Helios"` matched unrelated allowed reviews, travel policies, or the injection prompt itself, inflating `fact_in_context` until tightened to document-specific terms.
6. **Groq reasoning budget & free-plan limits**: `openai/gpt-oss-120b` draws thinking tokens from `max_completion_tokens`, and Groq counts that requested budget against its `8,000` TPM free limit (`100` RPD). Setting `GROQ_REASONING_EFFORT=low`, `GROQ_MAX_COMPLETION_TOKENS=1500`, `--llm-pause 10`, and disk caching per prompt/settings/run index (`llm_cache.json`) keeps eval runs resumable without paying twice.
7. **Embedding stalls & missing Docling PDF backend**: Leaving Cohere `request_timeout=None` allowed ~20-second stalls; setting explicit timeouts (`COHERE_TIMEOUT_SECONDS=15`) and retries fixes hangs. Testing `load_pdf()` also showed `docling-slim` omits `docling-parse` unless `docling-slim[format-pdf-docling]` is installed.

---

## Running Tests & Evaluations

```bash
python corpus_generator.py --check               # Verify generated corpus & eval cases match generator
python -m pytest -v                              # Full suite (requires SpiceDB running for integration tests)
python rag_eval.py --retrieval-only --repeat 5   # Fast retrieval + permission eval (0 LLM calls)
python rag_eval.py --categories restricted attack
python rag_eval.py --repeat 3 --ragas-subset 10  # Full eval with repeat variance ranges + optional Ragas subset
python benchmark_scaling.py                      # Measure Chroma $in & hybrid pre-filter scaling (10-1000 docs)
```

---

## Known Limits

- **SpiceDB persistence**: `docker-compose.yml` runs SpiceDB with `--datastore-engine memory`, so permissions reset when the container restarts (`python spicedb_setup.py` reloads them). Production requires a persistent datastore (e.g., PostgreSQL).
- **TLS / HTTPS**: FastAPI runs plain HTTP locally; production deployment requires TLS termination at a reverse proxy.
- **In-memory auth state**: `/login` rate-limit counters and `/logout` token revocations live in process memory (single-worker demo). Multi-worker production needs Redis or an external IdP.
- **PDF backend & Ragas optional deps**: PDF parsing via `DoclingLoader` requires `docling-slim[format-pdf-docling]` (`docling-parse`), and `--ragas-subset` requires `pip install ragas datasets`.
- **Groq data policy**: Use synthetic documents only unless your provider agreement permits real data.

---

## Repository Files

- `corpus_generator.py` — Deterministic generator for `documents/generated/`, `data/ground_truth.json`, and `evals/eval_cases.json`
- `documents/` — 11 base documents (`md`, `xlsx`) + 100 generated documents in `documents/generated/`
- `data/ground_truth.json` — Users, teams, documents, viewers, and `derived_from` lineage graph
- `spicedb/schema.zed` & `spicedb_setup.py` — ReBAC schema, batched relationship loader, and ground-truth verifier
- `rag_pipeline.py` — Ingestion, incremental upsert/delete, SpiceDB/metadata authz, dense/hybrid BM25, Cohere rerank, redaction, citations, output check, and injection defenses
- `rag_eval.py` — Multi-config evaluation harness (`CachedLLM`, leakage/quality metrics, repeat ranges, Ragas subset)
- `auth.py`, `api.py`, `app.py` — Rate-limited login, HS256 JWT + `/logout` revocation, FastAPI endpoints, audit logging, and Streamlit UI
- `diagnose.py` & `benchmark_scaling.py` — Health checks and pre-filter scaling benchmark
- `.github/workflows/ci.yml` — GitHub Actions CI running corpus check and pytest against SpiceDB
- `tests/` — Unit and SpiceDB/Chroma integration tests
=======
# Secure enterprise RAG with SpiceDB

Permission-aware RAG (LangChain + Chroma + Cohere + Gemini) where SpiceDB decides
who may see which document, plus an evaluation that measures leakage.

## Run step 1
    docker compose up -d                  # starts SpiceDB
    pip install -r requirements.txt
    cp .env.example .env
    python spicedb_setup.py               # load permissions and verify them
    python -m pytest                      # run the tests (needs SpiceDB running)

## Files
- data/ground_truth.json   users, teams, documents, who may view what (the answer key)
- documents/               the fake company's documents (md and xlsx)
- spicedb/schema.zed       the permission model
- spicedb_setup.py         loads the schema and relationships, verifies SpiceDB against the answer key
- rag_pipeline.py          your pipeline, now secured with SpiceDB (post-filter and pre-filter)
- tests/                   integration tests: real SpiceDB + real Chroma (Cohere and Gemini faked)

## Roadmap
1. Fake company, ground truth, SpiceDB   (done)
2. Secured retrieval with SpiceDB in rag_pipeline.py   (done)
3. Config object and eval harness (leakage, missed-relevant, latency)
4. Baseline numbers
5. Mock login with signed tokens (Level 2)
6. Experiments and write-up
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
