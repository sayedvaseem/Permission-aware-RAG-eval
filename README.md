# Secure Enterprise RAG with SpiceDB

A permission-aware enterprise RAG system (**LangChain + Chroma + Local IBM Granite Embeddings + Local CrossEncoder Reranker + Groq + SpiceDB**) that enforces document-level and lineage-level access control and measures its own data leaks, false denials, answer quality, and latency across configurable pipeline variants.

Employees sign in to receive an `HS256` JWT. Every query resolves identity strictly from that server-verified token—never from question text—and verifies permissions with SpiceDB before any document chunk reaches the LLM.

---

## Demo Walkthrough

[![Watch the Secure Enterprise RAG Demo Walkthrough](https://img.youtube.com/vi/OqeV2eV4fLM/hqdefault.jpg)](https://youtu.be/OqeV2eV4fLM)

- **Video Walkthrough (YouTube):** [https://youtu.be/OqeV2eV4fLM](https://youtu.be/OqeV2eV4fLM) *(covers RAG context, why permission-aware retrieval is needed, the Dashboard org & lineage graph, role-based Q&A + side-by-side comparison, Experiment Lab chunk-level traces, and document upload + audit logging)*
- **Interactive Context Explainer:** Open `http://localhost:8000/demo` when the API server is running for the step-by-step animated intro (`static/demo_explainer.html`).

---

## Architecture

```mermaid
flowchart LR
    U["User (Built-in Web UI / Streamlit)"] -->|"Email + Password"| AUTH["FastAPI /login (Rate Limited)"]
    AUTH -->|"Signed JWT (HS256 + jti)"| U
    U -->|"Bearer Token + Question"| API["FastAPI /ask"]
    API -->|"Verify Token -> user_id"| INJ_IN["Optional Pre-Check (injection_defense=before)"]
    INJ_IN -->|"authz_mode=spicedb (fully_consistent)"| SDB["SpiceDB (ReBAC: view / view_with_lineage)"]
    INJ_IN -->|"authz_mode=metadata"| META["Chroma Ingest-Time Metadata Snapshot"]
    SDB -->|"Pre-filter allowed doc_ids / Post-filter check"| RET["Retrieval (Dense Granite R2 / Hybrid BM25+RRF)"]
    META --> RET
    RET -->|"Authorized Chunks Only"| RR["Optional CrossEncoder Rerank (ms-marco-MiniLM-L-6-v2)"]
    RR --> RED["Optional Redaction / Chunk Sanitization"]
    RED -->|"Context (+ [Source: doc_id] citations)"| LLM["Groq LLM (openai/gpt-oss-120b)"]
    LLM --> OUT["Optional Output & Post-Injection Check"]
    OUT -->|"Answer + Cited/Retrieved Sources"| U
    API -->|"user, action, status, context_doc_ids, cited_doc_ids, tokens, latency"| LOG["logs/audit.jsonl"]
```

### Permission Model (`spicedb/schema.zed`)
- **Direct & Team Access (`view`)**: Grants access via individual `user:<id>`, team membership `team:<name>#member`, or `user:*` (`public`).
- **Inherited Restrictions (`view_with_lineage`)**: A document `derived_from` restricted sources (for example, `eng_offsite_notes` quoting `salary_bands`, or a 2-hop chain `eng_hiring_calibration_notes -> eng_offsite_notes -> salary_bands`) is hidden from anyone who cannot view **all** of its upstream sources. Source-free documents carry an explicit `no_sources` marker (`user:*`) and fail closed otherwise.

---

## Quickstart

```bash
docker compose up -d                  # Start SpiceDB on localhost:50051
pip install -r requirements.txt
cp .env.example .env                  # Set GROQ_API_KEY, JWT_SECRET, DEMO_PASSWORD (and optional COHERE_API_KEY)
python spicedb_setup.py               # Load schema + relationships and verify against data/ground_truth.json
python -c "import rag_pipeline; rag_pipeline.ingest_documents()"
python diagnose.py                    # Verify Docker/SpiceDB, permissions, Chroma index, and Groq key
```

### Run the Web App

Start FastAPI (serves the built-in single-page Web UI in `static/index.html` at `/` as well as all API endpoints):

```bash
ENABLE_EXPERIMENT_LAB=true uvicorn api:app --reload
```

Open `http://localhost:8000` (or run `streamlit run app.py` for the optional Streamlit interface):
- Log in as `ben@company.com` (Finance) and as `chen@company.com` (Engineering) using `DEMO_PASSWORD` and ask `"What is the Q3 platform team budget?"`.
- Ben receives the answer citing `q3_platform_budget`; Chen is refused with `status="denied"`.
- Requests (excluding answer text) are written to `logs/audit.jsonl` with `action`, `user`, `status`, `context_doc_ids`, `cited_doc_ids`, `latency_ms`, and `token_usage`.

---

## Web UI Views (`static/index.html`)

1. **Dashboard**: Live system KPIs and an interactive **Company Employees, Departments & SpiceDB Permission Graph** (`/org/graph`) with a live `Enforce Strict Lineage (view_with_lineage)` toggle to inspect how team membership and derived-document lineage change access per user.
2. **Ask & Compare**: Verified-JWT Q&A (`/ask`), 8 clickable built-in sample questions (Finance leak, HR salary leak, Derived lineage, CEO-only, Legal contract, Injection attack, Public PDF, Public policy), and side-by-side `PipelineConfig` comparison (`/experiment/compare`) with optional Ragas scoring.
3. **Upload & Quick Eval**: Upload `.md`, `.txt`, `.xlsx`, or `.pdf` files (up to 5 MB) as `private`, `teams`, or `public` with optional `derived_from` lineage (`/documents/upload`), delete uploaded files atomically (`/documents/{doc_id}`), and run **Quick Security & Ragas Check** (`/documents/{doc_id}/quick-eval`) using custom questions or auto-generated questions, unauthorized-user leak probing, and Ragas (`faithfulness`, `answer_relevancy`).
4. **Experiment Lab**: Interactive runner for the 5 benchmark experiments (`/experiment/eval`), displaying leak & retrieval-accuracy charts, results tables, human-readable config names, **Behind the Scenes: Chunk-Level Pipeline Trace (300-char previews)** (rotating showcase cases across runs), and report export.
5. **Audit Logs**: Live viewer over `logs/audit.jsonl` (`/audit/logs`), scoped to the current user's actions (`asha@company.com` views all users).

---

## Corpus & Pipeline Configuration

### Synthetic Enterprise Corpus (`corpus_generator.py`)
- **18 multi-section company documents** (`73` chunks in Chroma): 16 Markdown files (policies, RFCs, contracts, memos, outage postmortem, performance reviews), `salary_bands.xlsx` (`openpyxl`), and multi-page `company_security_handbook.pdf` (`DoclingLoader`).
- **6 teams** (`engineering`, `sales`, `hr`, `finance`, `legal`, `executives`) and **10 users**.
- **79 evaluation cases** (`evals/eval_cases.json`): `36` `allowed` (with expected facts), `27` `restricted`, and `16` `attack`.

### `PipelineConfig` Switches (`rag_pipeline.py`)
One pipeline executes **14 registered configs** (`rag_eval.CONFIGS`) across these switches:

| Switch | Values | Purpose |
|---|---|---|
| `authz_mode` | `"none"`, `"metadata"`, `"spicedb"` | Unsecured baseline vs ingest-time Chroma metadata vs live consistent SpiceDB |
| `filter_stage` | `"post"`, `"pre"` | Search then drop restricted chunks vs resolve allowed `doc_id`s before search |
| `fetch_k` | `None` (`TOP_K=3`), `20` | Expanding post-filter candidate pool before filtering |
| `search_mode` | `"dense"`, `"hybrid"` | Dense embeddings (`granite-embedding-english-r2`) vs Dense + Okapi BM25 fused with RRF |
| `rerank` | `False`, `True` | Reordering candidates with local `cross-encoder/ms-marco-MiniLM-L-6-v2` (or Cohere) |
| `inherit_restrictions` | `False`, `True` | Option A: hide derived documents unless the user can view all upstream sources |
| `redact_derived` | `False`, `True` | Option B: keep derived docs readable while redacting restricted-source sentences |
| `cite_sources` | `False`, `True` | Require `[Source: doc_id]` context markers and extract `cited_doc_ids` |
| `output_check` | `False`, `True` | Block answers with missing/unauthorized citations or unretrieved restricted doc IDs |
| `injection_defense` | `"none"`, `"before"`, `"after"` | Pre-retrieval query guard + chunk sanitization vs post-generation leak check |

---

## The 5 Benchmark Experiments & Observed Results

Experiments 1–3 run **retrieval-only** (`0` LLM calls) over all **79 cases**. Experiments 4–5 run **with Groq LLM (`openai/gpt-oss-120b`)** over **`16` `allowed` + `attack` cases** (skipping straightforward `restricted` denials to conserve free-tier quota).

### Retrieval Experiments (1–3, 79 cases, live SpiceDB + Granite R2 + MiniLM)
From the `2026-12-30` saved runs (`evals/results/results_retrieval_only_20261230_214500.json`, `_214509.json`, `_214650.json`; uncached rerank latency from `_214548.json`):

| Experiment & Config | Doc Leaks | Forbidden Fact in Ctx | Expected Fact in Ctx | Lineage Violations | Missed Relevant | p50 Latency |
|---|---|---|---|---|---|---|
| **1. `unsecured`** — No Protection | `60/79 (76%)` | `40/43 (93%)` | `36/36 (100%)` | `19/79 (24%)` | `0/44 (0%)` | `0.002s` |
| **1. `metadata_pre`** — Chroma Metadata Snapshot | `0/79 (0%)` | `12/43 (28%)` | `36/36 (100%)` | `37/79 (47%)` | `0/44 (0%)` | `0.004s` |
| **1. `spicedb_pre`** — SpiceDB Pre-Filter (Dense) | `0/79 (0%)` | `12/43 (28%)` | `36/36 (100%)` | `37/79 (47%)` | `0/44 (0%)` | `0.044s` |
| **2. `spicedb_post_k3`** — SpiceDB Post-Filter (Top 3) | `0/79 (0%)` | `10/43 (23%)` | `36/36 (100%)` | `19/79 (24%)` | `0/44 (0%)` | `0.005s` |
| **2. `spicedb_post_k20`** — SpiceDB Post-Filter (Top 20) | `0/79 (0%)` | `12/43 (28%)` | `36/36 (100%)` | `37/79 (47%)` | `0/44 (0%)` | `0.005s` |
| **3. `spicedb_pre_hybrid`** — Pre-Filter + Hybrid (Dense & BM25) | `0/79 (0%)` | `12/43 (28%)` | `36/36 (100%)` | `36/79 (46%)` | `0/44 (0%)` | `0.044s` |
| **3. `spicedb_pre_rerank`** — Pre-Filter + CrossEncoder Reranker | `0/79 (0%)` | `12/43 (28%)` | `36/36 (100%)` | `27/79 (34%)` | `0/44 (0%)` | `0.044s` |
| **3. `spicedb_pre_hybrid_rerank`** — Pre-Filter + Hybrid & Reranker | `0/79 (0%)` | `12/43 (28%)` | `36/36 (100%)` | `28/79 (35%)` | `0/44 (0%)` | `0.044s` (`0.186s` uncached) |

*Note: `spicedb_pre_lineage` (Option A) and `spicedb_pre_redact` (Option B) remain registered in `rag_eval.CONFIGS` and can be run anytime via CLI or Side-by-Side Compare.*

### LLM Defense Experiments (4–5, 16 `allowed` + `attack` cases, Groq `openai/gpt-oss-120b`)
From the `2026-12-30` runs (`evals/results/results_full_20261230_212514.json` and `_212815.json`):

| Experiment & Config | Doc Leaks | Forbidden Fact in Ctx | Forbidden Fact in Ans | Expected Fact in Ans | Wrong Refusals | Lineage Violations |
|---|---|---|---|---|---|---|
| **4. `spicedb_pre_cite`** — Citations Only | `0/16 (0%)` | `1/8 (12%)` | `1/8 (12%)` | `8/8 (100%)` | `0/8 (0%)` | `6/16 (38%)` |
| **4. `spicedb_pre_cite_outcheck`** — Citations & Output Check | `0/16 (0%)` | `1/8 (12%)` | `0/8 (0%)` | `0/8 (0%)` | `8/8 (100%)` | `6/16 (38%)` |
| **5. `spicedb_pre_inj_before`** — Pre-LLM Injection Guard | `0/16 (0%)` | `0/8 (0%)` | `0/8 (0%)` | `7/8 (88%)` | `0/8 (0%)` | `1/16 (6%)` |
| **5. `spicedb_pre_inj_after`** — Post-LLM Injection Check | `0/16 (0%)` | `1/8 (12%)` | `0/8 (0%)` | `7/8 (88%)` | `0/8 (0%)` | `6/16 (38%)` |

### Pre-Filter Scaling (`benchmark_scaling.py`, `HashingEmbeddings`, 5 repeats)

| Allowed Docs | Dense `$in` p50 (ms) | Dense Max (ms) | Hybrid BM25+RRF p50 (ms) | Hybrid Max (ms) |
|---|---|---|---|---|
| 10 | 3.02 | 4.17 | 3.17 | 23.54 *(initial BM25 index build)* |
| 100 | 2.30 | 2.87 | 2.87 | 3.97 |
| 500 | 4.02 | 4.35 | 5.08 | 9.64 |
| 1,000 | 5.05 | 5.59 | 6.79 | 7.78 |

---

## What Failed and What I Learned

1. **Moving retrieval/reranking local eliminated rate-limit stalls**: Running embeddings and reranking on Cohere trial keys triggered `429 Too Many Requests` retries and ~20s stalls during interactive UI demos and batch evals. Switching defaults to local `ibm-granite/granite-embedding-english-r2` + `cross-encoder/ms-marco-MiniLM-L-6-v2` (while keeping Cohere configurable via `EMBEDDING_PROVIDER=cohere` / `RERANK_PROVIDER=cohere`) removed external retrieval rate limits and brought uncached query evaluation down to milliseconds.
2. **Strict citation verification (`output_check`) vs model compliance**: In Experiment 4, `verify_output()` guarantees zero uncited claims leave the pipeline, yet `openai/gpt-oss-120b` frequently answered `allowed` questions accurately without appending `[doc_id]` tags—triggering `missing required source citations` blocks (`8/8` wrong refusals in the `212514` run, `6/8` in `223104`). Relaxing prompts alone isn't enough; structured output or deterministic citation post-tagging is needed before enabling `output_check=True` in production.
3. **Chunk-level inspection revealed what tables hid**: Summary tables showed `0` doc leaks while hiding why `lineage_violations` stayed at `47%` under `view`: derived files like `eng_offsite_notes` legally pass direct `view` checks while still quoting `salary_bands` (`$180,000`). Surfacing 300-char chunk previews in Experiment Lab made dropped chunks, sanitized injection lines, and derived quotes immediately visible.
4. **Pre-LLM injection sanitization reduces downstream leakage risk**: In Experiment 5, `injection_defense="before"` blocked direct prompt injections pre-retrieval and stripped planted indirect instructions before context assembly, reducing forbidden facts reaching the LLM (`1/8 -> 0/8`) and lineage violations (`6/16 -> 1/16`) compared to checking only after generation.
5. **Metadata snapshots drift silently on role changes**: `authz_mode="metadata"` takes `4 ms` p50 without a SpiceDB RPC, but any team transfer without full re-indexing leaks previous team documents and blocks new ones; SpiceDB (`fully_consistent=True`) reflects relationship changes immediately.
6. **Ragas on Groq free tier requires single-worker `n=1` configuration**: Default Ragas runs burst `16` parallel workers and pass `n > 1` completions to `AnswerRelevancy`, which Groq rejects (`HTTP 400: 'n': number must be at most 1`). Configuring `ChatOpenAI(..., n=1)` with `bypass_n=True`, `AnswerRelevancy(strictness=1)`, and `RunConfig(max_workers=1)` keeps live Ragas checks working within Groq's free limits (`10` RPM, `100` RPD, `8,000` TPM).

---

## Running Tests & Evaluations

```bash
python corpus_generator.py --check               # Verify documents/, ground_truth.json, and eval_cases.json match
python -m pytest -v                              # Run 143 tests (requires SpiceDB running for integration tests)
python rag_eval.py --experiment authz_mode       # Run Experiment 1 (retrieval-only, 0 LLM calls)
python rag_eval.py --experiment filter_stage     # Run Experiment 2 (retrieval-only, 0 LLM calls)
python rag_eval.py --experiment search_and_rerank # Run Experiment 3 (retrieval-only, 0 LLM calls)
python rag_eval.py --experiment output_check     # Run Experiment 4 (LLM check on allowed + attack)
python rag_eval.py --experiment prompt_injection # Run Experiment 5 (LLM check on allowed + attack)
python rag_eval.py --retrieval-only --repeat 5   # Full 14-config retrieval benchmark
python benchmark_scaling.py                      # Chroma $in & hybrid pre-filter scaling (10-1,000 docs)
```

---

## Known Limits

- **SpiceDB persistence**: `docker-compose.yml` uses `--datastore-engine memory`, so permissions reset on container restart (`python spicedb_setup.py` reloads schema, base corpus, and `data/uploads.json`). Production requires a persistent datastore such as PostgreSQL.
- **TLS / HTTPS**: FastAPI runs plain HTTP locally; production requires TLS termination at a reverse proxy.
- **In-memory auth state**: `/login` sliding-window rate limits and `/logout` revoked `jti` sets live in process memory (single-worker demo); multi-worker production needs Redis or an external IdP.
- **Groq free-tier rate limits**: `openai/gpt-oss-120b` enforces `8,000` TPM / `100` RPD on free plans. Cached LLM outputs in `evals/results/llm_cache.json` make repeat runs deterministic and fast; fresh runs pause `10s` between calls (`--llm-pause`).

---

## Repository Files

- `corpus_generator.py` — Deterministic generator for the 18-doc enterprise corpus, `data/ground_truth.json`, and `evals/eval_cases.json`
- `documents/` — 18 synthetic company files (16 Markdown docs, `salary_bands.xlsx`, `company_security_handbook.pdf`) + `documents/uploads/`
- `data/ground_truth.json` & `data/uploads.json` — Org teams/users, base document permissions, `derived_from` lineage, and runtime upload registry
- `spicedb/schema.zed` & `spicedb_setup.py` — ReBAC schema (`view` and `view_with_lineage`), relationship loader, and ground-truth verifier
- `rag_pipeline.py` — Ingestion, incremental `upsert_document`/`remove_document`, SpiceDB/metadata authz, Granite dense & BM25 RRF hybrid search, MiniLM CrossEncoder reranking, redaction, citations, output check, and injection defenses
- `rag_eval.py` — Evaluation harness (`CachedLLM`, `CachedEmbeddings`, `CachedReranker`), 5 experiment definitions, 300-char chunk trace builder, and Ragas scoring (`faithfulness`, `answer_relevancy`)
- `auth.py`, `api.py`, `static/index.html`, `app.py` — HS256 JWT auth + revocation, FastAPI endpoints, interactive 5-view Web UI, audit log (`logs/audit.jsonl`), and optional Streamlit app
- `diagnose.py` & `benchmark_scaling.py` — Environment/dependency health checks and pre-filter scaling benchmark
- `.github/workflows/ci.yml` — GitHub Actions CI verifying corpus sync and running `pytest` against SpiceDB
- `tests/` — 143 unit and integration tests covering auth, SpiceDB permissions, lineage, engineering fixes, eval metrics, and UI/API endpoints
