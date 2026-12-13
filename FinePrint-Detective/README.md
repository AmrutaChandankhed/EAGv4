# FinePrint Detective

A Chrome Extension + Node.js backend for understanding agreement and policy text.

## Requirements
- Node.js LTS
- Google AI Studio API key for Gemini
- Optional Anthropic Console API key for Claude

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

## Claude
Add your Anthropic API key to `backend/.env` as `CLAUDE_API_KEY`, restart the backend, and select Claude Haiku in the extension. API access and billing are separate from a Claude chat subscription.

## Security
- Never commit `.env`.
- Do not put provider API keys in extension files.
- Use synthetic/non-sensitive text for testing.
- This tool is informational, not legal advice.

## Current implementation status
This starter version includes a popup UI, backend model calls, JSON schema validation and one retry. Streaming and benchmark automation are planned next.
