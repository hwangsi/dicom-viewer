"""Token and cost accounting (no Qt)."""
import json
import math
from datetime import datetime

# USD per million tokens.  Override or extend in settings.json:
#   "ai_pricing": {"krw_per_usd": 1400, "as_of": "2026-12-24",
#                  "models": {"claude-opus-5-6": {"input": 4, "cached": 0.2, "output": 20}}}
DEFAULT_PRICING = {
    "as_of": "2026-12-24",
    "krw_per_usd": 1400,
    "models": {
        "claude-opus-5-6": {"input": 4.00, "cached": 0.20, "output": 20.00},
        "gpt-6.3-astra": {"input": 8.00, "cached": 0.40, "output": 40.00},
        "gpt-6.2-sol": {"input": 2.00, "cached": 0.10, "output": 10.00},
        "gpt-6.1-terra": {"input": 1.00, "cached": 0.05, "output": 5.00},
        "gpt-5.4-mini": {"input": 0.75, "cached": 0.075, "output": 4.50},
    },
}
TEXT_TOKENS = 1500      # budget assumption for instructions + schema
OUTPUT_TOKENS = 3000    # budget assumption for thinking + a typical answer


def load_pricing(settings):
    out = {**DEFAULT_PRICING, "models": dict(DEFAULT_PRICING["models"])}
    user = settings.get("ai_pricing") if isinstance(settings, dict) else None
    if isinstance(user, dict):
        for key in ("as_of", "krw_per_usd"):
            if key in user:
                out[key] = user[key]
        if isinstance(user.get("models"), dict):
            out["models"].update(user["models"])
    return out


def image_tokens(provider, width, height):
    """CT matrices stay under both services' size limits, so nothing is resized."""
    if provider == "openai":            # 32 px patches x 1.2
        return math.ceil(math.ceil(width / 32) * math.ceil(height / 32) * 1.2)
    return math.ceil(width / 28) * math.ceil(height / 28)       # Claude


def cost_usd(pricing, model, input_tokens, output_tokens, cached=0):
    """None when the model has no known price or usage was not reported."""
    try:
        p = pricing["models"][model]
        cached = min(cached or 0, input_tokens)
        return ((input_tokens - cached) * p["input"]
                + cached * p.get("cached", p["input"])
                + output_tokens * p["output"]) / 1e6
    except (KeyError, TypeError):
        return None


def estimate(pricing, provider, model, n_images, width, height, max_output):
    """(input tokens, expected cost, worst-case cost for one attempt)."""
    tokens = TEXT_TOKENS + n_images * image_tokens(provider, width, height)
    return (tokens, cost_usd(pricing, model, tokens, OUTPUT_TOKENS),
            cost_usd(pricing, model, tokens, max_output))


def normalize_usage(usage):
    """Messages API usage -> flat dict.  Thinking tokens are already part of
    output_tokens and are kept for information only."""
    def count(name, obj=usage):
        value = getattr(obj, name, None)
        return value if isinstance(value, int) else None
    if count("input_tokens") is None or count("output_tokens") is None:
        return None
    cached = count("cache_read_input_tokens") or 0
    written = count("cache_creation_input_tokens") or 0
    return {
        "input": count("input_tokens") + cached + written,
        "output": count("output_tokens"),
        "cached": cached,
        "reasoning": count("thinking_tokens",
                           getattr(usage, "output_tokens_details", None)) or 0,
    }


def normalize_openai_usage(usage):
    """Same flat dict from a Responses (input_tokens) or Chat Completions
    (prompt_tokens) usage object.  Cached and reasoning tokens are parts of the
    input and output counts."""
    if not isinstance(usage, dict):
        return None

    def count(*names):
        value = next((usage[n] for n in names if n in usage), None)
        return value if isinstance(value, int) else None

    def detail(name, *parents):
        for parent in parents:
            value = (usage.get(parent) or {}).get(name)
            if isinstance(value, int):
                return value
        return 0
    n_in, n_out = count("input_tokens", "prompt_tokens"), count("output_tokens",
                                                                "completion_tokens")
    if n_in is None or n_out is None:
        return None
    return {
        "input": n_in, "output": n_out,
        "cached": detail("cached_tokens", "input_tokens_details", "prompt_tokens_details"),
        "reasoning": detail("reasoning_tokens", "output_tokens_details",
                            "completion_tokens_details"),
    }


def make_record(request, provider, status, usage, pricing, elapsed, retries, partial=False,
                free=False):
    """One log line.  No patient data, file names or answer text."""
    if free:
        cost = 0.0
    else:
        cost = cost_usd(pricing, request.model, usage["input"], usage["output"],
                        usage["cached"]) if usage else None
    return {
        "time": datetime.now().isoformat(timespec="seconds"),
        "request_id": request.request_id,
        "provider": provider,
        "model": request.model,
        "model_name": request.model_name or request.model,
        "status": status,
        "images": len(request.images),
        "usage": usage,
        "usage_partial": partial,
        "cost_usd": cost,
        "price_as_of": pricing.get("as_of"),
        "elapsed_s": round(elapsed, 2),
        "retries": retries,
    }


def append_record(path, record):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False
