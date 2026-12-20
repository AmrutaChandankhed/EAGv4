# LinkedIn post draft

---

"Your KYC expires today. Your account will be blocked in 24 hours. Click here."

Most of us have seen a message like this. What we can't see is that the link hides its real destination, or that the
"bank" website was registered two days ago. Scams are designed to make you act before you check.

As part of my Agentic AI course, I built **Scam Shield**, a Chrome extension that checks for you, and shows its work.

Click it on a suspicious email or WhatsApp Web message, and an AI agent investigates step by step:
• reads the sender and every link, including links whose text says one website but open another
• follows hidden short links safely, without opening the page
• checks whether a domain imitates a known bank or brand
• looks up how old the website is in the live domain registry
• turns the evidence into a risk score with fixed, explainable weights

What I wanted to learn was the agent pattern itself, so there are no frameworks. It's a hand-written Python loop:
Gemini decides the next step, Python runs the tool, and the full conversation goes back to the model until it has
enough evidence. The extension shows every step: the model's reasoning, the tool it chose, and the result.

Two things surprised me:
1. Tools and their error messages matter more than the prompt. "Unknown tool, use one of these exact names" fixes more problems than any prompt tweak.
2. Keeping the score in plain code, and the reasoning in the LLM, made the verdicts far more consistent.

Demo video and code: [link]

If you've helped a parent or friend through a scam message, I'd love to hear which checks you'd add.

#AgenticAI #GenAI #Python #CyberSecurity #ChromeExtension
