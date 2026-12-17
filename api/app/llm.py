"""The model call, behind a small interface so tests (and, later, other backends) can swap it."""

import json
from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Protocol

import structlog
from anthropic import AsyncAnthropic
from anthropic.types import MessageParam
from pydantic import ValidationError

from app.config import settings
from app.prompts import build_correction_input, build_correction_system_prompt
from app.schemas.conversation import InputMode
from app.schemas.correction import CorrectionReport
from app.schemas.settings import DEFAULT_LEVEL, Level

log = structlog.get_logger()

MAX_TOKENS = 600
CORRECTION_MAX_TOKENS = 1000


class LLMUnavailableError(Exception):
    """The model can't be called (for example, no API key is configured)."""


class LLM(Protocol):
    def stream_reply(self, system: str, messages: list[MessageParam]) -> AsyncIterator[str]:
        """Yield the agent's reply as it is generated."""
        ...

    async def correct(
        self,
        message: str,
        context: str | None = None,
        level: Level = DEFAULT_LEVEL,
        input_mode: InputMode = InputMode.TEXT,
    ) -> CorrectionReport:
        """Review one learner message. `context` is the agent turn it answers, if any."""
        ...


def parse_correction_report(text: str) -> CorrectionReport:
    """Validate the model's JSON, tolerating a code fence or stray prose around it.

    Some models answer, then add "Wait, let me check..." and a second, revised object. The last
    valid object is their final answer, so that is the one we use.
    """
    decoder = json.JSONDecoder()
    report: CorrectionReport | None = None
    index = 0
    while (start := text.find("{", index)) >= 0:
        try:
            obj, index = decoder.raw_decode(text, start)
        except ValueError:
            index = start + 1
            continue
        try:
            report = CorrectionReport.model_validate(obj)
        except ValidationError:
            pass
    if report is None:
        raise ValueError("no valid correction JSON in model output")
    return report


class AnthropicLLM:
    def __init__(self) -> None:
        self._client: AsyncAnthropic | None = None

    def _get_client(self) -> AsyncAnthropic:
        if not settings.anthropic_api_key:
            raise LLMUnavailableError("ANTHROPIC_API_KEY is not set. Add it to api/.env.")
        if self._client is None:
            self._client = AsyncAnthropic(api_key=settings.anthropic_api_key)
        return self._client

    async def stream_reply(self, system: str, messages: list[MessageParam]) -> AsyncIterator[str]:
        client = self._get_client()
        log.info("llm_call", model=settings.anthropic_model, turns=len(messages))
        async with client.messages.stream(
            model=settings.anthropic_model,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=messages,
        ) as stream:
            async for text in stream.text_stream:
                yield text

    async def correct(
        self,
        message: str,
        context: str | None = None,
        level: Level = DEFAULT_LEVEL,
        input_mode: InputMode = InputMode.TEXT,
    ) -> CorrectionReport:
        client = self._get_client()
        log.info(
            "correction_call",
            model=settings.correction_model,
            message_length=len(message),
            level=level.value,
            input_mode=input_mode.value,
        )
        response = await client.messages.create(
            model=settings.correction_model,
            max_tokens=CORRECTION_MAX_TOKENS,
            system=build_correction_system_prompt(level, input_mode),
            messages=[{"role": "user", "content": build_correction_input(message, context)}],
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        return parse_correction_report(text)


@lru_cache
def get_llm() -> LLM:
    return AnthropicLLM()
