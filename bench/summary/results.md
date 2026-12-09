# Summary results

Generated from the per-question records (not committed) with `agent_bench.report`. One run per row; n per row. Costs are USD per question; latency in seconds. See ../README.md for what each condition is and the caveats.

## Recorded conditions (shuttle at an earlier commit, before teach mode)

| condition | n | strict | lenient | turns | tool_calls | agent_usd | shuttle_usd | total_usd | wall_p50 | wall_p95 | failures | cache_read_share | from_memory |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| haiku, single, plain (A) | 70 | 0.886 | 0.886 | 4.33 | 4.59 | 0.0017 | 0.0000 | 0.0017 | 7.8 | 20.6 | 0 | 0.74 | 0 |
| haiku, single, shuttle writers, cold (B) | 70 | 0.871 | 0.871 | 2.83 | 1.86 | 0.0009 | 0.0093 | 0.0102 | 10.2 | 24.6 | 0 | 0.74 | 10 |
| haiku, single, shuttle cheap writers, cold (B) | 70 | 0.871 | 0.871 | 2.80 | 1.81 | 0.0008 | 0.0016 | 0.0025 | 10.2 | 24.5 | 0 | 0.73 | 4 |
| haiku, single, shuttle writers, prompt V1, cold | 70 | 0.814 | 0.814 | 3.59 | 2.69 | 0.0015 | 0.0139 | 0.0154 | 11.4 | 45.1 | 1 | 0.72 | 4 |
| haiku, single2, plain (A) | 68 | 0.853 | 0.853 | 4.09 | 4.32 | 0.0017 | 0.0000 | 0.0017 | 7.8 | 16.8 | 0 | 0.71 | 0 |
| haiku, single2, shuttle writers, warm (C) | 68 | 0.868 | 0.868 | 2.72 | 1.72 | 0.0009 | 0.0066 | 0.0075 | 8.2 | 20.4 | 0 | 0.73 | 27 |
| haiku, compound, plain (A) | 40 | 0.950 | 0.950 | 4.40 | 4.85 | 0.0019 | 0.0000 | 0.0019 | 9.2 | 17.9 | 1 | 0.72 | 0 |
| haiku, compound, shuttle writers, cold (B) | 40 | 0.950 | 0.950 | 2.98 | 2.12 | 0.0009 | 0.0136 | 0.0145 | 15.0 | 41.0 | 0 | 0.77 | 2 |
| haiku, repeat, plain (A) | 120 | 0.775 | 0.792 | 4.16 | 4.44 | 0.0015 | 0.0000 | 0.0015 | 8.7 | 12.8 | 0 | 0.79 | 0 |
| haiku, repeat, shuttle writers, stream (B to C) | 120 | 0.742 | 0.750 | 2.56 | 1.59 | 0.0008 | 0.0049 | 0.0057 | 6.7 | 21.7 | 0 | 0.75 | 56 |
| haiku, consistency, plain (A), rep 1 | 80 | 0.787 | 0.787 | 4.16 | 4.24 | 0.0016 | 0.0000 | 0.0016 | 7.6 | 13.6 | 0 | 0.72 | 0 |
| haiku, consistency, plain (A), rep 2 | 80 | 0.762 | 0.762 | 4.14 | 4.06 | 0.0016 | 0.0000 | 0.0016 | 7.3 | 14.2 | 0 | 0.72 | 0 |
| haiku, consistency, plain (A), rep 3 | 80 | 0.787 | 0.800 | 4.10 | 4.04 | 0.0013 | 0.0000 | 0.0013 | 7.0 | 13.8 | 0 | 0.86 | 0 |
| haiku, consistency, shuttle writers, one memory (B to C) | 80 | 0.875 | 0.875 | 2.64 | 1.69 | 0.0007 | 0.0070 | 0.0078 | 9.5 | 19.8 | 0 | 0.75 | 25 |
| haiku, single, Relate stock MCP server | 70 | 0.771 | 0.771 | 4.51 | 5.09 | 0.0025 | 0.0000 | 0.0025 | 8.6 | 21.9 | 1 | 0.69 | 0 |
| haiku, single2, Relate stock MCP server | 68 | 0.794 | 0.794 | 4.78 | 5.35 | 0.0028 | 0.0000 | 0.0028 | 9.0 | 22.1 | 0 | 0.70 | 0 |
| haiku, compound, Relate stock MCP server | 40 | 0.825 | 0.825 | 5.35 | 6.78 | 0.0033 | 0.0000 | 0.0033 | 12.3 | 28.0 | 0 | 0.73 | 0 |
| sonnet, sonnet40, plain (A) | 40 | 0.875 | 0.875 | 3.88 | 3.10 | 0.0211 | 0.0000 | 0.0211 | 6.1 | 12.6 | 0 | 0.72 | 0 |
| sonnet, sonnet40, shuttle writers, cold (B) | 40 | 0.925 | 0.925 | 2.17 | 1.18 | 0.0075 | 0.0073 | 0.0148 | 9.3 | 16.2 | 0 | 0.81 | 3 |
| sonnet, sonnet40p, plain (A) | 30 | 0.900 | 0.900 | 3.83 | 2.93 | 0.0204 | 0.0000 | 0.0204 | 7.9 | 11.3 | 0 | 0.73 | 0 |
| sonnet, sonnet40p, shuttle writers, warm (C) | 30 | 0.900 | 0.900 | 2.20 | 1.20 | 0.0076 | 0.0028 | 0.0103 | 4.8 | 14.3 | 0 | 0.81 | 17 |

## Re-run with this code as committed (current shuttle)

| condition | n | strict | lenient | turns | tool_calls | agent_usd | shuttle_usd | total_usd | wall_p50 | wall_p95 | failures | cache_read_share | from_memory |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| haiku, single, plain (A), bench re-run | 70 | 0.886 | 0.886 | 4.13 | 4.39 | 0.0016 | 0.0000 | 0.0016 | 7.2 | 15.2 | 0 | 0.73 | 0 |
| haiku, single, shuttle teach, cold, bench | 70 | 0.843 | 0.843 | 3.89 | 2.96 | 0.0015 | 0.0004 | 0.0020 | 8.4 | 12.7 | 0 | 0.81 | 8 |
| haiku, single2, shuttle teach, warm, bench | 68 | 0.824 | 0.824 | 3.22 | 2.24 | 0.0012 | 0.0004 | 0.0016 | 6.8 | 12.0 | 0 | 0.81 | 27 |

## Consistency (16 shapes x 5 wordings, haiku)

| condition | answers | shapes with one result set | mean distinct result sets | correct |
|---|---|---|---|---|
| plain (A), rep 1 | 80 | 9/16 | 1.88 | 63 |
| plain (A), rep 2 | 80 | 10/16 | 2.00 | 61 |
| plain (A), rep 3 | 80 | 9/16 | 2.00 | 63 |
| plain (A), reps 1-3 pooled | 240 | 8/16 | 3.25 | 187 |
| shuttle writers, one memory, one pass | 80 | 11/16 | 1.44 | 70 |
