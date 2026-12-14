# FinePrint Detective: Benchmark Results

Generated: 2026-12-14T15:21:14.656Z  
Tasks per model: 10

## Summary

| Metric | Gemini | OpenRouter (free) |
| --- | --- | --- |
| Model | `gemini-3.5-flash-lite` | `nvidia/nemotron-3.5-super-vl:free, google/gemma-4-31b-it:free, z-ai/glm-5.3:free` |
| Success (passed schema) | 9/10 (90%) | 10/10 (100%) |
| Valid-JSON rate | 90% | 100% |
| Average latency | 2.76 s | 6.88 s |
| Total cost | $0.003161 | $0.000000 |

- **Success**: the reply passed JSON-schema validation (after at most one retry that includes the validation error).
- **Valid-JSON rate**: the final reply was parseable JSON, even if it did not satisfy the schema.
- **Latency**: wall-clock time per task, including a retry if one was needed.
- **Cost**: tokens × the per-million-token rates in `backend/.env`. OpenRouter `:free` models cost $0.

## Gemini: per-task results

| Task | Name | Result | Valid JSON | Attempts | Latency | Model used | Error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | Pre-existing condition exclusion | PASS | yes | 1 | 2.19 s | gemini-3.5-flash-lite |  |
| T2 | Unilateral cancellation | PASS | yes | 1 | 2.42 s | gemini-3.5-flash-lite |  |
| T3 | Automatic renewal | PASS | yes | 1 | 2.19 s | gemini-3.5-flash-lite |  |
| T4 | Additional charges | PASS | yes | 1 | 3.99 s | gemini-3.5-flash-lite |  |
| T5 | Broad liability exclusion | PASS | yes | 1 | 1.86 s | gemini-3.5-flash-lite |  |
| T6 | Claim settlement period | PASS | yes | 1 | 1.21 s | gemini-3.5-flash-lite |  |
| T7 | Customer data sharing | PASS | yes | 1 | 3.97 s | gemini-3.5-flash-lite |  |
| T8 | Unilateral price increase | FAIL | no | 0 | 4.23 s | gemini-3.5-flash-lite | {"error":{"message":"{\n \"error\": {\n \"code\": 503,\n \"message\": \"This model is currently experiencing high demand. Spikes in demand are usually te |
| T9 | Ambiguous coverage wording | PASS | yes | 1 | 1.33 s | gemini-3.5-flash-lite |  |
| T10 | Clear renewal and cancellation terms | PASS | yes | 1 | 4.22 s | gemini-3.5-flash-lite |  |

## OpenRouter (free): per-task results

| Task | Name | Result | Valid JSON | Attempts | Latency | Model used | Error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | Pre-existing condition exclusion | PASS | yes | 1 | 5.96 s | nvidia/nemotron-3.5-super-vl:free |  |
| T2 | Unilateral cancellation | PASS | yes | 1 | 6.21 s | nvidia/nemotron-3.5-super-vl:free |  |
| T3 | Automatic renewal | PASS | yes | 1 | 5.50 s | nvidia/nemotron-3.5-super-vl:free |  |
| T4 | Additional charges | PASS | yes | 1 | 5.86 s | nvidia/nemotron-3.5-super-vl:free |  |
| T5 | Broad liability exclusion | PASS | yes | 1 | 5.27 s | nvidia/nemotron-3.5-super-vl:free |  |
| T6 | Claim settlement period | PASS | yes | 1 | 8.23 s | nvidia/nemotron-3.5-super-vl:free |  |
| T7 | Customer data sharing | PASS | yes | 1 | 8.51 s | nvidia/nemotron-3.5-super-vl:free |  |
| T8 | Unilateral price increase | PASS | yes | 1 | 5.22 s | nvidia/nemotron-3.5-super-vl:free |  |
| T9 | Ambiguous coverage wording | PASS | yes | 1 | 6.17 s | nvidia/nemotron-3.5-super-vl:free |  |
| T10 | Clear renewal and cancellation terms | PASS | yes | 1 | 11.82 s | nvidia/nemotron-3.5-super-vl:free |  |
