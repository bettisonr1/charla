"""Sweep every existing conversation into learner memory once (docs/phase-7-plan.md, decision 3).

    uv run python -m scripts.backfill_memory

Needs ANTHROPIC_API_KEY and the database. Safe to re-run: swept conversations are skipped, and a
conversation whose call fails stays unswept for the next run. Conversations are swept oldest
first, so patterns build up in the order the mistakes were made. Open conversations are swept
too: `now` is pushed past the idle wait.
"""

import asyncio
from datetime import UTC, datetime

import structlog

from app.llm import get_llm
from app.logging import configure_logging
from app.memory import IDLE_BEFORE_SWEEP
from app.memory_sweep import catch_up
from app.store import get_store_factory

log = structlog.get_logger()


async def main() -> None:
    configure_logging()
    swept = await catch_up(get_store_factory(), get_llm(), datetime.now(UTC) + IDLE_BEFORE_SWEEP)
    log.info("memory_backfill_done", swept=swept)


if __name__ == "__main__":
    asyncio.run(main())
