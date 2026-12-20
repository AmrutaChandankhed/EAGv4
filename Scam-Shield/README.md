# 🛡️ Scam Shield: an agentic AI Chrome extension

**Is this email or WhatsApp message a scam?** Open it, click Scam Shield, and watch an AI agent investigate:
it reads the sender and links, follows hidden short links, checks for lookalike brand domains, looks up how
old the website is in the live domain registry, scores the evidence, and gives a plain-English verdict.

Every step of the agent's reasoning is shown in the popup as a timeline: the LLM's thought, the tool it chose,
the arguments, and the tool's result.

Built for the *Agentic AI Chrome Plugin* assignment: a hand-written agent loop in Python, Google Gemini,
5 custom tools, no LangChain / LangGraph.

---

## Why an LLM alone can't do this

A plain chatbot can only judge the *wording* of a message. It cannot know:

| Fact | How Scam Shield finds it |
|---|---|
| Where a short link really goes | Follows the redirects live (HEAD requests only, the page is never opened) |
| How old the linked website is | Live RDAP lookup in the official domain registry |
| Whether `sbi-alerts-secure.com` is really SBI | Compares against the official domains of 23 brands |
| A consistent risk score | Fixed, explainable weights in Python, not the LLM's gut feeling |

Ask an LLM alone and it will guess these facts, or invent them.

---

## Architecture

```
 ┌──────────── Chrome ─────────────┐            ┌────────────── Python backend (server.py) ──────────────┐
 │                                 │            │                                                         │
 │  Email / WhatsApp Web page      │            │   AGENT LOOP (max 8 iterations)                         │
 │        │ text, links, sender    │  POST      │   history = [question + page text]                      │
 │        ▼                        │  /analyze  │   repeat:                                               │
 │  popup.js ──────────────────────┼──────────▶ │     reply = Gemini(full history)  ──▶ strict JSON      │
 │        ▲                        │            │     if {"answer"}: stream it, stop                      │
 │        │ one JSON line per step │  NDJSON    │     if {"tool_name"}: run tool, append result to history│
 │  timeline: thought → tool →     │◀───────────┼─────stream each step                                    │
 │  arguments → result → verdict   │  stream    │                                                         │
 └─────────────────────────────────┘            │   TOOLS ──▶ RDAP registries · link redirects · Python   │
                                                └─────────────────────────────────────────────────────────┘
```

The extension contains no analysis logic. It copies the raw page content, sends it, and draws the steps.

### The prompt sent to Gemini grows on every call

The loop keeps a `messages` list (roles `user`, `assistant`, `tool`). Before every call, `build_prompt()` turns
the WHOLE list into one prompt, so each call carries every past step:

```
User: Is this message genuine? Should I click the link?  + message text
Assistant: {"thought": "...", "tool_name": "extract_message_details", "tool_arguments": {}}
Tool Result: extract_message_details -> {...}
Assistant: {"thought": "...", "tool_name": "expand_short_link", "tool_arguments": {"url": "..."}}
Tool Result: expand_short_link -> {...}
...
Assistant: {"thought": "...", "answer": "VERDICT: LIKELY SCAM (risk score 100/100) ..."}
```

On a rate-limit error (429), the loop waits as long as Gemini asks ("retry in 12s") and tries again.

The LLM must reply with strict JSON, either `{"tool_name": ..., "tool_arguments": {...}}` or `{"answer": ...}`.
It may add a `"thought"` field, which the timeline shows as the reasoning for that step.
Replies are parsed robustly: ```` ``` ```` fences and stray text are stripped. If the JSON is still invalid,
the LLM is told what was wrong and asked again, up to 2 times.

---

## The tools

| Tool | What it does | Data source |
|---|---|---|
| `extract_message_details()` | Sender (name, address, claimed brand), every link with its **real** destination, links whose text shows a different domain, phone numbers, red-flag phrases (urgency, threats, OTP/password requests, payment requests) | The page, parsed in Python |
| `expand_short_link(url)` | Follows redirects hop by hop with HEAD requests to reveal the final destination, without downloading or running the page | Live HTTP |
| `check_lookalike_domains(domains)` | Detects brand impersonation: brand name inside a fake domain (`sbi-alerts-secure.com`), typos (`hdfcbnak.com`), character swaps (`amaz0n.in`), punycode | 23 official brand domains |
| `check_domain_age(domain)` | Registration date, age in days and registrar. Scam domains are usually days old. | Live RDAP (free, no key) |
| `calculate_risk_score(...)` | Combines the evidence into a 0-100 score with fixed weights and a per-signal breakdown | Python |

Every tool reports problems as `{"error": "..."}` with what went wrong and how to retry, for example:

- `Unknown tool 'check_domian_age'. Use one of these exact names: extract_message_details, expand_short_link, ...`
- `'bad domain!' is not a valid domain name. Pass just the domain, for example 'sbi.co.in' or 'bit.ly'.`
- `The .co registry does not offer RDAP lookups, so the age of x.co cannot be checked. Do not retry; rely on the other checks.`
- `'red_flag_phrase_count' must be a whole number such as 3, but got 'many'.`

---

## Project structure

```
Scam-Shield/
├── backend/
│   ├── server.py            # everything: tools, agent loop, endpoints (heavily commented)
│   ├── demo_pages/
│   │   ├── scam_email.html  # fictional KYC phishing email
│   │   └── safe_email.html  # fictional genuine GitHub security alert
│   ├── requirements.txt
│   └── .env.example
├── extension/
│   ├── manifest.json        # Manifest V3
│   ├── popup.html
│   └── popup.js             # collects page content, renders the timeline
├── docs/
│   ├── DEMO_SCRIPT.md       # 2-minute video script
│   └── LINKEDIN_POST.md
└── README.md
```

---

## Setup (Windows, about 5 minutes)

**1. Backend**

```powershell
cd Scam-Shield\backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # then put your key in .env
uvicorn server:app --port 8000
```

Get a free Gemini key at <https://aistudio.google.com/apikey>. Check that the server is up at <http://localhost:8000/health>.

**2. Extension**

1. Open `chrome://extensions` and switch on **Developer mode** (top right).
2. Click **Load unpacked** and choose the `Scam-Shield/extension` folder.
3. Pin 🛡️ Scam Shield to the toolbar.

**3. Try it**

Click the extension, then the **scam email** demo link. On the new tab, click the extension again and press **Check this message**.

---

## 3 demo queries

1. **Scam email** (`/demo/scam`): *"Is this message genuine? Should I click the link?"*
   Takes about 6 iterations: extract → expand the hidden link → lookalike check → domain age → score → **LIKELY SCAM**.
2. **Genuine email** (`/demo/safe`): *"Is this security alert real or phishing?"*
   It has the same urgent tone, but all domains are official and 19 years old, so the verdict is **LOOKS SAFE**.
   This shows the agent weighs evidence instead of reacting to scary words.
3. **Your own inbox or WhatsApp Web**: select a suspicious message and ask
   *"Where does this link really go, and how old is that website?"*

---

## Debugging

Inside the loop in `server.py` there is a commented-out hook:

```python
# import code; code.interact(local=locals())
```

Uncomment it, run a check, and the server pauses with a Python shell where you can inspect `messages`,
`decision` and `page`. Press Ctrl+Z then Enter (Windows) to continue. Every step is also printed to the server console.

---

## Privacy and limits

- The message text is sent to Google Gemini for analysis. Don't use it on messages you're not allowed to share.
- `expand_short_link` contacts the link's servers (HEAD requests only), so those servers see a request from your machine.
- RDAP isn't available for every domain ending (for example `.co`). The agent then relies on the other checks.
- The brand list is short and the domain-name parsing is simplified (no full Public Suffix List). This is a learning project,
  not a replacement for your bank's advice. In India, report fraud at **cybercrime.gov.in** or call **1930**.
