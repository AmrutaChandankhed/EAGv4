// Scam Shield popup.
// It only does three things:
//   1. collect the raw text and links of the current tab,
//   2. send them with the user's question to the Python backend,
//   3. draw each agent step as it streams back.
// All the analysis happens in Python (backend/server.py).

const BACKEND = "http://localhost:8000";

const queryBox = document.getElementById("query");
const checkButton = document.getElementById("check");
const timeline = document.getElementById("timeline");

// Example question chips fill the text box.
document.querySelectorAll(".examples button").forEach((chip) => {
  chip.addEventListener("click", () => (queryBox.value = chip.textContent));
});

// Links that open the fictional demo emails served by the backend.
document.getElementById("demo-scam").addEventListener("click", () => chrome.tabs.create({ url: `${BACKEND}/demo/scam` }));
document.getElementById("demo-safe").addEventListener("click", () => chrome.tabs.create({ url: `${BACKEND}/demo/safe` }));

checkButton.addEventListener("click", runCheck);

async function runCheck() {
  timeline.innerHTML = "";
  checkButton.disabled = true;
  checkButton.textContent = "Investigating...";
  const status = addElement(timeline, "div", "status", "Reading the message on this page...");

  try {
    const page = await readCurrentPage();
    status.textContent = "Agent is working. Steps appear below as they happen.";

    const response = await fetch(`${BACKEND}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: queryBox.value.trim(), page }),
    });
    if (!response.ok) {
      throw new Error(`Backend error ${response.status}: ${await response.text()}`);
    }
    await readEventStream(response, renderEvent);
    status.remove();
  } catch (error) {
    status.remove();
    const message = String(error.message).includes("Failed to fetch")
      ? "Can't reach the backend at localhost:8000. Start it with: uvicorn server:app --port 8000"
      : error.message;
    addElement(timeline, "div", "card error", message);
  } finally {
    checkButton.disabled = false;
    checkButton.textContent = "Check this message";
  }
}

// Run collectPageContent() inside the current tab and return what it found.
async function readCurrentPage() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  try {
    const [injection] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: collectPageContent,
    });
    return injection.result;
  } catch {
    throw new Error(
      "Chrome doesn't allow extensions to read this page (for example chrome:// pages or the Web Store). " +
        "Open the email or message and try again."
    );
  }
}

// This function runs INSIDE the web page, not in the popup.
// It only copies raw text and links; no analysis happens here.
function collectPageContent() {
  const gmailBody = document.querySelector(".a3s");              // Gmail: body of the open email
  const gmailSender = document.querySelector("span.gD[email]");  // Gmail: sender of the open email
  const container = gmailBody || document.body;

  const links = [...container.querySelectorAll("a[href]")].slice(0, 100).map((a) => ({
    text: a.innerText.trim().slice(0, 200),
    href: a.href,
  }));

  return {
    url: location.href,
    title: document.title,
    selected_text: String(window.getSelection()).slice(0, 8000),
    page_text: (container.innerText || "").slice(0, 8000),
    links,
    sender_name: gmailSender ? gmailSender.innerText.trim() : "",
    sender_email: gmailSender ? gmailSender.getAttribute("email") : "",
  };
}

// The backend streams NDJSON: one JSON object per line. Hand each one to onEvent as it arrives.
async function readEventStream(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let newline;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) onEvent(JSON.parse(line));
    }
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer));
}

// Draw one event from the agent loop.
function renderEvent(event) {
  if (event.type === "start") {
    addElement(timeline, "div", "status", `Model: ${event.model} · max ${event.max_iterations} steps`);
  } else if (event.type === "step") {
    renderStep(event);
  } else if (event.type === "retry") {
    const card = addElement(timeline, "div", "card retry");
    addElement(card, "div", "step-title", `Step ${event.iteration} · JSON repair`);
    addElement(card, "div", "thought", event.message);
  } else if (event.type === "answer") {
    renderAnswer(event);
  } else if (event.type === "error") {
    addElement(timeline, "div", "card error", event.message);
  }
}

function renderStep(event) {
  const hasError = event.tool_result && event.tool_result.error;
  const card = addElement(timeline, "div", hasError ? "card tool-error" : "card");
  addElement(card, "div", "step-title", `Step ${event.iteration} · LLM chose a tool`);
  if (event.thought) addElement(card, "div", "thought", `🧠 ${event.thought}`);
  addElement(card, "div", "call", `🔧 ${event.tool_name}(${JSON.stringify(event.tool_arguments)})`);

  const details = addElement(card, "details");
  addElement(details, "summary", "", hasError ? "⚠️ Tool error (sent back to the LLM to fix)" : "📄 Tool result");
  addElement(details, "pre", "", JSON.stringify(event.tool_result, null, 2));
  if (hasError) details.open = true;
}

function renderAnswer(event) {
  const card = addElement(timeline, "div", "card");
  addElement(card, "div", "step-title", `Step ${event.iteration} · Final answer`);
  if (event.thought) addElement(card, "div", "thought", `🧠 ${event.thought}`);

  // Colour the verdict box from the first line, e.g. "VERDICT: LIKELY SCAM (risk score 93/100)".
  const firstLine = event.answer.split("\n")[0].toUpperCase();
  let style = "answer";
  if (firstLine.includes("SCAM")) style += " scam";
  else if (firstLine.includes("SUSPICIOUS")) style += " suspicious";
  else if (firstLine.includes("SAFE")) style += " safe";
  addElement(timeline, "div", style, event.answer);
}

// Create an element with a class and text (textContent, never innerHTML, so page data can't inject HTML).
function addElement(parent, tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  parent.appendChild(element);
  return element;
}
