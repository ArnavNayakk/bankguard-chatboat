"""Primary -> secondary provider routing with bounded retries and deadlines.

- Retryable errors (timeout, 429, 5xx/connection) are retried up to `max_retries` per provider with a short
  backoff, each attempt bounded by `timeout_s` (asyncio.wait_for).
- Non-retryable errors (bad JSON/schema, 4xx) move straight to the next provider.
- Each attempt is recorded in the trace (provider, model, prompt version/hash, tokens, latency, outcome).
- If every provider fails, AllProvidersFailed is raised and the orchestrator uses its deterministic path.
The router never executes tools, so a fallback can never replay a side effect."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import TypeVar

from pydantic import ValidationError

from app.llm.base import AllProvidersFailed, LLMError, LLMProvider, LLMRequest, LLMResponse, ProviderBadResponse
from app.llm.prompts import PromptRegistry
from app.observability.tracer import LLMCallRecord, TraceRecorder

T = TypeVar("T")


class LLMRouter:
    def __init__(self, primary: LLMProvider | None, secondary: LLMProvider | None, prompts: PromptRegistry, *,
                 timeout_s: float = 45.0, max_retries: int = 1, backoff_s: float = 0.5) -> None:
        self.primary = primary
        self.secondary = secondary
        self.prompts = prompts
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_s = backoff_s

    @property
    def providers(self) -> list[LLMProvider]:
        return [p for p in (self.primary, self.secondary) if p is not None]

    @property
    def mode(self) -> str:
        modes = {p.mode for p in self.providers}
        if not modes:
            return "deterministic"
        return modes.pop() if len(modes) == 1 else "mixed"

    def build_request(self, purpose: str, prompt_name: str, values: dict[str, str], *, max_tokens: int = 400,
                      structured_input: dict | None = None) -> LLMRequest:
        system = self.prompts.get("system")
        prompt = self.prompts.get(prompt_name)
        return LLMRequest(purpose=purpose, prompt_name=prompt_name,
                          prompt_version=f"{prompt_name}_v{prompt.version}+system_v{system.version}",
                          prompt_hash=(prompt.sha256[:12] + "+" + system.sha256[:12]),
                          system=system.template, user=prompt.render(**values), max_tokens=max_tokens,
                          structured_input=structured_input or {})

    async def complete(self, request: LLMRequest, parse: Callable[[dict], T],
                       trace: TraceRecorder) -> tuple[T, LLMResponse]:
        errors: list[str] = []
        for index, provider in enumerate(self.providers):
            for attempt in range(1, self.max_retries + 2):
                started = time.perf_counter()
                outcome = "CANCELLED"  # overwritten below; stays if the caller's budget cancels this attempt
                resp: LLMResponse | None = None
                try:
                    with trace.span(f"llm.{request.purpose}", provider=provider.name, model=provider.model,
                                    attempt=attempt, fallback=index > 0, prompt=request.prompt_version,
                                    prompt_hash=request.prompt_hash) as span:
                        resp = await asyncio.wait_for(provider.complete(request), timeout=self.timeout_s)
                        try:
                            parsed = parse(resp.content)
                        except (ValidationError, ValueError, KeyError, TypeError) as exc:
                            raise ProviderBadResponse(f"{provider.name}: schema validation failed") from exc
                        span.set(input_tokens=resp.input_tokens, output_tokens=resp.output_tokens,
                                 usage_source=resp.usage_source)
                    outcome = "ok"
                    return parsed, resp
                except TimeoutError:
                    outcome = "LLM_TIMEOUT"
                    retryable = True
                except LLMError as exc:
                    outcome = exc.code
                    retryable = exc.retryable
                finally:
                    trace.record_llm(LLMCallRecord(
                        purpose=request.purpose, provider=provider.name, model=provider.model, mode=provider.mode,
                        prompt_version=request.prompt_version, prompt_hash=request.prompt_hash,
                        input_tokens=resp.input_tokens if resp else 0, output_tokens=resp.output_tokens if resp else 0,
                        usage_source=resp.usage_source if resp else "none",
                        latency_ms=round((time.perf_counter() - started) * 1000, 1), outcome=outcome,
                        fallback=index > 0))
                errors.append(f"{provider.name}#{attempt}:{outcome}")
                trace.error(outcome)
                if retryable and attempt <= self.max_retries:
                    trace.retries += 1
                    await asyncio.sleep(self.backoff_s * attempt)
                    continue
                break
        raise AllProvidersFailed(errors or ["no providers configured"])
