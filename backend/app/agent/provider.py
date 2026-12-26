"""OpenRouter adapter. Only validated function calls may drive the shopping loop."""
import json

import httpx


class Failure(Exception):
    def __init__(self, code, message, details=None):
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(message)


class OpenRouter:
    def __init__(self, settings):
        self.settings = settings

    async def choose(self, messages, tool, usage):
        key = self.settings.llm_api_key or self.settings.openrouter_api_key
        if self.settings.llm_provider == "ollama" and self.settings.llm_model == "llama3.2:3b":
            # Explicit local mode. Never forward a real provider key or fall back to the cloud.
            url, headers = "http://127.0.0.1:11434/v1/chat/completions", {}
        elif self.settings.llm_provider == "openrouter" and key:
            url = "https://openrouter.ai/api/v1/chat/completions"
            headers = {"Authorization": "Bearer " + key.get_secret_value()}
        else:
            raise Failure("NO_PROVIDER", "The tool-calling provider is not configured.")
        payload = {
            "model": self.settings.llm_model, "messages": messages,
            "tools": [tool], "tool_choice": "required",
            "stream": True, "stream_options": {"include_usage": True},
            "max_tokens": 1024, "temperature": 0,
        }
        try:
            async with httpx.AsyncClient(timeout=35, trust_env=False) as client:
                async with client.stream(
                    "POST", url, headers=headers, json=payload,
                ) as response:
                    if response.status_code == 429:
                        raise Failure("RATE_LIMITED", "The model is busy. Please try again later.")
                    response.raise_for_status()
                    return await read_call(response, tool["function"]["name"], usage)
        except httpx.HTTPError:
            raise Failure("PROVIDER_UNAVAILABLE", "The model is unavailable. Please try again.") from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise Failure("BAD_TOOL_CALL", "I could not verify the model's choice. Please rephrase.") from None


async def read_call(response, expected, usage):
    # Assemble real streamed arguments. Never expose model reasoning or unverified claims.
    call_id = name = args = ""
    finished = False
    counts = None
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if raw == "[DONE]":
            break
        chunk = json.loads(raw)
        if chunk.get("error"):
            raise Failure("PROVIDER_UNAVAILABLE", "Model request failed. Please try again.")
        if chunk.get("usage"):
            counts = {k: chunk["usage"].get(k) for k in ("prompt_tokens", "completion_tokens")}
        for choice in chunk.get("choices", []):
            if choice.get("finish_reason") in ("tool_calls", "stop"):
                finished = True
            for part in choice.get("delta", {}).get("tool_calls") or []:
                if part.get("index", 0) != 0:
                    raise ValueError("Multiple calls")
                call_id = part.get("id") or call_id
                function = part.get("function", {})
                name += function.get("name") or ""
                args += function.get("arguments") or ""
    usage.append(counts)
    if not finished or not call_id or name != expected or len(args) > 4096:
        raise ValueError("Unexpected tool response")
    parsed = json.loads(args)
    if not isinstance(parsed, dict):
        raise ValueError("Expected object")
    return call_id, parsed
