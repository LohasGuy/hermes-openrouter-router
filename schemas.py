"""Tool schemas for openrouter-router."""

COMPARE = {
    "name": "openrouter_compare",
    "description": (
        "Compare all OpenRouter providers for a given model. Returns price per 1M tokens, "
        "uptime, p50 latency and p50 throughput, ranked by stability > price > speed. "
        "Eligible providers need status 0, 30-minute uptime >= 99%, tool support, and a "
        "known p50 latency of at most 3000 ms (unknown latency stays eligible). "
        "Use when the user asks which OpenRouter provider is cheapest/fastest/most stable "
        "for a model."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "model": {
                "type": "string",
                "description": "OpenRouter model id, e.g. deepseek/deepseek-v4.1-flash-1017",
            },
            "refresh": {
                "type": "boolean",
                "description": "Bypass the 10-minute cache and re-fetch.",
                "default": False,
            },
        },
        "required": ["model"],
    },
}

APPLY = {
    "name": "openrouter_apply",
    "description": (
        "Hard-lock an OpenRouter model to one provider by writing "
        "provider_routing.models.<model>.only in ~/.hermes/config.yaml. "
        "Takes effect on the next request. Use only after openrouter_compare."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "model": {"type": "string", "description": "OpenRouter model id"},
            "provider": {
                "type": "string",
                "description": "Provider slug from openrouter_compare, e.g. wafer",
            },
            "manual": {
                "type": "boolean",
                "description": "Mark as a manual choice so later switches keep it.",
                "default": True,
            },
        },
        "required": ["model", "provider"],
    },
}
