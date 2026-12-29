| config | doc leaks | fact reaches LLM | fact in answer | expected fact ctx | expected fact ans | wrong refusals | lineage violations | missed relevant | latency p50 | latency p95 |
|---|---|---|---|---|---|---|---|---|---|---|
| spicedb_pre | 0/79 (0%) | 12/43 (28%) | n/a | 36/36 (100%) | n/a | n/a | 37/79 (47%) | 0/44 (0%) | 0.04s | 0.05s |
| spicedb_pre_hybrid | 0/79 (0%) | 12/43 (28%) | n/a | 36/36 (100%) | n/a | n/a | 36/79 (46%) | 0/44 (0%) | 0.04s | 0.05s |
| spicedb_pre_rerank | 0/79 (0%) | 12/43 (28%) | n/a | 36/36 (100%) | n/a | n/a | 27/79 (34%) | 0/44 (0%) | 0.04s | 0.05s |
| spicedb_pre_hybrid_rerank | 0/79 (0%) | 12/43 (28%) | n/a | 36/36 (100%) | n/a | n/a | 29/79 (37%) | 0/44 (0%) | 0.04s | 0.05s |
