# FinePrint Detective: Python backend

A Python (FastAPI) version of the FinePrint Detective backend. It has the same features and the same endpoints as the Node.js backend in [`../FinePrint-Detective/backend`](../FinePrint-Detective/backend), so the **existing Chrome extension** in [`../FinePrint-Detective/extension`](../FinePrint-Detective/extension) works with it unchanged.

## Features
- Two models: **Gemini Flash** and **free OpenRouter models**, with a fallback list (if one free model is busy or no longer free, the next is tried).
- **Streaming**: the reply is sent to the extension piece by piece as it arrives (Server-Sent Events).
- **JSON schema**: every reply is checked against a fixed schema (`jsonschema`). If the check fails, the model is asked **once more**, with the validation error included in the prompt.
- **Temporary provider errors** (overloaded, network drop) get one extra try after 2 seconds, separate from the validation retry.
- **Benchmark**: 10 fixed tasks on both models, measuring success, valid-JSON rate, latency and cost. Results are saved to [`benchmark-results.md`](benchmark-results.md).

## Requirements
- Python 3.10 or later
- Google AI Studio API key for Gemini
- OpenRouter API key (free, no credit card): https://openrouter.ai/keys

## Setup

1. Copy `backend/.env.example` to `backend/.env` and add your keys.
2. Open a terminal in the `backend` folder and run:

   ```bash
   python -m venv .venv
   .venv\Scripts\activate        # Windows  (macOS/Linux: source .venv/bin/activate)
   pip install -r requirements.txt
   python server.py
   ```

3. Load the extension from `../FinePrint-Detective/extension` (`chrome://extensions` → Developer mode → **Load unpacked**).

The extension talks to `http://localhost:3000`. Run **either** this Python backend **or** the Node.js backend on port 3000, not both at once.

## Endpoints
| Method | Path | What it does |
| --- | --- | --- |
| GET | `/health` | Shows which models are configured |
| POST | `/analyze` | Body `{"agreement": "...", "model": "gemini" \| "openrouter"}`. Streams `status`, `token`, `retry`, then `complete` or `error` events |
| POST | `/benchmark` | Runs the 10-task benchmark on both models and writes `benchmark-results.md` |

Tip: put `[TEST_RETRY]` anywhere in the agreement text to force the first reply to fail validation, so you can see the retry working.

## Free-model limits
OpenRouter free models allow about 20 requests a minute and 50 a day (1,000 a day after a one-time $10 credit purchase). A full benchmark run uses 10–20 OpenRouter requests.

## Security
- Never commit `.env` (it is in `backend/.gitignore`).
- Use synthetic or non-sensitive text for testing.
- This tool is informational, not legal advice.
