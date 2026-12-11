"""Structured output: ask for JSON matching a Pydantic model, validate, re-ask once on failure.

Providers differ in native schema support, so we rely only on plain JSON mode plus the JSON Schema
in the prompt, and let Pydantic be the single source of truth for what is valid.
"""

import json
import re
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from quarry_api.providers.base import LLMProvider, Message, ProviderError, Usage

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)
_MAX_ERROR_CHARS = 1000


class StructuredOutputError(ProviderError):
    def __init__(self, message: str, *, raw: str) -> None:
        super().__init__(message)
        self.raw = raw


@dataclass(frozen=True)
class Structured[T: BaseModel]:
    value: T
    usages: list[Usage]  # one per attempt


def _strip_fences(text: str) -> str:
    text = text.strip()
    match = _FENCE.match(text)
    return match.group(1) if match else text


def _schema_prompt(schema: type[BaseModel]) -> Message:
    return Message(
        role="system",
        content=(
            "Reply with a single JSON object and nothing else. It must validate against this "
            f"JSON Schema:\n{json.dumps(schema.model_json_schema())}"
        ),
    )


async def complete_structured[T: BaseModel](
    llm: LLMProvider,
    messages: list[Message],
    schema: type[T],
    *,
    max_attempts: int = 2,
    temperature: float = 0.0,
    max_tokens: int = 1024,
) -> Structured[T]:
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    conversation = [_schema_prompt(schema), *messages]
    usages: list[Usage] = []
    for attempt in range(1, max_attempts + 1):
        completion = await llm.complete(
            conversation, temperature=temperature, max_tokens=max_tokens, json_mode=True
        )
        usages.append(completion.usage)
        try:
            value = schema.model_validate_json(_strip_fences(completion.text))
        except ValidationError as exc:
            if attempt == max_attempts:
                raise StructuredOutputError(
                    f"invalid {schema.__name__} after {attempt} attempt(s)", raw=completion.text
                ) from exc
            # Feed the validation errors back: models usually fix them on the next try.
            errors = str(exc)[:_MAX_ERROR_CHARS]
            conversation = [
                *conversation,
                Message(role="assistant", content=completion.text),
                Message(
                    role="user",
                    content=f"That reply was invalid:\n{errors}\nReply again with only valid JSON.",
                ),
            ]
            continue
        return Structured(value=value, usages=usages)
    raise AssertionError("unreachable")  # pragma: no cover
