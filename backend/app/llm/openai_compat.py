"""OpenAI-compatible Chat Completions adapter (HTTPX). Works with any endpoint implementing
POST {base_url}/chat/completions -- e.g. OpenAI, Gemini's OpenAI-compatible endpoint, or a local Ollama
server (http://localhost:11434/v1). Base URL, model and key come from environment configuration."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from app.llm.base import (
    LLMRequest,
    LLMResponse,
    ProviderBadResponse,
    ProviderRateLimited,
    ProviderRequestError,
    ProviderTimeout,
    ProviderUnavailable,
    estimate_tokens,
    parse_json_object,
)


class OpenAICompatProvider:
    mode = "live"

    def __init__(self, name: str, base_url: str, model: str, api_key: str | None, *, timeout_s: float,
                 temperature: float = 0.0, max_concurrency: int = 4,
                 client: httpx.AsyncClient | None = None) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self.timeout_s = timeout_s
        self.temperature = temperature
        self._sem = asyncio.Semaphore(max_concurrency)  # bounded provider concurrency
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=5.0),
                                                   limits=httpx.Limits(max_connections=max_concurrency * 2))

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def complete(self, request: LLMRequest) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": request.system}, {"role": "user", "content": request.user}],
            "temperature": self.temperature,
            "max_tokens": request.max_tokens,
            "response_format": {"type": "json_object"},
        }
        started = time.perf_counter()
        try:
            async with self._sem:
                resp = await self._client.post(f"{self.base_url}/chat/completions", json=payload,
                                               headers=self._headers(), timeout=self.timeout_s)
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(f"{self.name}: timeout") from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailable(f"{self.name}: {exc.__class__.__name__}") from exc
        if resp.status_code == 429:
            raise ProviderRateLimited(f"{self.name}: rate limited")
        if resp.status_code >= 500:
            raise ProviderUnavailable(f"{self.name}: HTTP {resp.status_code}")
        if resp.status_code >= 400:
            # Body is not echoed: it may contain provider diagnostics. Status code is enough to act on.
            raise ProviderRequestError(f"{self.name}: HTTP {resp.status_code}")
        try:
            data = resp.json()
            text = data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderBadResponse(f"{self.name}: unexpected response shape") from exc
        content = parse_json_object(text)
        usage = data.get("usage") or {}
        if "prompt_tokens" in usage and "completion_tokens" in usage:
            tin, tout, source = int(usage["prompt_tokens"]), int(usage["completion_tokens"]), "provider"
        else:
            tin, tout, source = estimate_tokens(request.system + request.user), estimate_tokens(text), "estimated"
        return LLMResponse(content=content, provider=self.name, model=str(data.get("model") or self.model),
                           mode=self.mode, input_tokens=tin, output_tokens=tout, usage_source=source,
                           latency_ms=round((time.perf_counter() - started) * 1000, 1))

    async def health(self) -> dict[str, Any]:
        try:
            resp = await self._client.get(f"{self.base_url}/models", headers=self._headers(), timeout=3.0)
            ok = resp.status_code == 200
            models = [m.get("id") for m in resp.json().get("data", [])] if ok else []
            return {"ok": ok and (self.model in models or not models), "status_code": resp.status_code,
                    "model_listed": self.model in models}
        except (httpx.HTTPError, ValueError) as exc:
            return {"ok": False, "error": exc.__class__.__name__}

    async def aclose(self) -> None:
        await self._client.aclose()
