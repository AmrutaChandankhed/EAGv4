require("dotenv").config();

const express = require("express");
const cors = require("cors");
const Ajv = require("ajv");
const { GoogleGenAI } = require("@google/genai");
const fs = require("fs");
const path = require("path");

const app = express();
const ajv = new Ajv({ allErrors: true });

app.use(cors());
app.use(express.json({ limit: "100kb" }));

const GEMINI_MODEL = process.env.GEMINI_MODEL || "gemini-3.5-flash-lite";
// Free OpenRouter models end in ":free". See openrouter.ai/models (filter by price: free).
// Comma-separated list, tried in order: if a model is busy or no longer free,
// the next one is used (at most 3, to save the free daily request limit).
const OPENROUTER_MODELS = (
  process.env.OPENROUTER_MODEL ||
    "nvidia/nemotron-3.5-super-vl:free,google/gemma-4-31b-it:free,z-ai/glm-5.3:free"
)
  .split(",")
  .map(id => id.trim())
  .filter(Boolean)
  .slice(0, 3);
const OPENROUTER_MODEL = OPENROUTER_MODELS.join(", ");
const OPENROUTER_API_KEY = process.env.OPENROUTER_API_KEY || "";

const gemini = process.env.GEMINI_API_KEY
  ? new GoogleGenAI({ apiKey: process.env.GEMINI_API_KEY })
  : null;

const openrouter = Boolean(OPENROUTER_API_KEY);

// Both providers are asked to produce this same JSON structure.
const schema = {
  type: "object",
  properties: {
    summary: { type: "string" },
    cancellation_policy: { type: "string" },
    automatic_renewal: { type: "string" },
    additional_charges: { type: "string" },
    risks: { type: "array", items: { type: "string" } },
    severity: { type: "string", enum: ["LOW", "MEDIUM", "HIGH"] }
  },
  required: [
    "summary",
    "cancellation_policy",
    "automatic_renewal",
    "additional_charges",
    "risks",
    "severity"
  ],
  additionalProperties: false
};

const validate = ajv.compile(schema);

const systemPrompt = `
You are FinePrint Detective, an agreement analysis assistant.
Analyze only the supplied agreement text. Do not invent fees, dates,
obligations, or conditions. If something is absent, say
"Not specified in the provided text". Distinguish explicitly stated
terms from possible risks. Return only a JSON object matching the
provided schema. Do not wrap the JSON in Markdown code fences.
`;

const benchmarkTasks = [
  {
    id: "T1",
    name: "Pre-existing condition exclusion",
    agreement: "The insurer excludes all claims related to pre-existing conditions, whether disclosed or undisclosed, and may reject such claims at its sole discretion."
  },
  {
    id: "T2",
    name: "Unilateral cancellation",
    agreement: "The provider may terminate this agreement at any time without prior notice or providing a reason."
  },
  {
    id: "T3",
    name: "Automatic renewal",
    agreement: "This subscription renews automatically every 12 months. The customer may cancel by giving 30 days written notice before the renewal date."
  },
  {
    id: "T4",
    name: "Additional charges",
    agreement: "A service fee, processing fee and applicable taxes may be added to the displayed price. The amounts of these fees are not stated in this agreement."
  },
  {
    id: "T5",
    name: "Broad liability exclusion",
    agreement: "The provider shall not be liable for any direct, indirect, incidental, special or consequential loss arising from use of the service, regardless of cause."
  },
  {
    id: "T6",
    name: "Claim settlement period",
    agreement: "Eligible claims will be processed by the insurer. This agreement does not specify a timeframe for claim processing or payment."
  },
  {
    id: "T7",
    name: "Customer data sharing",
    agreement: "The company may share customer information with affiliates and selected third parties for business purposes. The agreement does not identify those parties or explain how long information is retained."
  },
  {
    id: "T8",
    name: "Unilateral price increase",
    agreement: "The provider may increase subscription fees at any time. The customer will be charged the revised amount on the next billing date."
  },
  {
    id: "T9",
    name: "Ambiguous coverage wording",
    agreement: "Coverage may be provided for eligible events subject to applicable conditions and the insurer's assessment. The specific eligible events and conditions are not listed in this clause."
  },
  {
    id: "T10",
    name: "Clear renewal and cancellation terms",
    agreement: "The subscription costs 500 rupees per month including taxes. It renews monthly. The customer can cancel at any time from account settings, and cancellation takes effect at the end of the current paid month. No cancellation fee applies."
  }
];

function makePrompt(agreement, validationError = "") {
  return `${systemPrompt}

Agreement to analyze:
${agreement}

${validationError
      ? `Your previous response failed validation. Validation error: ${validationError}
Correct the response. Return a complete JSON object matching the schema exactly.`
      : "Return a complete JSON object matching the schema exactly."}`;
}

function parseAndValidate(raw) {
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch {
    const error = new Error("The model response was not valid JSON.");
    error.jsonParseable = false;
    throw error;
  }

  if (!validate(parsed)) {
    const error = new Error(
      ajv.errorsText(validate.errors, { separator: "; " })
    );
    error.jsonParseable = true;
    throw error;
  }

  return parsed;
}

function addUsage(total, usage) {
  total.inputTokens += Number(usage?.inputTokens || 0);
  total.outputTokens += Number(usage?.outputTokens || 0);
}

async function callGemini(agreement, validationError, onChunk) {
  if (!gemini) {
    throw new Error("GEMINI_API_KEY is not configured in backend/.env.");
  }

  const stream = await gemini.models.generateContentStream({
    model: GEMINI_MODEL,
    contents: makePrompt(agreement, validationError),
    config: {
      responseMimeType: "application/json",
      responseJsonSchema: schema
    }
  });

  let raw = "";
  let usage = null;

  for await (const chunk of stream) {
    const piece = chunk.text || "";
    if (piece) {
      raw += piece;
      onChunk?.(piece);
    }
    if (chunk.usageMetadata) usage = chunk.usageMetadata;
  }

  return {
    raw,
    usage: {
      inputTokens: usage?.promptTokenCount || 0,
      outputTokens:
        (usage?.candidatesTokenCount || 0) + (usage?.thoughtsTokenCount || 0)
    }
  };
}

// Free models may wrap JSON in Markdown fences despite instructions; strip them.
function stripCodeFences(text) {
  const match = text.trim().match(/^```(?:json)?\s*([\s\S]*?)\s*```$/i);
  return match ? match[1] : text.trim();
}

// Errors worth trying the next model for: busy (429), no longer free / not found (404),
// or provider temporarily down (502/503).
const OPENROUTER_FALLBACK_STATUSES = new Set([404, 429, 502, 503]);

async function callOpenRouterModel(modelId, agreement, validationError, onChunk) {
  const response = await fetch("https://openrouter.ai/api/v1/chat/completions", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${OPENROUTER_API_KEY}`,
      "X-Title": "FinePrint Detective"
    },
    body: JSON.stringify({
      model: modelId,
      max_tokens: 2000,
      temperature: 0.2,
      stream: true,
      messages: [
        {
          role: "system",
          content: `${systemPrompt}\nJSON schema:\n${JSON.stringify(schema)}`
        },
        { role: "user", content: makePrompt(agreement, validationError) }
      ]
    })
  });

  if (!response.ok) {
    const body = await response.text();
    const error = new Error(`OpenRouter API error ${response.status} (${modelId}): ${body.slice(0, 300)}`);
    error.canFallback = OPENROUTER_FALLBACK_STATUSES.has(response.status);
    throw error;
  }

  let raw = "";
  let usage = null;
  let modelUsed = modelId;
  let buffer = "";
  const decoder = new TextDecoder();

  // Server-Sent Events: "data: {...}" lines, ending with "data: [DONE]".
  // Lines starting with ":" are keep-alive comments and are skipped.
  for await (const bytes of response.body) {
    buffer += decoder.decode(bytes, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop();

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) continue;
      const data = trimmed.slice(5).trim();
      if (data === "[DONE]") continue;

      const chunk = JSON.parse(data);
      if (chunk.error) {
        const error = new Error(`OpenRouter error (${modelId}): ${chunk.error.message || "unknown"}`);
        // Only switch models if nothing has been streamed to the popup yet.
        error.canFallback = raw === "";
        throw error;
      }
      const piece = chunk.choices?.[0]?.delta?.content || "";
      if (piece) {
        raw += piece;
        onChunk?.(piece);
      }
      if (chunk.usage) usage = chunk.usage;
      if (chunk.model) modelUsed = chunk.model;
    }
  }

  return {
    raw: stripCodeFences(raw),
    modelUsed,
    usage: {
      inputTokens: usage?.prompt_tokens || 0,
      outputTokens: usage?.completion_tokens || 0
    }
  };
}

// Try each configured model in order; move on when one is busy or no longer free.
async function callOpenRouter(agreement, validationError, onChunk) {
  if (!openrouter) {
    throw new Error("OPENROUTER_API_KEY is not configured in backend/.env.");
  }

  const failures = [];
  for (const modelId of OPENROUTER_MODELS) {
    try {
      return await callOpenRouterModel(modelId, agreement, validationError, onChunk);
    } catch (error) {
      if (!error.canFallback) throw error;
      console.warn(`OpenRouter: ${modelId} unavailable, trying next model.`);
      failures.push(error.message);
    }
  }

  throw new Error(
    `All OpenRouter models are busy or unavailable. Try again in a minute.\n${failures.join("\n")}`
  );
}

function callProvider(model, agreement, validationError, onChunk) {
  if (model === "gemini") {
    return callGemini(agreement, validationError, onChunk);
  }
  if (model === "openrouter") {
    return callOpenRouter(agreement, validationError, onChunk);
  }
  throw new Error("Unsupported model.");
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// Temporary provider problems (overloaded, network drop, stream cut off) are not
// JSON/schema failures. They get one extra try after a short wait; this is
// separate from the single validation retry.
const PROVIDER_RETRY_DELAY_MS = 2000;

function isTransientProviderError(error) {
  const status = Number(error?.status || error?.code);
  if ([429, 500, 502, 503, 504].includes(status)) return true;
  return /fetch failed|ECONNRESET|ETIMEDOUT|socket hang up|Incomplete JSON|high demand|UNAVAILABLE|overloaded|busy or unavailable|\b50[0234]\b|\b429\b/i
    .test(error?.message || "");
}

async function callProviderWithRetry(model, agreement, validationError, onChunk, onEvent) {
  try {
    return await callProvider(model, agreement, validationError, onChunk);
  } catch (error) {
    if (!isTransientProviderError(error)) throw error;
    console.warn(`${model}: temporary provider error, retrying in ${PROVIDER_RETRY_DELAY_MS / 1000}s: ${error.message.slice(0, 120)}`);
    onEvent?.({
      type: "retry",
      message: `The model service had a temporary problem. Trying again in ${PROVIDER_RETRY_DELAY_MS / 1000} seconds...`
    });
    await sleep(PROVIDER_RETRY_DELAY_MS);
    return callProvider(model, agreement, validationError, onChunk);
  }
}

async function runValidatedAnalysis(model, agreement, onEvent) {
  let validationError = "";
  let lastJsonParseable = false;
  let attempts = 0;
  let modelUsed = "";
  const usage = { inputTokens: 0, outputTokens: 0 };
  const startedAt = Date.now();

  for (let attempt = 1; attempt <= 2; attempt++) {
    attempts = attempt;
    let raw = "";

    try {
      const result = await callProviderWithRetry(
        model,
        agreement,
        validationError,
        piece => {
          raw += piece;
          onEvent?.({ type: "token", attempt, text: piece });
        },
        onEvent
      );

      addUsage(usage, result.usage);
      modelUsed = result.modelUsed || modelUsed;

      // Both providers return JSON text.
      raw = result.raw;
      if (attempt === 1 && agreement.includes("[TEST_RETRY]")) {
        raw = '{"summary":"Forced incomplete reply missing required fields"}';
      }
      try {
        const analysis = parseAndValidate(raw);
        lastJsonParseable = true;
        return {
          success: true,
          analysis,
          attempts,
          jsonParseable: true,
          usage,
          modelUsed,
          latencyMs: Date.now() - startedAt
        };
      } catch (error) {
        lastJsonParseable = error.jsonParseable === true;
        validationError = error.message;

        if (attempt === 1) {
          onEvent?.({
            type: "retry",
            message: `Response validation failed: ${validationError}. Retrying once...`
          });
        } else {
          return {
            success: false,
            error: `JSON/schema validation failed after one retry: ${validationError}`,
            attempts,
            jsonParseable: lastJsonParseable,
            usage,
            latencyMs: Date.now() - startedAt
          };
        }
      }
    } catch (error) {
      // Provider/network errors are not schema errors; do not retry them as JSON failures.
      throw error;
    }
  }

  return {
    success: false,
    error: "Analysis could not be validated.",
    attempts,
    jsonParseable: lastJsonParseable,
    usage,
    latencyMs: Date.now() - startedAt
  };
}

function getCost(model, usage) {
  const prefix = model === "gemini" ? "GEMINI" : "OPENROUTER";
  const inputRate = process.env[`${prefix}_INPUT_USD_PER_MILLION`];
  const outputRate = process.env[`${prefix}_OUTPUT_USD_PER_MILLION`];

  // Leave cost unavailable until the user configures current provider pricing.
  if (inputRate === undefined || inputRate === "" ||
    outputRate === undefined || outputRate === "") {
    return null;
  }

  const input = Number(inputRate);
  const output = Number(outputRate);
  if (!Number.isFinite(input) || !Number.isFinite(output)) return null;

  return (
    (usage.inputTokens / 1_000_000) * input +
    (usage.outputTokens / 1_000_000) * output
  );
}

function modelName(model) {
  return model === "gemini" ? GEMINI_MODEL : OPENROUTER_MODEL;
}

app.get("/health", (_req, res) => {
  res.json({
    status: "FinePrint Detective backend running",
    models: {
      gemini: { configured: Boolean(gemini), model: GEMINI_MODEL },
      openrouter: { configured: openrouter, model: OPENROUTER_MODEL }
    }
  });
});

// Server-Sent Events: progressive response tokens, retry status, then validated result.
app.post("/analyze", async (req, res) => {
  const { agreement, model } = req.body || {};

  if (typeof agreement !== "string" || !agreement.trim() || agreement.length > 20000) {
    return res.status(400).json({
      error: "Agreement text must be between 1 and 20,000 characters."
    });
  }

  if (!["gemini", "openrouter"].includes(model)) {
    return res.status(400).json({ error: "Unsupported model." });
  }

  res.status(200);
  res.set({
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no"
  });
  res.flushHeaders?.();

  const send = payload => {
    if (!res.writableEnded) res.write(`data: ${JSON.stringify(payload)}\n\n`);
  };

  try {
    send({ type: "status", message: `Connecting to ${modelName(model)}...` });

    const result = await runValidatedAnalysis(model, agreement, send);

    if (!result.success) {
      send({ type: "error", message: result.error });
      return res.end();
    }

    send({
      type: "complete",
      model,
      // For OpenRouter, show the model that actually answered (after any fallback).
      modelId: result.modelUsed || modelName(model),
      attempts: result.attempts,
      latencyMs: result.latencyMs,
      analysis: result.analysis
    });
    res.end();
  } catch (error) {
    console.error("Analysis error:", error);
    send({ type: "error", message: error.message || "Analysis failed." });
    res.end();
  }
});

// Benchmark results are written here (repository root) so they can be committed.
const RESULTS_FILE = path.join(__dirname, "..", "benchmark-results.md");

// Pause between OpenRouter tasks to stay under the free limit (~20 requests/minute).
const OPENROUTER_TASK_DELAY_MS = 3000;


function formatCostCell(m) {
  if (m.totalCostUsd !== null) return `$${m.totalCostUsd.toFixed(6)}`;
  return m.costStatus === "No successful API calls" ? "Unavailable (API error)" : "Rates not configured";
}

function escapeCell(text) {
  return String(text ?? "").replace(/\|/g, "\\|").replace(/\s+/g, " ").trim();
}

function buildResultsMarkdown(report) {
  const keys = Object.keys(report.models);
  const models = keys.map(key => report.models[key]);
  const labels = keys.map(key => (key === "gemini" ? "Gemini" : "OpenRouter (free)"));
  const row = cells => `| ${cells.join(" | ")} |`;

  const lines = [
    "# FinePrint Detective: Benchmark Results",
    "",
    `Generated: ${report.generatedAt}  `,
    `Tasks per model: ${report.taskCount}`,
    "",
    "## Summary",
    "",
    row(["Metric", ...labels]),
    row(["---", ...labels.map(() => "---")]),
    row(["Model", ...models.map(m => `\`${m.modelId}\``)]),
    row(["Success (passed schema)", ...models.map(m => `${m.successfulTasks}/${report.taskCount} (${m.successRate}%)`)]),
    row(["Valid-JSON rate", ...models.map(m => `${m.validJsonRate}%`)]),
    row(["Average latency", ...models.map(m => `${(m.averageLatencyMs / 1000).toFixed(2)} s`)]),
    row(["Total cost", ...models.map(formatCostCell)]),
    "",
    "- **Success**: the reply passed JSON-schema validation (after at most one retry that includes the validation error).",
    "- **Valid-JSON rate**: the final reply was parseable JSON, even if it did not satisfy the schema.",
    "- **Latency**: wall-clock time per task, including a retry if one was needed.",
    "- **Cost**: tokens × the per-million-token rates in `backend/.env`. OpenRouter `:free` models cost $0.",
    ""
  ];

  keys.forEach((key, i) => {
    lines.push(`## ${labels[i]}: per-task results`, "");
    lines.push(row(["Task", "Name", "Result", "Valid JSON", "Attempts", "Latency", "Model used", "Error"]));
    lines.push(row(["---", "---", "---", "---", "---", "---", "---", "---"]));
    for (const t of report.models[key].tasks) {
      lines.push(row([
        t.id,
        escapeCell(t.name),
        t.success ? "PASS" : "FAIL",
        t.validJson ? "yes" : "no",
        t.attempts,
        `${(t.latencyMs / 1000).toFixed(2)} s`,
        escapeCell(t.modelUsed || report.models[key].modelId),
        escapeCell(t.error ? t.error.slice(0, 160) : "")
      ]));
    }
    lines.push("");
  });

  return lines.join("\n");
}

app.post("/benchmark", async (req, res) => {
  const requestedModels = ["gemini", "openrouter"];
  const report = {
    taskCount: benchmarkTasks.length,
    generatedAt: new Date().toISOString(),
    models: {}
  };

  for (const model of requestedModels) {
    const taskResults = [];
    let successfulTasks = 0;
    let validJsonTasks = 0;
    let totalLatencyMs = 0;
    let totalCostUsd = 0;
    let costAvailable = true;
    let costedTasks = 0;

    for (const [index, task] of benchmarkTasks.entries()) {
      if (model === "openrouter" && index > 0) await sleep(OPENROUTER_TASK_DELAY_MS);
      const startedAt = Date.now();
      try {
        const result = await runValidatedAnalysis(model, task.agreement);
        const latencyMs = result.latencyMs ?? (Date.now() - startedAt);
        totalLatencyMs += latencyMs;

        if (result.success) successfulTasks++;
        if (result.jsonParseable) validJsonTasks++;

        const cost = getCost(model, result.usage);

        if (cost === null) {
          costAvailable = false;
        } else {
          totalCostUsd += cost;
          costedTasks++;
        }

        taskResults.push({
          id: task.id,
          name: task.name,
          success: result.success,
          validJson: result.jsonParseable,
          attempts: result.attempts,
          latencyMs,
          modelUsed: result.modelUsed || null,
          error: result.success ? null : result.error
        });
      } catch (error) {
        totalLatencyMs += Date.now() - startedAt;
        //costAvailable = false;
        taskResults.push({
          id: task.id,
          name: task.name,
          success: false,
          validJson: false,
          attempts: 0,
          latencyMs: Date.now() - startedAt,
          error: error.message
        });
      }
    }

    report.models[model] = {
      modelId: modelName(model),
      configured: model === "gemini" ? Boolean(gemini) : openrouter,
      successfulTasks,
      successRate: Number((successfulTasks / benchmarkTasks.length * 100).toFixed(1)),
      validJsonTasks,
      validJsonRate: Number((validJsonTasks / benchmarkTasks.length * 100).toFixed(1)),
      averageLatencyMs: Math.round(totalLatencyMs / benchmarkTasks.length),
      totalCostUsd: costAvailable && costedTasks > 0
        ? Number(totalCostUsd.toFixed(8))
        : null,

      costStatus: !costAvailable
        ? "Configure rates"
        : costedTasks === 0
          ? "No successful API calls"
          : "Available",
      tasks: taskResults
    };
  }

  try {
    fs.writeFileSync(RESULTS_FILE, buildResultsMarkdown(report), "utf8");
    report.savedTo = "benchmark-results.md";
    console.log(`Benchmark results saved to ${RESULTS_FILE}`);
  } catch (error) {
    console.error("Could not save benchmark results:", error);
    report.saveError = error.message;
  }

  res.json(report);
});

const port = Number(process.env.PORT) || 3000;
app.listen(port, () => {
  console.log(`FinePrint Detective backend running on port ${port}`);
  console.log(`Gemini model: ${GEMINI_MODEL} (${gemini ? "configured" : "not configured"})`);
  console.log(`OpenRouter model: ${OPENROUTER_MODEL} (${openrouter ? "configured" : "not configured"})`);
});
