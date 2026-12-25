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
