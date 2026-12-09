"""Provider-neutral LLM types and a normalised error taxonomy."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMError(Exception):
    code = "LLM_ERROR"
    retryable = False


class ProviderTimeout(LLMError):
    code, retryable = "LLM_TIMEOUT", True


class ProviderRateLimited(LLMError):
    code, retryable = "LLM_RATE_LIMITED", True


class ProviderUnavailable(LLMError):
    code, retryable = "LLM_UNAVAILABLE", True


class ProviderBadResponse(LLMError):
    """Response was not valid JSON or failed the expected schema."""
    code, retryable = "LLM_BAD_RESPONSE", False


class ProviderRequestError(LLMError):
    code, retryable = "LLM_REQUEST_ERROR", False


class AllProvidersFailed(LLMError):
    code = "LLM_ALL_PROVIDERS_FAILED"

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class LLMRequest:
    purpose: str  # classify | draft | repair | verify
    prompt_name: str
    prompt_version: str
    prompt_hash: str
    system: str
    user: str
    max_tokens: int = 400
    structured_input: dict[str, Any] = field(default_factory=dict)  # consumed only by the mock provider


@dataclass
class LLMResponse:
    content: dict[str, Any]
    provider: str
    model: str
    mode: str  # live | mock
    input_tokens: int
    output_tokens: int
    usage_source: str  # provider | estimated | mock
    latency_ms: float


class LLMProvider(Protocol):
    name: str
    model: str
    mode: str

    async def complete(self, request: LLMRequest) -> LLMResponse: ...

    async def health(self) -> dict[str, Any]: ...


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from model output (tolerates code fences / leading prose)."""
    cleaned = _FENCE.sub("", text.strip())
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ProviderBadResponse("no JSON object in model output") from None
        try:
            value = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ProviderBadResponse(f"invalid JSON: {exc.msg}") from None
    if not isinstance(value, dict):
        raise ProviderBadResponse("model output is not a JSON object")
    return value


def estimate_tokens(text: str) -> int:
    """Rough estimate (~4 characters per token) used ONLY when a provider omits usage; labelled 'estimated'."""
    return max(1, len(text) // 4)
