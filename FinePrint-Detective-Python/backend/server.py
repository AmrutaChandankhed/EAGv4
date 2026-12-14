"""FinePrint Detective backend (Python version).

Same behaviour and endpoints as the Node.js backend in ../../FinePrint-Detective/backend,
so the existing Chrome extension works with it unchanged:

  GET  /health     which models are configured
  POST /analyze    Server-Sent Events: status, streamed tokens, retry notices, validated result
  POST /benchmark  runs 10 fixed tasks on both models and writes ../benchmark-results.md
"""

import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from google import genai
from google.genai import types
from jsonschema import Draft7Validator

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

app = FastAPI(title="FinePrint Detective (Python)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or ""

# Comma-separated list, tried in order: if a model is busy or no longer free,
# the next one is used (at most 3, to save the free daily request limit).
OPENROUTER_MODELS = [
    m.strip()
    for m in (
        os.getenv("OPENROUTER_MODEL")
        or "nvidia/nemotron-3.5-super-vl:free,google/gemma-4-31b-it:free,z-ai/glm-5.3:free"
    ).split(",")
    if m.strip()
][:3]
OPENROUTER_MODEL = ", ".join(OPENROUTER_MODELS)
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY") or ""

gemini = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
openrouter = bool(OPENROUTER_API_KEY)

# Both providers are asked to produce this same JSON structure.
SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "cancellation_policy": {"type": "string"},
        "automatic_renewal": {"type": "string"},
        "additional_charges": {"type": "string"},
        "risks": {"type": "array", "items": {"type": "string"}},
        "severity": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
    },
    "required": [
        "summary",
        "cancellation_policy",
        "automatic_renewal",
        "additional_charges",
        "risks",
        "severity",
    ],
    "additionalProperties": False,
}

validator = Draft7Validator(SCHEMA)

SYSTEM_PROMPT = """
You are FinePrint Detective, an agreement analysis assistant.
Analyze only the supplied agreement text. Do not invent fees, dates,
obligations, or conditions. If something is absent, say
"Not specified in the provided text". Distinguish explicitly stated
terms from possible risks. Return only a JSON object matching the
provided schema. Do not wrap the JSON in Markdown code fences.
"""

BENCHMARK_TASKS = [
    {"id": "T1", "name": "Pre-existing condition exclusion",
     "agreement": "The insurer excludes all claims related to pre-existing conditions, whether disclosed or undisclosed, and may reject such claims at its sole discretion."},
    {"id": "T2", "name": "Unilateral cancellation",
     "agreement": "The provider may terminate this agreement at any time without prior notice or providing a reason."},
    {"id": "T3", "name": "Automatic renewal",
     "agreement": "This subscription renews automatically every 12 months. The customer may cancel by giving 30 days written notice before the renewal date."},
    {"id": "T4", "name": "Additional charges",
     "agreement": "A service fee, processing fee and applicable taxes may be added to the displayed price. The amounts of these fees are not stated in this agreement."},
    {"id": "T5", "name": "Broad liability exclusion",
     "agreement": "The provider shall not be liable for any direct, indirect, incidental, special or consequential loss arising from use of the service, regardless of cause."},
    {"id": "T6", "name": "Claim settlement period",
     "agreement": "Eligible claims will be processed by the insurer. This agreement does not specify a timeframe for claim processing or payment."},
    {"id": "T7", "name": "Customer data sharing",
     "agreement": "The company may share customer information with affiliates and selected third parties for business purposes. The agreement does not identify those parties or explain how long information is retained."},
    {"id": "T8", "name": "Unilateral price increase",
     "agreement": "The provider may increase subscription fees at any time. The customer will be charged the revised amount on the next billing date."},
    {"id": "T9", "name": "Ambiguous coverage wording",
     "agreement": "Coverage may be provided for eligible events subject to applicable conditions and the insurer's assessment. The specific eligible events and conditions are not listed in this clause."},
    {"id": "T10", "name": "Clear renewal and cancellation terms",
     "agreement": "The subscription costs 500 rupees per month including taxes. It renews monthly. The customer can cancel at any time from account settings, and cancellation takes effect at the end of the current paid month. No cancellation fee applies."},
]


class AnalysisError(Exception):
    """Raised for provider/network problems (not JSON/schema problems)."""

    def __init__(self, message, status=None, can_fallback=False):
        super().__init__(message)
        self.status = status
        self.can_fallback = can_fallback


class ValidationFailure(Exception):
    def __init__(self, message, json_parseable):
        super().__init__(message)
        self.json_parseable = json_parseable


def make_prompt(agreement, validation_error=""):
    if validation_error:
        instruction = (
            f"Your previous response failed validation. Validation error: {validation_error}\n"
            "Correct the response. Return a complete JSON object matching the schema exactly."
        )
    else:
        instruction = "Return a complete JSON object matching the schema exactly."
    return f"{SYSTEM_PROMPT}\n\nAgreement to analyze:\n{agreement}\n\n{instruction}"


def parse_and_validate(raw):
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        raise ValidationFailure("The model response was not valid JSON.", json_parseable=False)

    errors = sorted(validator.iter_errors(parsed), key=lambda e: list(e.path))
    if errors:
        message = "; ".join(
            f"{'/'.join(str(p) for p in e.path) or 'data'}: {e.message}" for e in errors
        )
        raise ValidationFailure(message, json_parseable=True)
    return parsed


def strip_code_fences(text):
    # Free models may wrap JSON in Markdown fences despite instructions; strip them.
    match = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", text.strip(), re.IGNORECASE)
    return match.group(1) if match else text.strip()


# ---------------------------------------------------------------- Gemini

async def call_gemini(agreement, validation_error, on_chunk):
    if not gemini:
        raise AnalysisError("GEMINI_API_KEY is not configured in backend/.env.")

    stream = await gemini.aio.models.generate_content_stream(
        model=GEMINI_MODEL,
        contents=make_prompt(agreement, validation_error),
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=SCHEMA,
        ),
    )

    raw = ""
    usage = None
    async for chunk in stream:
        piece = chunk.text or ""
        if piece:
            raw += piece
            on_chunk(piece)
        if chunk.usage_metadata:
            usage = chunk.usage_metadata

    return {
        "raw": raw,
        "model_used": GEMINI_MODEL,
        "usage": {
            "input_tokens": (usage.prompt_token_count or 0) if usage else 0,
            "output_tokens": ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0,
        },
    }


# ---------------------------------------------------------------- OpenRouter

# Errors worth trying the next model for: busy (429), no longer free / not found (404),
# or provider temporarily down (502/503).
OPENROUTER_FALLBACK_STATUSES = {404, 429, 502, 503}


async def call_openrouter_model(model_id, agreement, validation_error, on_chunk):
    body = {
        "model": model_id,
        "max_tokens": 2000,
        "temperature": 0.2,
        "stream": True,
        "messages": [
            {"role": "system", "content": f"{SYSTEM_PROMPT}\nJSON schema:\n{json.dumps(SCHEMA)}"},
            {"role": "user", "content": make_prompt(agreement, validation_error)},
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "X-Title": "FinePrint Detective",
    }

    raw = ""
    usage = None
    model_used = model_id

    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
        async with client.stream(
            "POST", "https://openrouter.ai/api/v1/chat/completions", json=body, headers=headers
        ) as response:
            if response.status_code >= 400:
                text = (await response.aread()).decode("utf-8", "replace")
                raise AnalysisError(
                    f"OpenRouter API error {response.status_code} ({model_id}): {text[:300]}",
                    status=response.status_code,
                    can_fallback=response.status_code in OPENROUTER_FALLBACK_STATUSES,
                )

            # Server-Sent Events: "data: {...}" lines, ending with "data: [DONE]".
            # Lines starting with ":" are keep-alive comments and are skipped.
            async for line in response.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    continue

                chunk = json.loads(data)
                if chunk.get("error"):
                    raise AnalysisError(
                        f"OpenRouter error ({model_id}): {chunk['error'].get('message', 'unknown')}",
                        # Only switch models if nothing has been streamed to the popup yet.
                        can_fallback=raw == "",
                    )
                choices = chunk.get("choices") or [{}]
                piece = (choices[0].get("delta") or {}).get("content") or ""
                if piece:
                    raw += piece
                    on_chunk(piece)
                if chunk.get("usage"):
                    usage = chunk["usage"]
                if chunk.get("model"):
                    model_used = chunk["model"]

    return {
        "raw": strip_code_fences(raw),
        "model_used": model_used,
        "usage": {
            "input_tokens": (usage or {}).get("prompt_tokens", 0),
            "output_tokens": (usage or {}).get("completion_tokens", 0),
        },
    }


async def call_openrouter(agreement, validation_error, on_chunk):
    """Try each configured model in order; move on when one is busy or no longer free."""
    if not openrouter:
        raise AnalysisError("OPENROUTER_API_KEY is not configured in backend/.env.")

    failures = []
    for model_id in OPENROUTER_MODELS:
        try:
            return await call_openrouter_model(model_id, agreement, validation_error, on_chunk)
        except AnalysisError as error:
            if not error.can_fallback:
                raise
            print(f"OpenRouter: {model_id} unavailable, trying next model.")
            failures.append(str(error))

    raise AnalysisError(
        "All OpenRouter models are busy or unavailable. Try again in a minute.\n" + "\n".join(failures),
        status=429,
    )


async def call_provider(model, agreement, validation_error, on_chunk):
    if model == "gemini":
        return await call_gemini(agreement, validation_error, on_chunk)
    if model == "openrouter":
        return await call_openrouter(agreement, validation_error, on_chunk)
    raise AnalysisError("Unsupported model.")


# ---------------------------------------------------------------- Retries

# Temporary provider problems (overloaded, network drop, stream cut off) are not
# JSON/schema failures. They get one extra try after a short wait; this is
# separate from the single validation retry.
PROVIDER_RETRY_DELAY_S = 2
TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
TRANSIENT_PATTERN = re.compile(
    r"fetch failed|ECONNRESET|ETIMEDOUT|timed out|connection|Incomplete JSON|high demand|"
    r"UNAVAILABLE|overloaded|busy or unavailable|\b50[0234]\b|\b429\b",
    re.IGNORECASE,
)


def is_transient_provider_error(error):
    if isinstance(error, httpx.TransportError):  # network drop, timeout, broken stream
        return True
    status = getattr(error, "status", None) or getattr(error, "code", None)
    if isinstance(status, int) and status in TRANSIENT_STATUSES:
        return True
    return bool(TRANSIENT_PATTERN.search(str(error)))


async def call_provider_with_retry(model, agreement, validation_error, on_chunk, on_event):
    try:
        return await call_provider(model, agreement, validation_error, on_chunk)
    except ValidationFailure:
        raise
    except Exception as error:
        if not is_transient_provider_error(error):
            raise
        print(f"{model}: temporary provider error, retrying in {PROVIDER_RETRY_DELAY_S}s: {str(error)[:120]}")
        on_event({
            "type": "retry",
            "message": f"The model service had a temporary problem. Trying again in {PROVIDER_RETRY_DELAY_S} seconds...",
        })
        await asyncio.sleep(PROVIDER_RETRY_DELAY_S)
        return await call_provider(model, agreement, validation_error, on_chunk)


async def run_validated_analysis(model, agreement, on_event=None):
    """Call the model, validate the JSON, and retry once with the validation error."""
    on_event = on_event or (lambda _event: None)
    validation_error = ""
    last_json_parseable = False
    attempts = 0
    model_used = ""
    usage = {"input_tokens": 0, "output_tokens": 0}
    started_at = time.perf_counter()

    def elapsed_ms():
        return round((time.perf_counter() - started_at) * 1000)

    for attempt in (1, 2):
        attempts = attempt

        def on_chunk(piece, attempt=attempt):
            on_event({"type": "token", "attempt": attempt, "text": piece})

        # Provider/network errors propagate: they are not schema errors.
        result = await call_provider_with_retry(model, agreement, validation_error, on_chunk, on_event)

        usage["input_tokens"] += int(result["usage"].get("input_tokens") or 0)
        usage["output_tokens"] += int(result["usage"].get("output_tokens") or 0)
        model_used = result.get("model_used") or model_used

        raw = result["raw"]
        if attempt == 1 and "[TEST_RETRY]" in agreement:
            raw = '{"summary":"Forced incomplete reply missing required fields"}'

        try:
            analysis = parse_and_validate(raw)
            return {
                "success": True,
                "analysis": analysis,
                "attempts": attempts,
                "json_parseable": True,
                "usage": usage,
                "model_used": model_used,
                "latency_ms": elapsed_ms(),
            }
        except ValidationFailure as error:
            last_json_parseable = error.json_parseable
            validation_error = str(error)
            if attempt == 1:
                on_event({
                    "type": "retry",
                    "message": f"Response validation failed: {validation_error}. Retrying once...",
                })

    return {
        "success": False,
        "error": f"JSON/schema validation failed after one retry: {validation_error}",
        "attempts": attempts,
        "json_parseable": last_json_parseable,
        "usage": usage,
        "model_used": model_used,
        "latency_ms": elapsed_ms(),
    }


# ---------------------------------------------------------------- Helpers

def percent(part, whole):
    # 90.0 -> 90 and 66.67 -> 66.7, matching the Node version's output.
    value = round(part / whole * 100, 1)
    return int(value) if value.is_integer() else value


def get_cost(model, usage):
    prefix = "GEMINI" if model == "gemini" else "OPENROUTER"
    input_rate = os.getenv(f"{prefix}_INPUT_USD_PER_MILLION")
    output_rate = os.getenv(f"{prefix}_OUTPUT_USD_PER_MILLION")

    # Leave cost unavailable until the user configures current provider pricing.
    if not input_rate or not output_rate:
        return None
    try:
        input_rate, output_rate = float(input_rate), float(output_rate)
    except ValueError:
        return None

    return (usage["input_tokens"] / 1_000_000) * input_rate + (usage["output_tokens"] / 1_000_000) * output_rate


def model_name(model):
    return GEMINI_MODEL if model == "gemini" else OPENROUTER_MODEL


def is_configured(model):
    return bool(gemini) if model == "gemini" else openrouter


# ---------------------------------------------------------------- Endpoints

@app.get("/health")
async def health():
    return {
        "status": "FinePrint Detective backend running (Python)",
        "models": {
            "gemini": {"configured": bool(gemini), "model": GEMINI_MODEL},
            "openrouter": {"configured": openrouter, "model": OPENROUTER_MODEL},
        },
    }


@app.post("/analyze")
async def analyze(request: Request):
    """Server-Sent Events: progressive response tokens, retry status, then validated result."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    agreement = body.get("agreement") if isinstance(body, dict) else None
    model = body.get("model") if isinstance(body, dict) else None

    if not isinstance(agreement, str) or not agreement.strip() or len(agreement) > 20000:
        return JSONResponse(
            status_code=400,
            content={"error": "Agreement text must be between 1 and 20,000 characters."},
        )
    if model not in ("gemini", "openrouter"):
        return JSONResponse(status_code=400, content={"error": "Unsupported model."})

    queue = asyncio.Queue()
    done = object()

    async def worker():
        try:
            queue.put_nowait({"type": "status", "message": f"Connecting to {model_name(model)}..."})
            result = await run_validated_analysis(model, agreement, queue.put_nowait)
            if not result["success"]:
                queue.put_nowait({"type": "error", "message": result["error"]})
            else:
                queue.put_nowait({
                    "type": "complete",
                    "model": model,
                    # For OpenRouter, show the model that actually answered (after any fallback).
                    "modelId": result.get("model_used") or model_name(model),
                    "attempts": result["attempts"],
                    "latencyMs": result["latency_ms"],
                    "analysis": result["analysis"],
                })
        except Exception as error:
            print("Analysis error:", repr(error))
            queue.put_nowait({"type": "error", "message": str(error) or "Analysis failed."})
        finally:
            queue.put_nowait(done)

    async def event_stream():
        task = asyncio.create_task(worker())
        try:
            while True:
                event = await queue.get()
                if event is done:
                    break
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            if not task.done():
                task.cancel()  # the popup was closed mid-stream

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


# Benchmark results are written next to this folder (repository) so they can be committed.
RESULTS_FILE = BASE_DIR.parent / "benchmark-results.md"

# Pause between OpenRouter tasks to stay under the free limit (~20 requests/minute).
OPENROUTER_TASK_DELAY_S = 3


def format_cost_cell(m):
    if m["totalCostUsd"] is not None:
        return f"${m['totalCostUsd']:.6f}"
    return "Unavailable (API error)" if m["costStatus"] == "No successful API calls" else "Rates not configured"


def escape_cell(text):
    return re.sub(r"\s+", " ", str(text if text is not None else "")).replace("|", "\\|").strip()


def build_results_markdown(report):
    keys = list(report["models"].keys())
    models = [report["models"][k] for k in keys]
    labels = ["Gemini" if k == "gemini" else "OpenRouter (free)" for k in keys]
    n = report["taskCount"]

    def row(cells):
        return "| " + " | ".join(str(c) for c in cells) + " |"

    lines = [
        "# FinePrint Detective (Python backend): Benchmark Results",
        "",
        f"Generated: {report['generatedAt']}  ",
        f"Tasks per model: {n}",
        "",
        "## Summary",
        "",
        row(["Metric", *labels]),
        row(["---", *["---" for _ in labels]]),
        row(["Model", *[f"`{m['modelId']}`" for m in models]]),
        row(["Success (passed schema)", *[f"{m['successfulTasks']}/{n} ({m['successRate']}%)" for m in models]]),
        row(["Valid-JSON rate", *[f"{m['validJsonRate']}%" for m in models]]),
        row(["Average latency", *[f"{m['averageLatencyMs'] / 1000:.2f} s" for m in models]]),
        row(["Total cost", *[format_cost_cell(m) for m in models]]),
        "",
        "- **Success**: the reply passed JSON-schema validation (after at most one retry that includes the validation error).",
        "- **Valid-JSON rate**: the final reply was parseable JSON, even if it did not satisfy the schema.",
        "- **Latency**: wall-clock time per task, including a retry if one was needed.",
        "- **Cost**: tokens × the per-million-token rates in `backend/.env`. OpenRouter `:free` models cost $0.",
        "",
    ]

    for key, label in zip(keys, labels):
        lines += [f"## {label}: per-task results", ""]
        lines.append(row(["Task", "Name", "Result", "Valid JSON", "Attempts", "Latency", "Model used", "Error"]))
        lines.append(row(["---"] * 8))
        for t in report["models"][key]["tasks"]:
            lines.append(row([
                t["id"],
                escape_cell(t["name"]),
                "PASS" if t["success"] else "FAIL",
                "yes" if t["validJson"] else "no",
                t["attempts"],
                f"{t['latencyMs'] / 1000:.2f} s",
                escape_cell(t.get("modelUsed") or report["models"][key]["modelId"]),
                escape_cell((t["error"] or "")[:160]),
            ]))
        lines.append("")

    return "\n".join(lines)


@app.post("/benchmark")
async def benchmark():
    report = {
        "taskCount": len(BENCHMARK_TASKS),
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "models": {},
    }

    for model in ("gemini", "openrouter"):
        task_results = []
        successful = valid_json = 0
        total_latency_ms = 0
        total_cost = 0.0
        cost_available = True
        costed_tasks = 0

        for index, task in enumerate(BENCHMARK_TASKS):
            if model == "openrouter" and index > 0:
                await asyncio.sleep(OPENROUTER_TASK_DELAY_S)
            started_at = time.perf_counter()
            try:
                result = await run_validated_analysis(model, task["agreement"])
                latency_ms = result["latency_ms"]
                total_latency_ms += latency_ms
                successful += result["success"]
                valid_json += result["json_parseable"]

                cost = get_cost(model, result["usage"])
                if cost is None:
                    cost_available = False
                else:
                    total_cost += cost
                    costed_tasks += 1

                task_results.append({
                    "id": task["id"],
                    "name": task["name"],
                    "success": result["success"],
                    "validJson": result["json_parseable"],
                    "attempts": result["attempts"],
                    "latencyMs": latency_ms,
                    "modelUsed": result.get("model_used") or None,
                    "error": None if result["success"] else result["error"],
                })
            except Exception as error:
                latency_ms = round((time.perf_counter() - started_at) * 1000)
                total_latency_ms += latency_ms
                task_results.append({
                    "id": task["id"],
                    "name": task["name"],
                    "success": False,
                    "validJson": False,
                    "attempts": 0,
                    "latencyMs": latency_ms,
                    "modelUsed": None,
                    "error": str(error),
                })

        n = len(BENCHMARK_TASKS)
        report["models"][model] = {
            "modelId": model_name(model),
            "configured": is_configured(model),
            "successfulTasks": successful,
            "successRate": percent(successful, n),
            "validJsonTasks": valid_json,
            "validJsonRate": percent(valid_json, n),
            "averageLatencyMs": round(total_latency_ms / n),
            "totalCostUsd": round(total_cost, 8) if cost_available and costed_tasks > 0 else None,
            "costStatus": "Configure rates" if not cost_available
            else "No successful API calls" if costed_tasks == 0
            else "Available",
            "tasks": task_results,
        }

    try:
        RESULTS_FILE.write_text(build_results_markdown(report), encoding="utf-8")
        report["savedTo"] = "benchmark-results.md"
        print(f"Benchmark results saved to {RESULTS_FILE}")
    except OSError as error:
        print("Could not save benchmark results:", error)
        report["saveError"] = str(error)

    return report


if __name__ == "__main__":
    port = int(os.getenv("PORT") or 3000)
    print(f"FinePrint Detective (Python) backend running on port {port}")
    print(f"Gemini model: {GEMINI_MODEL} ({'configured' if gemini else 'not configured'})")
    print(f"OpenRouter model: {OPENROUTER_MODEL} ({'configured' if openrouter else 'not configured'})")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
