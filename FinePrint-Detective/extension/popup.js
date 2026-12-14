const analyzeBtn = document.getElementById("analyzeBtn");
const benchmarkBtn = document.getElementById("benchmarkBtn");
const agreement = document.getElementById("agreement");
const model = document.getElementById("model");
const status = document.getElementById("status");
const result = document.getElementById("result");
const resultContent = document.getElementById("resultContent");
const streamSection = document.getElementById("streamSection");
const streamOutput = document.getElementById("streamOutput");
const benchmarkStatus = document.getElementById("benchmarkStatus");
const benchmarkResults = document.getElementById("benchmarkResults");

const API_BASE = "http://localhost:3000";

analyzeBtn.addEventListener("click", async () => {
  const text = agreement.value.trim();
  if (!text) {
    status.textContent = "Please paste agreement text first.";
    return;
  }

  setBusy(true);
  status.textContent = "Starting analysis...";
  result.classList.add("hidden");
  streamSection.classList.remove("hidden");
  streamOutput.textContent = "";

  try {
    const response = await fetch(`${API_BASE}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ agreement: text, model: model.value })
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.error || `Request failed (${response.status}).`);
    }
    if (!response.body) throw new Error("Streaming response is not available in this browser.");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let completed = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const messages = buffer.split("\n\n");
      buffer = messages.pop() || "";

      for (const message of messages) {
        const line = message.split("\n").find(item => item.startsWith("data: "));
        if (!line) continue;

        const event = JSON.parse(line.slice(6));

        if (event.type === "status") {
          status.textContent = event.message;
        } else if (event.type === "token") {
          streamOutput.textContent += event.text;
          streamOutput.scrollTop = streamOutput.scrollHeight;
        } else if (event.type === "retry") {
          streamOutput.textContent = "";
          status.textContent = event.message;
        } else if (event.type === "complete") {
          completed = true;
          displayResults(event.analysis);
          result.classList.remove("hidden");
          streamSection.classList.add("hidden");
          status.textContent =
            `Completed with ${event.modelId}. Attempts: ${event.attempts}. ` +
            `Latency: ${(event.latencyMs / 1000).toFixed(2)} seconds.`;
        } else if (event.type === "error") {
          throw new Error(event.message);
        }
      }
    }

    if (!completed) {
      throw new Error("The connection ended before a validated result was received.");
    }
  } catch (error) {
    status.textContent = "Error: " + error.message;
  } finally {
    setBusy(false);
  }
});

benchmarkBtn.addEventListener("click", async () => {
  setBenchmarkBusy(true);
  benchmarkStatus.textContent = "Running 10 tasks against Gemini and OpenRouter. Please keep this window open...";
  benchmarkResults.classList.add("hidden");
  benchmarkResults.replaceChildren();

  try {
    const response = await fetch(`${API_BASE}/benchmark`, { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Benchmark failed.");

    displayBenchmark(data);
    benchmarkStatus.textContent = `Benchmark finished: ${data.taskCount} tasks per model.`;
    benchmarkResults.classList.remove("hidden");
  } catch (error) {
    benchmarkStatus.textContent = "Benchmark error: " + error.message;
  } finally {
    setBenchmarkBusy(false);
  }
});

function setBusy(busy) {
  analyzeBtn.disabled = busy;
  benchmarkBtn.disabled = busy;
  model.disabled = busy;
  analyzeBtn.textContent = busy ? "Analyzing..." : "Analyze agreement →";
}

function setBenchmarkBusy(busy) {
  benchmarkBtn.disabled = busy;
  analyzeBtn.disabled = busy;
  model.disabled = busy;
  benchmarkBtn.textContent = busy ? "Benchmark running..." : "Run 10-task benchmark";
}

function addTextElement(parent, tag, text, className) {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  parent.appendChild(element);
  return element;
}

function displayResults(data) {
  resultContent.replaceChildren();

  const cards = [
    ["Summary", data.summary],
    ["Cancellation policy", data.cancellation_policy],
    ["Automatic renewal", data.automatic_renewal],
    ["Additional charges", data.additional_charges]
  ];

  cards.forEach(([heading, value]) => {
    const card = document.createElement("div");
    card.className = "result-card";
    addTextElement(card, "h3", heading);
    addTextElement(card, "p", value);
    resultContent.appendChild(card);
  });

  const risks = document.createElement("div");
  risks.className = "result-card";
  addTextElement(risks, "h3", "Things to watch out for");
  const riskList = document.createElement("ul");
  (data.risks || []).forEach(item => addTextElement(riskList, "li", item));
  risks.appendChild(riskList);
  resultContent.appendChild(risks);

  addTextElement(resultContent, "p", "Severity: " + data.severity, `tag severity-${data.severity.toLowerCase()}`);
}

function displayBenchmark(data) {
  benchmarkResults.replaceChildren();

  const table = document.createElement("table");
  table.className = "benchmark-table";
  const header = document.createElement("tr");
  ["Metric", "Gemini", "OpenRouter"].forEach(label => addTextElement(header, "th", label));
  table.appendChild(header);

  const gemini = data.models.gemini;
  const openrouter = data.models.openrouter;

  const rows = [
    ["Model", gemini.modelId, openrouter.modelId],
    ["Successful tasks", `${gemini.successfulTasks}/${data.taskCount}`, `${openrouter.successfulTasks}/${data.taskCount}`],
    ["Valid JSON rate", `${gemini.validJsonRate}%`, `${openrouter.validJsonRate}%`],
    ["Average latency", `${(gemini.averageLatencyMs / 1000).toFixed(2)} s`, `${(openrouter.averageLatencyMs / 1000).toFixed(2)} s`],
    ["Total API cost",
      formatCost(gemini.totalCostUsd, gemini.costStatus),
      formatCost(openrouter.totalCostUsd, openrouter.costStatus)]
  ];

  rows.forEach(row => {
    const tr = document.createElement("tr");
    row.forEach(value => addTextElement(tr, "td", String(value)));
    table.appendChild(tr);
  });

  benchmarkResults.appendChild(table);

  const note = document.createElement("p");
  note.className = "hint";
  note.textContent = "Success means the model returned an analysis that passed the JSON schema. JSON rate measures parseable JSON, even if the schema was not satisfied. Cost is shown only when API pricing rates are configured in backend/.env.";
  benchmarkResults.appendChild(note);

  const details = document.createElement("details");
  addTextElement(details, "summary", "View individual task results");
  for (const key of ["gemini", "openrouter"]) {
    const modelBlock = document.createElement("div");
    modelBlock.className = "result-card";
    addTextElement(modelBlock, "h3", key === "gemini" ? "Gemini tasks" : "OpenRouter tasks");
    data.models[key].tasks.forEach(task => {
      const line = `${task.id} – ${task.name}: ${task.success ? "PASS" : "FAIL"}; JSON: ${task.validJson ? "valid" : "invalid"}; ${(task.latencyMs / 1000).toFixed(2)} s` +
        (task.error ? `; ${task.error}` : "");
      addTextElement(modelBlock, "p", line);
    });
    details.appendChild(modelBlock);
  }
  benchmarkResults.appendChild(details);
}

function formatCost(value, status) {
  if (value !== null) return `$${value.toFixed(6)}`;

  if (status === "No successful API calls") {
    return "Unavailable (API error)";
  }

  return "Configure rates";
}
