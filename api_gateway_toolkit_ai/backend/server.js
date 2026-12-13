require("dotenv").config();

const express = require("express");
const cors = require("cors");
const Ajv = require("ajv");
const { GoogleGenAI } = require("@google/genai");
const Anthropic = require("@anthropic-ai/sdk");

const app = express();
const ajv = new Ajv({ allErrors: true });

app.use(cors());
app.use(express.json({ limit: "100kb" }));

const GEMINI_35_LITE = process.env.GEMINI_LITE_MODEL || "gemini-3.5-flash-lite";
const GEMINI_31_LITE = process.env.GEMINI_LITE_31_MODEL || "gemini-3.1-flash-lite";
const CLAUDE_HAIKU = process.env.CLAUDE_MODEL || "claude-haiku-4-5";

const gemini = process.env.GEMINI_API_KEY
  ? new GoogleGenAI({ apiKey: process.env.GEMINI_API_KEY })
  : null;

const claude = process.env.CLAUDE_API_KEY
  ? new Anthropic({ apiKey: process.env.CLAUDE_API_KEY })
  : null;

const MODELS = {
  "gemini-3.5-flash-lite": {
    provider: "gemini",
    modelId: GEMINI_35_LITE,
    label: "Gemini 3.5 Flash-Lite",
    inputRateEnv: "GEMINI_35_LITE_INPUT_USD_PER_MILLION",
    outputRateEnv: "GEMINI_35_LITE_OUTPUT_USD_PER_MILLION",
    defaultInputRate: 0.30,
    defaultOutputRate: 2.50
  },
  "gemini-3.1-flash-lite": {
    provider: "gemini",
    modelId: GEMINI_31_LITE,
    label: "Gemini 3.1 Flash-Lite",
    inputRateEnv: "GEMINI_31_LITE_INPUT_USD_PER_MILLION",
    outputRateEnv: "GEMINI_31_LITE_OUTPUT_USD_PER_MILLION",
    defaultInputRate: 0.25,
    defaultOutputRate: 1.50
  },
  "claude-haiku-4-5": {
    provider: "claude",
    modelId: CLAUDE_HAIKU,
    label: "Claude Haiku 4.5",
    inputRateEnv: "CLAUDE_INPUT_USD_PER_MILLION",
    outputRateEnv: "CLAUDE_OUTPUT_USD_PER_MILLION",
    defaultInputRate: 1.00,
    defaultOutputRate: 5.00
  }
};

// Strict JSON Schema validated on every response from both providers.
const schema = {
  type: "object",
  properties: {
    summary: { type: "string", minLength: 1 },
    category: {
      type: "string",
      enum: [
        "AUTH_JWT",
        "TLS_CERT",
        "CORS_HEADERS",
        "ROUTING_TIMEOUT",
        "RATE_LIMIT",
        "CONFIG_JSON",
        "OTHER"
      ]
    },
    root_cause: { type: "string", minLength: 1 },
    recommended_fix: { type: "string", minLength: 1 },
    checks: { type: "array", items: { type: "string" }, minItems: 1 },
    severity: { type: "string", enum: ["LOW", "MEDIUM", "HIGH"] }
  },
  required: [
    "summary",
    "category",
    "root_cause",
    "recommended_fix",
    "checks",
    "severity"
  ],
  additionalProperties: false
};

const validate = ajv.compile(schema);

const systemPrompt = `
You are an API Gateway Engineering Assistant inside a developer toolkit.
Analyze only the supplied API gateway log, JWT, TLS certificate metadata, header snippet, or JSON payload.
Do not invent hostnames, secrets, certificates, or metrics that are not present in the input.
Return only a JSON object matching the provided schema. Do not wrap JSON in Markdown code fences.
`;

// 10-task API Gateway Engineering baseline set.
const benchmarkTasks = [
  {
    id: "T1",
    name: "JWT exp in milliseconds",
    input: "JWT decoded payload: {\"sub\":\"svc-orders\",\"iss\":\"auth.internal\",\"exp\":1735689600000}. Gateway rejected request with 401 Unauthorized: invalid_token."
  },
  {
    id: "T2",
    name: "JWT alg=none unsigned token",
    input: "Authorization: Bearer token decoded header {\"alg\":\"none\",\"typ\":\"JWT\"}, payload {\"sub\":\"admin\",\"role\":\"superuser\"}. Signature segment is empty."
  },
  {
    id: "T3",
    name: "Expired TLS intermediate cert",
    input: "TLS handshake failed on api-prod-gw: Certificate 1 CN=api.example.com valid until 2027-05-01; Certificate 2 CN=Example Intermediate CA Not After 2025-11-15 (EXPIRED)."
  },
  {
    id: "T4",
    name: "TLS issuer/subject chain mismatch",
    input: "Certificate chain check output: Cert 1 Issuer='CN=Partner Issuing CA', Cert 2 Subject='CN=Corporate Root CA'. Issuer/subject link to next certificate: MISMATCH."
  },
  {
    id: "T5",
    name: "CORS preflight missing allowed header",
    input: "Browser OPTIONS /v1/checkout returned 204, Access-Control-Allow-Origin: https://app.example.com, Access-Control-Allow-Headers: Content-Type, Authorization. Request sent X-Correlation-ID and browser blocked it."
  },
  {
    id: "T6",
    name: "Apigee 504 upstream timeout",
    input: "Apigee edge log: status=504, fault.name=GatewayTimeout, proxy.name=payments-v2, target.url=https://payments-svc:8443/charge, target.response.time=60004ms."
  },
  {
    id: "T7",
    name: "Kong 429 rate-limit burst",
    input: "Kong gateway response: HTTP/1.1 429 Too Many Requests, X-RateLimit-Limit-Minute: 120, X-RateLimit-Remaining-Minute: 0, Retry-After: 42, consumer: mobile-ios-v3."
  },
  {
    id: "T8",
    name: "Malformed JSON with trailing comma",
    input: "Gateway JSON schema validation failed on POST /v1/webhooks: {\"event\":\"invoice.paid\",\"retry\":true,}. Parser error: Unexpected token } in JSON."
  },
  {
    id: "T9",
    name: "Missing distributed tracing headers",
    input: "Downstream service trace drop: Incoming request to /v1/users had Authorization and Content-Type, but lacked X-Correlation-ID and W3C traceparent headers."
  },
  {
    id: "T10",
    name: "Healthy mTLS and JWT request",
    input: "Gateway audit log: HTTP 200 OK on GET /v1/health, mTLS client cert valid until 2027-08-10, JWT HS256 signature VALID, latency 18ms, traceparent propagated."
  }
];

function makePrompt(input, validationError = "") {
  return `${systemPrompt}

Input to analyze:
${input}

${validationError
    ? `Your previous response failed JSON/schema validation.
Validation error: ${validationError}
Fix the error and return a complete JSON object matching the schema exactly.`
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
    const error = new Error(ajv.errorsText(validate.errors, { separator: "; " }));
    error.jsonParseable = true;
    throw error;
  }

  return parsed;
}

function addUsage(total, usage) {
  total.inputTokens += Number(usage?.inputTokens || 0);
  total.outputTokens += Number(usage?.outputTokens || 0);
}

function isModelConfigured(modelKey) {
  const entry = MODELS[modelKey];
  if (!entry) return false;
  return entry.provider === "gemini" ? Boolean(gemini) : Boolean(claude);
}

async function callGemini(modelId, input, validationError, onChunk) {
  if (!gemini) {
    throw new Error("GEMINI_API_KEY is not configured in backend/.env.");
  }

  const stream = await gemini.models.generateContentStream({
    model: modelId,
    contents: makePrompt(input, validationError),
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

async function callClaude(modelId, input, validationError, onChunk) {
  if (!claude) {
    throw new Error("CLAUDE_API_KEY is not configured in backend/.env.");
  }

  const stream = claude.messages.stream({
    model: modelId,
    max_tokens: 1500,
    system: systemPrompt,
    messages: [{
      role: "user",
      content: `Input to analyze:\n${input}\n\n${validationError
        ? `Your previous response failed JSON/schema validation.\nValidation error: ${validationError}\nFix the error and return a complete JSON object matching the schema exactly.`
        : "Return a complete JSON object matching the schema exactly."}`
    }],
    tools: [{
      name: "submit_gateway_analysis",
      description: "Return the API gateway analysis using the required schema.",
      input_schema: schema
    }],
    tool_choice: {
      type: "tool",
      name: "submit_gateway_analysis"
    }
  });

  for await (const event of stream) {
    if (
      event.type === "content_block_delta" &&
      event.delta?.type === "input_json_delta"
    ) {
      const piece = event.delta.partial_json || "";
      if (piece) onChunk?.(piece);
    }
  }

  const message = await stream.finalMessage();
  const toolResult = message.content.find(item => item.type === "tool_use");

  if (!toolResult) {
    throw new Error("Claude did not return the expected structured result.");
  }

  return {
    raw: JSON.stringify(toolResult.input),
    usage: {
      inputTokens: message.usage?.input_tokens || 0,
      outputTokens: message.usage?.output_tokens || 0
    }
  };
}

function callProvider(modelKey, input, validationError, onChunk) {
  const entry = MODELS[modelKey];
  if (!entry) throw new Error(`Unsupported model: ${modelKey}`);
  if (entry.provider === "gemini") {
    return callGemini(entry.modelId, input, validationError, onChunk);
  }
  return callClaude(entry.modelId, input, validationError, onChunk);
}

/**
 * Runs model inference with JSON+schema validation and up to one retry
 * that includes the validation error message in the follow-up prompt.
 */
async function runValidatedAnalysis(modelKey, input, onEvent, options = {}) {
  let validationError = "";
  let lastJsonParseable = false;
  let attempts = 0;
  const usage = { inputTokens: 0, outputTokens: 0 };
  const startedAt = Date.now();

  for (let attempt = 1; attempt <= 2; attempt++) {
    attempts = attempt;
    const result = await callProvider(
      modelKey,
      input,
      validationError,
      piece => onEvent?.({ type: "token", attempt, text: piece })
    );

    addUsage(usage, result.usage);

    // Optional test hook so the extension UI can demonstrate validation + retry live.
    let raw = result.raw;
    if (attempt === 1 && options.simulateValidationFailure) {
      raw = '{"summary":"Simulated incomplete reply missing required fields","severity":"INVALID"}';
    }

    try {
      const analysis = parseAndValidate(raw);
      return {
        success: true,
        analysis,
        attempts,
        jsonParseable: true,
        usage,
        latencyMs: Date.now() - startedAt
      };
    } catch (error) {
      lastJsonParseable = error.jsonParseable === true;
      validationError = error.message;

      if (attempt === 1) {
        onEvent?.({
          type: "retry",
          message: `Validation failed: ${validationError}. Retrying once with error message...`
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

function getCost(modelKey, usage) {
  const entry = MODELS[modelKey];
  if (!entry) return null;

  const rawIn = process.env[entry.inputRateEnv];
  const rawOut = process.env[entry.outputRateEnv];
  const inputRate = rawIn !== undefined && rawIn !== "" ? Number(rawIn) : entry.defaultInputRate;
  const outputRate = rawOut !== undefined && rawOut !== "" ? Number(rawOut) : entry.defaultOutputRate;

  if (!Number.isFinite(inputRate) || !Number.isFinite(outputRate)) return null;

  return (
    (usage.inputTokens / 1_000_000) * inputRate +
    (usage.outputTokens / 1_000_000) * outputRate
  );
}

app.get("/health", (_req, res) => {
  const models = {};
  for (const [key, entry] of Object.entries(MODELS)) {
    models[key] = {
      label: entry.label,
      modelId: entry.modelId,
      provider: entry.provider,
      configured: isModelConfigured(key)
    };
  }
  res.json({
    status: "API Gateway Developer Toolkit AI backend running",
    models
  });
});

app.post("/analyze", async (req, res) => {
  const { input, model, simulateValidationFailure } = req.body || {};

  if (typeof input !== "string" || !input.trim() || input.length > 20000) {
    return res.status(400).json({
      error: "Input text must be between 1 and 20,000 characters."
    });
  }

  if (!MODELS[model]) {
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
    send({ type: "status", message: `Streaming from ${MODELS[model].label} (${MODELS[model].modelId})...` });

    const result = await runValidatedAnalysis(
      model,
      input,
      send,
      { simulateValidationFailure: Boolean(simulateValidationFailure) }
    );

    if (!result.success) {
      send({ type: "error", message: result.error });
      return res.end();
    }

    send({
      type: "complete",
      model,
      modelId: MODELS[model].modelId,
      label: MODELS[model].label,
      attempts: result.attempts,
      latencyMs: result.latencyMs,
      usage: result.usage,
      costUsd: getCost(model, result.usage),
      analysis: result.analysis
    });
    res.end();
  } catch (error) {
    console.error("Analysis error:", error);
    send({ type: "error", message: error.message || "Analysis failed." });
    res.end();
  }
});

app.post("/benchmark", async (req, res) => {
  const requested = Array.isArray(req.body?.models) && req.body.models.length
    ? req.body.models.filter(key => MODELS[key])
    : (isModelConfigured("claude-haiku-4-5")
      ? ["gemini-3.5-flash-lite", "claude-haiku-4-5"]
      : ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]);

  const report = {
    taskCount: benchmarkTasks.length,
    generatedAt: new Date().toISOString(),
    models: []
  };

  for (const modelKey of requested) {
    const entry = MODELS[modelKey];
    const taskResults = [];
    let successfulTasks = 0;
    let validJsonTasks = 0;
    let totalLatencyMs = 0;
    let totalInputTokens = 0;
    let totalOutputTokens = 0;
    let totalCostUsd = 0;
    let costAvailable = true;

    for (const task of benchmarkTasks) {
      const startedAt = Date.now();
      try {
        const result = await runValidatedAnalysis(modelKey, task.input);
        const latencyMs = result.latencyMs ?? (Date.now() - startedAt);
        totalLatencyMs += latencyMs;
        totalInputTokens += result.usage.inputTokens;
        totalOutputTokens += result.usage.outputTokens;

        if (result.success) successfulTasks++;
        if (result.jsonParseable) validJsonTasks++;

        const cost = getCost(modelKey, result.usage);
        if (cost === null) costAvailable = false;
        else totalCostUsd += cost;

        taskResults.push({
          id: task.id,
          name: task.name,
          success: result.success,
          validJson: result.jsonParseable,
          attempts: result.attempts,
          latencyMs,
          error: result.success ? null : result.error
        });
      } catch (error) {
        totalLatencyMs += Date.now() - startedAt;
        costAvailable = false;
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

    report.models.push({
      key: modelKey,
      label: entry.label,
      modelId: entry.modelId,
      configured: isModelConfigured(modelKey),
      successfulTasks,
      successRate: Number(((successfulTasks / benchmarkTasks.length) * 100).toFixed(1)),
      validJsonTasks,
      validJsonRate: Number(((validJsonTasks / benchmarkTasks.length) * 100).toFixed(1)),
      averageLatencyMs: Math.round(totalLatencyMs / benchmarkTasks.length),
      totalInputTokens,
      totalOutputTokens,
      totalCostUsd: costAvailable ? Number(totalCostUsd.toFixed(8)) : null,
      tasks: taskResults
    });
  }

  res.json(report);
});

const port = Number(process.env.PORT) || 3001;
app.listen(port, () => {
  console.log(`API Gateway Toolkit AI backend listening on port ${port}`);
  for (const [key, entry] of Object.entries(MODELS)) {
    console.log(`- ${key} (${entry.modelId}): ${isModelConfigured(key) ? "configured" : "not configured"}`);
  }
});
