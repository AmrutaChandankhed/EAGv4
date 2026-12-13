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

const GEMINI_MODEL = process.env.GEMINI_MODEL || "gemini-3.5-flash-lite";
const CLAUDE_MODEL = process.env.CLAUDE_MODEL || "claude-haiku-4-5";

const gemini = process.env.GEMINI_API_KEY
  ? new GoogleGenAI({ apiKey: process.env.GEMINI_API_KEY })
  : null;

const claude = process.env.CLAUDE_API_KEY
  ? new Anthropic({ apiKey: process.env.CLAUDE_API_KEY })
  : null;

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

async function callClaude(agreement, validationError, onChunk) {
  if (!claude) {
    throw new Error("CLAUDE_API_KEY is not configured in backend/.env.");
  }

  const stream = claude.messages.stream({
    model: CLAUDE_MODEL,
    max_tokens: 2000,
    system: systemPrompt,
    messages: [{
      role: "user",
      content: makePrompt(agreement, validationError)
    }],
    tools: [{
      name: "submit_agreement_analysis",
      description: "Return the agreement analysis using the required schema.",
      input_schema: schema
    }],
    tool_choice: {
      type: "tool",
      name: "submit_agreement_analysis"
    }
  });

  let partialJson = "";

  for await (const event of stream) {
    if (
      event.type === "content_block_delta" &&
      event.delta?.type === "input_json_delta"
    ) {
      const piece = event.delta.partial_json || "";
      partialJson += piece;
      if (piece) onChunk?.(piece);
    }
  }

  const message = await stream.finalMessage();
  const toolResult = message.content.find(item => item.type === "tool_use");

  if (!toolResult) {
    throw new Error("Claude did not return the expected structured result.");
  }

  // The completed tool input is authoritative; partial JSON is used for live display.
  return {
    raw: JSON.stringify(toolResult.input),
    usage: {
      inputTokens: message.usage?.input_tokens || 0,
      outputTokens: message.usage?.output_tokens || 0
    }
  };
}

function callProvider(model, agreement, validationError, onChunk) {
  if (model === "gemini") {
    return callGemini(agreement, validationError, onChunk);
  }
  if (model === "claude") {
    return callClaude(agreement, validationError, onChunk);
  }
  throw new Error("Unsupported model.");
}

async function runValidatedAnalysis(model, agreement, onEvent) {
  let validationError = "";
  let lastJsonParseable = false;
  let attempts = 0;
  const usage = { inputTokens: 0, outputTokens: 0 };
  const startedAt = Date.now();

  for (let attempt = 1; attempt <= 2; attempt++) {
    attempts = attempt;
    let raw = "";

    try {
      const result = await callProvider(
        model,
        agreement,
        validationError,
        piece => {
          raw += piece;
          onEvent?.({ type: "token", attempt, text: piece });
        }
      );

      addUsage(usage, result.usage);

      // Claude's completed tool input is returned as JSON; Gemini returns JSON text.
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
  const prefix = model === "gemini" ? "GEMINI" : "CLAUDE";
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
  return model === "gemini" ? GEMINI_MODEL : CLAUDE_MODEL;
}

app.get("/health", (_req, res) => {
  res.json({
    status: "FinePrint Detective backend running",
    models: {
      gemini: { configured: Boolean(gemini), model: GEMINI_MODEL },
      claude: { configured: Boolean(claude), model: CLAUDE_MODEL }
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

  if (!["gemini", "claude"].includes(model)) {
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
      modelId: modelName(model),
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

app.post("/benchmark", async (req, res) => {
  const requestedModels = ["gemini", "claude"];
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

    for (const task of benchmarkTasks) {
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
      configured: model === "gemini" ? Boolean(gemini) : Boolean(claude),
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

  res.json(report);
});

const port = Number(process.env.PORT) || 3000;
app.listen(port, () => {
  console.log(`FinePrint Detective backend running on port ${port}`);
  console.log(`Gemini model: ${GEMINI_MODEL} (${gemini ? "configured" : "not configured"})`);
  console.log(`Claude model: ${CLAUDE_MODEL} (${claude ? "configured" : "not configured"})`);
});
