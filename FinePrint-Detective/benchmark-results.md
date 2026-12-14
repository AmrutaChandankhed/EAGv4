# FinePrint Detective: Benchmark Results

Generated: 2026-12-14T17:08:58.776Z  
Tasks per model: 10

## Summary

| Metric | Gemini | OpenRouter (free) |
| --- | --- | --- |
| Model | `gemini-3.5-flash-lite` | `nvidia/nemotron-3.5-super-vl:free, google/gemma-4-31b-it:free, z-ai/glm-5.3:free` |
| Success (passed schema) | 10/10 (100%) | 9/10 (90%) |
| Valid-JSON rate | 100% | 90% |
| Average latency | 3.78 s | 5.85 s |
| Total cost | $0.003732 | $0.000000 |

- **Success**: the reply passed JSON-schema validation (after at most one retry that includes the validation error).
- **Valid-JSON rate**: the final reply was parseable JSON, even if it did not satisfy the schema.
- **Latency**: wall-clock time per task, including a retry if one was needed.
- **Cost**: tokens × the per-million-token rates in `backend/.env`. OpenRouter `:free` models cost $0.

## Gemini: per-task results

| Task | Name | Result | Valid JSON | Attempts | Latency | Model used | Error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | Pre-existing condition exclusion | PASS | yes | 1 | 6.32 s | gemini-3.5-flash-lite |  |
| T2 | Unilateral cancellation | PASS | yes | 1 | 4.62 s | gemini-3.5-flash-lite |  |
| T3 | Automatic renewal | PASS | yes | 1 | 2.88 s | gemini-3.5-flash-lite |  |
| T4 | Additional charges | PASS | yes | 1 | 8.38 s | gemini-3.5-flash-lite |  |
| T5 | Broad liability exclusion | PASS | yes | 1 | 3.08 s | gemini-3.5-flash-lite |  |
| T6 | Claim settlement period | PASS | yes | 1 | 1.27 s | gemini-3.5-flash-lite |  |
| T7 | Customer data sharing | PASS | yes | 1 | 2.76 s | gemini-3.5-flash-lite |  |
| T8 | Unilateral price increase | PASS | yes | 1 | 2.00 s | gemini-3.5-flash-lite |  |
| T9 | Ambiguous coverage wording | PASS | yes | 1 | 1.13 s | gemini-3.5-flash-lite |  |
| T10 | Clear renewal and cancellation terms | PASS | yes | 1 | 5.34 s | gemini-3.5-flash-lite |  |

## OpenRouter (free): per-task results

| Task | Name | Result | Valid JSON | Attempts | Latency | Model used | Error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | Pre-existing condition exclusion | PASS | yes | 1 | 7.46 s | nvidia/nemotron-3.5-super-vl:free |  |
| T2 | Unilateral cancellation | PASS | yes | 1 | 6.02 s | nvidia/nemotron-3.5-super-vl:free |  |
| T3 | Automatic renewal | PASS | yes | 1 | 6.92 s | nvidia/nemotron-3.5-super-vl:free |  |
| T4 | Additional charges | PASS | yes | 1 | 6.70 s | nvidia/nemotron-3.5-super-vl:free |  |
| T5 | Broad liability exclusion | PASS | yes | 1 | 4.67 s | nvidia/nemotron-3.5-super-vl:free |  |
| T6 | Claim settlement period | PASS | yes | 1 | 7.13 s | nvidia/nemotron-3.5-super-vl:free |  |
| T7 | Customer data sharing | PASS | yes | 1 | 5.19 s | nvidia/nemotron-3.5-super-vl:free |  |
| T8 | Unilateral price increase | PASS | yes | 1 | 6.11 s | nvidia/nemotron-3.5-super-vl:free |  |
| T9 | Ambiguous coverage wording | PASS | yes | 1 | 4.67 s | nvidia/nemotron-3.5-super-vl:free |  |
| T10 | Clear renewal and cancellation terms | FAIL | no | 0 | 3.63 s | nvidia/nemotron-3.5-super-vl:free, google/gemma-4-31b-it:free, z-ai/glm-5.3:free | All OpenRouter models are busy or unavailable. Try again in a minute. OpenRouter API error 429 (nvidia/nemotron-3.5-super-vl:free): {"error":{"message":"Rate li |
