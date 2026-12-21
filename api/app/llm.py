"""The model call, behind a small interface so tests (and, later, other backends) can swap it."""

from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Protocol

import structlog
from anthropic import AsyncAnthropic
from anthropic.types import MessageParam

from app.config import settings
from app.prompts import (
    build_correction_input,
    build_correction_system_prompt,
    build_pattern_system_prompt,
    format_pattern_input,
)
from app.schemas.conversation import InputMode
from app.schemas.correction import CorrectionReport
from app.schemas.memory import PatternAssignment, PatternInput
from app.schemas.settings import DEFAULT_LEVEL, Level

log = structlog.get_logger()

MAX_TOKENS = 600
CORRECTION_MAX_TOKENS = 1000
PATTERN_MAX_TOKENS = 2000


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

    async def assign_patterns(self, data: PatternInput) -> PatternAssignment:
        """Group one conversation's corrections into mistake patterns (docs/phase-7-plan.md)."""
        ...


def parse_correction_report(text: str) -> CorrectionReport:
    """Validate the model's JSON, tolerating a code fence or stray prose around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in correction output")
    return CorrectionReport.model_validate_json(text[start : end + 1])


def parse_pattern_assignment(text: str) -> PatternAssignment:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in pattern output")
    return PatternAssignment.model_validate_json(text[start : end + 1])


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

    async def assign_patterns(self, data: PatternInput) -> PatternAssignment:
        client = self._get_client()
        log.info(
            "pattern_call",
            model=settings.memory_model,
            patterns=len(data.patterns),
            corrections=len(data.corrections),
            targets=len(data.targets),
        )
        response = await client.messages.create(
            model=settings.memory_model,
            max_tokens=PATTERN_MAX_TOKENS,
            system=build_pattern_system_prompt(),
            messages=[{"role": "user", "content": format_pattern_input(data)}],
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        return parse_pattern_assignment(text)


@lru_cache
def get_llm() -> LLM:
    return AnthropicLLM()
