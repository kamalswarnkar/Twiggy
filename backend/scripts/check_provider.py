"""Optional, explicit live smoke test. No user, dataset or order data is sent."""
import json

import httpx

from app.config import Settings


def main():
    settings = Settings()
    key = settings.llm_api_key or settings.openrouter_api_key
    if not key or settings.llm_provider != "openrouter":
        raise SystemExit("Set LLM_PROVIDER=openrouter and LLM_API_KEY or OPENROUTER_API_KEY")
    if not settings.llm_model.endswith(":free"):
        raise SystemExit("Smoke check restricted to :free models")
    tool = {
        "name": "probe",
        "description": "Return a test number.",
        "parameters": {
            "type": "object", "properties": {"number": {"type": "integer"}},
            "required": ["number"],
        },
    }
    response = httpx.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {key.get_secret_value()}"},
        json={
            "model": settings.llm_model,
            "messages": [{"role": "user", "content": "Call probe with number 7."}],
            "tools": [{"type": "function", "function": tool}],
            "max_tokens": 512,
        },
        timeout=40,
    )
    response.raise_for_status()
    calls = response.json()["choices"][0]["message"].get("tool_calls") or []
    if len(calls) != 1 or not calls[0].get("id"):
        raise SystemExit("Expected one tool call with ID")
    fn = calls[0]["function"]
    if fn["name"] != "probe" or json.loads(fn["arguments"]) != {"number": 7}:
        raise SystemExit("Unexpected tool or arguments")
    print(settings.llm_model, "returned the expected tool call")


if __name__ == "__main__":
    main()
