"""OpenRouter and local Ollama. The controller validates proposals before MCP writes."""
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
            host = "host.docker.internal" if self.settings.ollama_on_docker_host else "127.0.0.1"
            url, headers = f"http://{host}:11434/v1/chat/completions", {}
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
                if self.settings.llm_provider == "ollama" and tool["function"]["name"] in {
                    "add_to_cart", "replace_cart_item",
                }:
                    return await local_selection(client, url, self.settings.llm_model, messages, tool, usage)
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


async def local_selection(client, url, model, messages, tool, usage):
    # Llama sometimes copies entire menu records into tool arguments. Constrain
    # its final selection at generation time using the planner's exact schema.
    # Search retains real tool call IDs. A selection alone has no call ID.
    schema = tool["function"]["parameters"]
    response = await client.post(url, json={
        "model": model, "temperature": 0, "max_tokens": 128, "stream": False,
        "messages": [*messages, {"role": "user", "content":
            "Select one eligible dish. Respond with JSON matching this schema: " + json.dumps(schema)}],
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "dish_selection", "strict": True, "schema": schema,
        }},
    })
    response.raise_for_status()
    result = response.json()
    counts = result.get("usage") or {}
    usage.append({k: counts.get(k) for k in ("prompt_tokens", "completion_tokens")})
    choice = result["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("Incomplete selection")
    decision = json.loads(choice["message"]["content"])
    if not isinstance(decision, dict):
        raise ValueError("Invalid selection")
    return None, decision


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
