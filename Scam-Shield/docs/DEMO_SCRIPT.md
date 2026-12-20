# Scam Shield: 2-minute demo script

**Before recording:** backend running (`uvicorn server:app --port 8000`), extension pinned, both demo tabs
(`localhost:8000/demo/scam` and `/demo/safe`) open, browser zoom about 110%, notifications off.
Do one warm-up run so the first Gemini call isn't slow on camera.

| Time | On screen | What to say |
|---|---|---|
| 0:00–0:15 | Scam demo email, full screen | "This looks like a message from SBI: my KYC expires today, my account will be blocked, click here. Messages like this cost people money every day. Most people can't tell where a link really goes, or that a website was created two days ago. So I built an AI agent that checks." |
| 0:15–0:25 | Click 🛡️ Scam Shield, show the popup | "Scam Shield is a Chrome extension. I ask a normal question: is this genuine, should I click the link?" Click **Check this message**. |
| 0:25–1:05 | Steps appear one by one. Open 2 or 3 result panels. | "This isn't one LLM call. It's an agent loop. Step 1: the LLM decides to read the message. It finds the sender claims to be SBI but uses a different domain, and the link *shows* onlinesbi.sbi but actually points elsewhere. Step 2: it follows that hidden link safely, without opening it, and finds the real destination. Step 3: a lookalike check. Both domains imitate SBI. Step 4: a live lookup in the domain registry. The domain isn't even registered. Step 5: a fixed scoring tool turns the evidence into a risk score, so the verdict isn't just the LLM's opinion." |
| 1:05–1:20 | Red verdict box | "Verdict: likely scam, with the evidence in plain English and what to do: don't click, call the bank's official number, or report it to 1930." |
| 1:20–1:45 | Switch to the safe GitHub email and run again | "Here's a genuine security alert. It also sounds urgent. But every link goes to github.com, a 19-year-old official domain. The agent says it looks safe. It weighs evidence instead of panicking at scary words." |
| 1:45–2:00 | Split view: popup plus `server.py` in VS Code | "Under the hood: a hand-written Python loop with Gemini. The full conversation goes back on every call, there are 5 custom tools, and every LLM reply is strict JSON. No frameworks. Link to the code is in the description." |

**If something fails live:** a red error card appears. Say "the agent tells you exactly what went wrong", then run it again.
