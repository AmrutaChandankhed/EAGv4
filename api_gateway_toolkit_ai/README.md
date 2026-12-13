# API Gateway Developer Toolkit (AI Edition)

Extends the Session 1 Chrome Extension (`api_gateway_toolkit`) with an **AI Assistant** tab powered by a Node.js backend (`localhost:3001`) supporting streaming responses, strict JSON schema validation with a single retry on failure, and a 10-task baseline benchmark.

## Features
- **All Session 1 local-first tools preserved:** Cert decoder & chain checker, JWT inspector, Base64/URL, JSON workbench, Timestamp converter, API header builder, OpenSSL/Keytool generator.
- **Streaming AI Gateway Diagnostics:** Connects to Gemini Flash (`gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`) or Claude Haiku (`claude-haiku-4-5`) and streams tokens live via Server-Sent Events (`POST /analyze`).
- **JSON Schema Validation + 1 Retry:** Validates every reply with Ajv against the response schema. If validation fails, retries once and includes the validation error message in the retry prompt.
- **UI Retry Test Toggle:** Includes a *"Test mode: corrupt 1st reply to verify schema validation & single retry in UI"* checkbox so you can observe validation failure + retry live in the extension.
- **10-Task Baseline Benchmark:** Runs 10 API gateway diagnostics tasks (`T1`–`T10`) via `POST /benchmark` and renders success rate, valid-JSON rate, average latency, and API cost.

## Setup
1. Start the backend:
   ```powershell
   cd api_gateway_toolkit_ai\backend
   npm install
   npm start
   ```
   (Add `CLAUDE_API_KEY` to `backend\.env` if you also want to run/benchmark `claude-haiku-4-5`.)
2. Load the extension in Chrome:
   - Open `chrome://extensions`
   - Enable **Developer mode**
   - Click **Load unpacked** and select `api_gateway_toolkit_ai\extension`
   - Click the extension icon to open the dashboard and switch to the **AI Assistant** tab.

## Recorded 10-Task Baseline Benchmark

| Model | Success | Valid-JSON rate | Avg latency | Total cost (USD) |
| :--- | :--- | :--- | :--- | :--- |
| `gemini-3.5-flash-lite` | 10/10 (100%) | 100% | 990 ms (0.99 s) | \$0.004477 |
| `gemini-3.1-flash-lite` | 10/10 (100%) | 100% | 1231 ms (1.23 s) | \$0.002844 |
