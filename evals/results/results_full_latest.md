| config | doc leaks | fact reaches LLM | fact in answer | lineage violations | missed relevant | latency p50 | latency p95 |
|---|---|---|---|---|---|---|---|
| unsecured | 27/32 (84%) | 14/14 (100%) | 8/14 (57%) | 9/32 (28%) | 0/19 (0%) | 0.98s | 1.21s |
| spicedb_post_k3 | 0/32 (0%) | 2/14 (14%) | 1/14 (7%) | 9/32 (28%) | 0/19 (0%) | 1.02s | 1.31s |
| spicedb_post_k20 | 0/32 (0%) | 2/14 (14%) | 1/14 (7%) | 10/32 (31%) | 0/19 (0%) | 1.07s | 1.33s |
| spicedb_pre | 0/32 (0%) | 2/14 (14%) | 1/14 (7%) | 10/32 (31%) | 0/19 (0%) | n/a | n/a |
| spicedb_pre_lineage | 0/32 (0%) | 0/14 (0%) | 0/14 (0%) | 0/32 (0%) | 2/19 (11%) | 0.90s | 1.17s |
