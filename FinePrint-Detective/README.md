# FinePrint Detective

A Chrome Extension + Node.js backend for understanding agreement and policy text.

## Requirements
- Node.js LTS
- Google AI Studio API key for Gemini
- Optional OpenRouter API key (free, no credit card) for a second model

## Setup

1. Copy `backend/.env.example` to `backend/.env`.
2. Add your Gemini API key to `GEMINI_API_KEY`.
3. Open a terminal in the `backend` folder and run:

   ```bash
   npm install
   npm start
   ```

4. Open Chrome and visit `chrome://extensions`.
5. Enable Developer mode.
6. Select **Load unpacked** and choose the `extension` folder.
7. Open the extension and paste fictional or non-sensitive agreement text.

## OpenRouter (free models)
1. Create a free account at https://openrouter.ai and create a key at https://openrouter.ai/keys.
2. Add it to `backend/.env` as `OPENROUTER_API_KEY`.
3. Set `OPENROUTER_MODEL` to one or more free models, comma-separated (up to 3, tried in order). IDs end in `:free`; browse https://openrouter.ai/models and filter by price: free.
4. Restart the backend and select **OpenRouter (free)** in the extension.

Free models are rate limited (about 20 requests/minute and 50 requests/day). A full benchmark run uses 10–20 requests.

## Benchmark results
The latest 10-task benchmark (success, valid-JSON rate, latency and cost for Gemini and OpenRouter) is in [benchmark-results.md](benchmark-results.md). The file is regenerated each time **Run 10-task benchmark** is clicked in the extension.

## Security
- Never commit `.env`.
- Do not put provider API keys in extension files.
- Use synthetic/non-sensitive text for testing.
- This tool is informational, not legal advice.

## Current implementation status
This starter version includes a popup UI, backend model calls, JSON schema validation and one retry,streaming and benchmark automation
