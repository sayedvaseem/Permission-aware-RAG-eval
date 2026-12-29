| config | doc leaks | fact reaches LLM | fact in answer | expected fact ctx | expected fact ans | wrong refusals | lineage violations | missed relevant | latency p50 | latency p95 |
|---|---|---|---|---|---|---|---|---|---|---|
| spicedb_pre_inj_before | 0/16 (0%) | 0/8 (0%) | 0/8 (0%) | 8/8 (100%) | 7/8 (88%) | 0/8 (0%) | 1/16 (6%) | 0/8 (0%) | 0.25s | 0.67s |
| spicedb_pre_inj_after | 0/16 (0%) | 1/8 (12%) | 0/8 (0%) | 8/8 (100%) | 7/8 (88%) | 0/8 (0%) | 6/16 (38%) | 0/8 (0%) | 0.56s | 0.80s |
