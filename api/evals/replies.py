"""Reply-level eval: does the agent's Spanish change with the level setting?

    uv run python -m evals.replies --model claude-sonnet-5-5 --runs 3

Plays a scripted learner through the same role-play at A2, B1 and B2 against the real model, then
compares sentence length and rare-word rate per level. Needs ANTHROPIC_API_KEY in api/.env, so it
never runs in CI. Exit status is 1 when the monotonic check fails.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from anthropic.types import MessageParam
from wordfreq import zipf_frequency

from app.config import settings
from app.llm import AnthropicLLM
from app.models import Message
from app.prompts import LEVEL_PROFILES, build_system_prompt, to_api_messages
from app.schemas.settings import Dialect, Level
from evals.reply_scoring import ReplyStats, check_levels, reply_stats

RESULTS = Path(__file__).parent / "results"

SCENARIO = "You are a waiter in a restaurant in Madrid and I have just sat down."
# Neutral learner turns, the same at every level, so only the agent's pitch can differ.
LEARNER_TURNS = [
    "Hola, buenas tardes. Una mesa para dos, por favor.",
    "¿Qué recomienda usted de comer?",
    "Me gusta el pescado. ¿Cómo lo preparan aquí?",
    "Perfecto, quiero eso. Y de beber, agua con gas.",
    "No, gracias. Solo eso por ahora. Estoy de vacaciones en Madrid.",
]


def _zipf(word: str) -> float:
    return zipf_frequency(word, "es")


async def play(llm: AnthropicLLM, level: Level, dialect: Dialect) -> list[str]:
    """One scripted conversation; returns the agent's replies."""
    system = build_system_prompt(SCENARIO, level, dialect)
    history: list[Message] = []
    replies: list[str] = []
    for turn in [None, *LEARNER_TURNS]:
        if turn is not None:
            history.append(Message(role="user", content=turn))
        messages: list[MessageParam] = to_api_messages(history)
        reply = "".join([chunk async for chunk in llm.stream_reply(system, messages)]).strip()
        replies.append(reply)
        history.append(Message(role="assistant", content=reply))
    return replies


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=settings.anthropic_model)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--dialect", type=Dialect, default=Dialect.NEUTRAL)
    args = parser.parse_args()

    settings.anthropic_model = args.model
    llm = AnthropicLLM()

    async def go() -> dict[Level, list[str]]:
        out: dict[Level, list[str]] = {level: [] for level in Level}
        for run in range(args.runs):
            for level in Level:
                print(f"run {run + 1}/{args.runs} level {level.value}")
                out[level].extend(await play(llm, level, args.dialect))
        return out

    replies = asyncio.run(go())
    stats: dict[Level, ReplyStats] = {lv: reply_stats(r, _zipf) for lv, r in replies.items()}
    limits = {lv: p.sentence_words for lv, p in LEVEL_PROFILES.items()}

    print(f"\n{'level':<7}{'mean words':>12}{'max words':>11}{'rare rate':>11}{'limit':>7}")
    for level, s in stats.items():
        print(
            f"{level.value:<7}{s.mean_sentence_words:>12.1f}{s.max_sentence_words:>11}"
            f"{s.rare_word_rate:>11.3f}{limits[level]:>7}"
        )
    problems = check_levels(stats, limits)
    print("\n" + ("PASS: both measures rise with level." if not problems else "FAIL:"))
    for p in problems:
        print(f"  - {p}")

    print("\nlast reply at each level (for skimming):")
    for level, r in replies.items():
        print(f"  [{level.value}] {r[-1]}")

    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}-replies-{args.model}.json"
    out.write_text(
        json.dumps(
            {
                "model": args.model,
                "dialect": args.dialect.value,
                "runs": args.runs,
                "date": stamp,
                "stats": {lv.value: vars(s) for lv, s in stats.items()},
                "problems": problems,
                "replies": {lv.value: r for lv, r in replies.items()},
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    print(f"\nwrote {out}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
