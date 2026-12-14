"""Phase 5 vendor spike (docs/phase-5-plan.md, step 5.0; how to run it: docs/phase-5-spike.md).

    uv run python -m evals.voice_spike manifest            # (re)build cases/voice_spike.jsonl
    uv run python -m evals.voice_spike record              # record the clips in a browser
    uv run python -m evals.voice_spike stt --vendor deepgram [--model nova-3] [--verbatim]
    uv run python -m evals.voice_spike corrections --vendor deepgram [--runs 3]
    uv run python -m evals.voice_spike tts --vendor azure --dialect spain [--voice ...]
    uv run python -m evals.voice_spike rate                # blind-rate the TTS clips
    uv run python -m evals.voice_spike report              # tables for the plan doc

Calls real vendors and the real correction model, so it never runs in CI. Recordings live in
api/evals/audio/, which is gitignored: it is your voice, in a repo that may become public
(decision 12). Results go to api/evals/results/ like the other evals. Transcripts are printed
to the terminal for you to read; they are not logged.
"""

import argparse
import asyncio
import json
import random
import subprocess
import time
from dataclasses import asdict
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.corrections import check_message
from app.llm import AnthropicLLM
from app.schemas.settings import Dialect
from evals.corrections import load_cases
from evals.scoring import Case, CaseResult, aggregate, merge_runs, percentile, score_case
from evals.voice_scoring import (
    Clip,
    ClipKind,
    ClipResult,
    clip_to_json,
    parse_clip,
    score_stt,
    select_clips,
    transcript_case,
)
from evals.voice_vendors import (
    STT_VENDORS,
    TTS_VENDORS,
    VERBATIM_PROMPT,
    TtsVendor,
    synthesize,
)

HERE = Path(__file__).parent
MANIFEST = HERE / "cases" / "voice_spike.jsonl"
TTS_SENTENCES = HERE / "cases" / "tts_sentences.txt"
PAGES = HERE / "voice_spike_pages"
AUDIO = HERE / "audio"
CLIPS = AUDIO / "clips"
TTS_AUDIO = AUDIO / "tts"
RESULTS = HERE / "results"

EXTENSIONS = {
    "audio/webm": ".webm",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}
MIME_TYPES = {
    ".webm": "audio/webm",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
}
MAX_UPLOAD_BYTES = 5_000_000


# --- Shared helpers -------------------------------------------------------------------------


def load_clips() -> list[Clip]:
    return [parse_clip(json.loads(line)) for line in MANIFEST.read_text().splitlines() if line]


def load_sentences() -> list[str]:
    return [line.strip() for line in TTS_SENTENCES.read_text().splitlines() if line.strip()]


def recording(clip_id: str) -> Path | None:
    found = sorted(p for p in CLIPS.glob(f"{clip_id}.*") if p.suffix in MIME_TYPES)
    return found[0] if found else None


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _slug(*parts: str) -> str:
    return "-".join(p.replace("/", "_").replace(" ", "_") for p in parts if p)


def _write_result(name: str, payload: dict[str, Any]) -> Path:
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{name}.json"
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    print(f"\nwrote {out}")
    return out


def _latest(pattern: str) -> list[dict[str, Any]]:
    """Newest result per run label, for files matching the glob pattern."""
    newest: dict[str, dict[str, Any]] = {}
    for path in sorted(RESULTS.glob(pattern)):  # timestamped names sort by date
        data = json.loads(path.read_text())
        newest[data["label"]] = data
    return list(newest.values())


# --- manifest -------------------------------------------------------------------------------


def cmd_manifest(_: argparse.Namespace) -> None:
    clips = select_clips(load_cases("all"))
    MANIFEST.write_text("".join(clip_to_json(c) + "\n" for c in clips))
    kinds = {k: sum(c.kind is k for c in clips) for k in ClipKind}
    print(f"wrote {MANIFEST}: " + ", ".join(f"{n} {k.value}" for k, n in kinds.items()))


# --- record and rate: a tiny local web server -----------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    page: str = ""
    routes_get: dict[str, Any] = {}

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        pass  # keep the terminal for our own output

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: Any) -> None:
        self._send(HTTPStatus.OK, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def _file(self, path: Path | None) -> None:
        if path is None or not path.is_file():
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            return
        self._send(HTTPStatus.OK, path.read_bytes(), MIME_TYPES.get(path.suffix, "audio/mpeg"))

    def _body(self) -> bytes | None:
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= MAX_UPLOAD_BYTES:
            self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"bad size", "text/plain")
            return None
        return self.rfile.read(length)


class RecordHandler(_Handler):
    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        if self.path == "/":
            self._send(HTTPStatus.OK, (PAGES / "record.html").read_bytes(), "text/html")
        elif self.path == "/clips":
            self._json(
                [
                    {**json.loads(clip_to_json(c)), "recorded": recording(c.id) is not None}
                    for c in load_clips()
                ]
            )
        elif self.path.startswith("/audio/"):
            clip_id = self.path.removeprefix("/audio/").split("?")[0]
            known = {c.id for c in load_clips()}
            self._file(recording(clip_id) if clip_id in known else None)
        else:
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        clip_id = self.path.removeprefix("/upload/")
        if clip_id not in {c.id for c in load_clips()}:
            self._send(HTTPStatus.NOT_FOUND, b"unknown clip", "text/plain")
            return
        mime = self.headers.get("Content-Type", "").split(";")[0].strip()
        if mime not in EXTENSIONS:
            self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, mime.encode(), "text/plain")
            return
        body = self._body()
        if body is None:
            return
        CLIPS.mkdir(parents=True, exist_ok=True)
        for old in CLIPS.glob(f"{clip_id}.*"):
            old.unlink()
        (CLIPS / f"{clip_id}{EXTENSIONS[mime]}").write_bytes(body)
        print(f"saved {clip_id} ({mime}, {len(body) // 1024} KB)")
        self._send(HTTPStatus.OK, b"ok", "text/plain")


def _tts_clips() -> list[Path]:
    return sorted(TTS_AUDIO.glob("*/*.mp3"))


class RateHandler(_Handler):
    clips: list[Path] = []  # token = index into this list
    order_seed: int = 0

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        if self.path == "/":
            self._send(HTTPStatus.OK, (PAGES / "rate.html").read_bytes(), "text/html")
        elif self.path == "/items":
            self._json(self._items())
        elif self.path.startswith("/tts/"):
            token = self.path.removeprefix("/tts/")
            ok = token.isdigit() and int(token) < len(self.clips)
            self._file(self.clips[int(token)] if ok else None)
        else:
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    def _items(self) -> list[dict[str, Any]]:
        sentences = load_sentences()
        groups: dict[str, list[int]] = {}
        for token, path in enumerate(self.clips):
            groups.setdefault(path.stem, []).append(token)  # stem = "<nn>-<speed>"
        rng = random.Random(self.order_seed)
        items = []
        # Normal speed first, then slowed; sentence order within each.
        for stem in sorted(groups, key=lambda st: (-float(st.split("-")[1]), st)):
            number, speed = stem.split("-", 1)
            tokens = groups[stem]
            rng.shuffle(tokens)
            items.append(
                {
                    "label": f"Sentence {int(number)} · {speed}×",
                    "text": sentences[int(number) - 1],
                    "clips": [
                        {"token": str(t), "label": chr(ord("A") + i)} for i, t in enumerate(tokens)
                    ],
                }
            )
        return items

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        body = self._body()
        if body is None:
            return
        scores: dict[str, int] = json.loads(body)
        ratings = [
            {
                "voice": self.clips[int(token)].parent.name,
                "clip": self.clips[int(token)].stem,
                "score": int(score),
            }
            for token, score in scores.items()
            if token.isdigit() and int(token) < len(self.clips) and 1 <= int(score) <= 5
        ]
        _write_result(f"voice-tts-ratings-{_stamp()}", {"label": "ratings", "ratings": ratings})
        self._send(HTTPStatus.OK, b"ok", "text/plain")


def _serve(handler: type[BaseHTTPRequestHandler], host: str, port: int) -> None:
    server = ThreadingHTTPServer((host, port), handler)
    print(f"open http://{'localhost' if host == '127.0.0.1' else host}:{port}  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def cmd_record(args: argparse.Namespace) -> None:
    _serve(RecordHandler, args.host, args.port)


def cmd_rate(args: argparse.Namespace) -> None:
    RateHandler.clips = _tts_clips()
    RateHandler.order_seed = random.randrange(1 << 30)
    if not RateHandler.clips:
        raise SystemExit("no TTS clips yet: run the tts command first")
    voices = len({p.parent for p in RateHandler.clips})
    print(f"{len(RateHandler.clips)} clips from {voices} voices")
    _serve(RateHandler, args.host, args.port)


# --- stt ------------------------------------------------------------------------------------


async def _transcribe_all(args: argparse.Namespace, clips: list[Clip]) -> list[ClipResult]:
    vendor = STT_VENDORS[args.vendor](args.model)
    prompt = VERBATIM_PROMPT if args.verbatim else None
    if prompt and not vendor.supports_prompt:
        raise SystemExit(f"{vendor.name} takes no prompt; drop --verbatim")
    results: list[ClipResult] = []
    async with httpx.AsyncClient(timeout=60) as client:
        todo = [(c, p) for c in clips if (p := recording(c.id)) is not None]
        if not todo:
            raise SystemExit(f"no recordings in {CLIPS}: run the record command first")
        # One call first, not timed, so the measured calls all run on a warm connection.
        first = todo[0][1]
        await vendor.transcribe(client, first.read_bytes(), MIME_TYPES[first.suffix], first.name)
        for clip, path in todo:  # sequential, so rate limits do not skew latency
            started = time.perf_counter()
            try:
                text = await vendor.transcribe(
                    client, path.read_bytes(), MIME_TYPES[path.suffix], path.name, prompt
                )
                results.append(ClipResult(clip.id, text, time.perf_counter() - started))
            except httpx.HTTPError as exc:
                detail = (
                    exc.response.text[:200]
                    if isinstance(exc, httpx.HTTPStatusError)
                    else type(exc).__name__
                )
                print(f"  {clip.id}: failed ({detail})")
                results.append(ClipResult(clip.id, "", time.perf_counter() - started, detail))
    return results


def cmd_stt(args: argparse.Namespace) -> None:
    clips = load_clips()
    cases = {c.id: c for c in load_cases("all")}
    vendor = STT_VENDORS[args.vendor](args.model)
    label = _slug(vendor.name, vendor.model, "verbatim" if args.verbatim else "")
    results = asyncio.run(_transcribe_all(args, clips))
    metrics = score_stt(clips, cases, results)

    by_id = {r.clip_id: r for r in results}
    width = max([len(o) for o in metrics.outcomes.values()] + [len("spontaneous")]) + 2
    print(f"\n{'clip':<28}{'outcome':<{width}}transcript")
    for clip in clips:
        if (r := by_id.get(clip.id)) is None:
            continue
        outcome = metrics.outcomes.get(clip.id, clip.kind.value)
        print(f"{clip.id:<28}{outcome:<{width}}{r.transcript if r.error is None else '(failed)'}")
        if clip.script and r.error is None:
            print(f"{'':<{28 + width}}script: {clip.script}")

    print(f"\n{label}")
    print(f"  error preservation   {metrics.preserved:.2f}  (target >= 0.90)")
    print(f"  smoothed by STT      {metrics.smoothed:.2f}")
    print(f"  otherwise lost       {metrics.lost:.2f}")
    print(f"  invented on clean    {metrics.invented:.2f}  ({metrics.clean_clips} clean clips)")
    print(f"  WER                  {metrics.wer:.3f}")
    print(f"  latency p50 / p90    {metrics.latency_p50:.2f}s / {metrics.latency_p90:.2f}s")
    print(f"  failed calls         {metrics.failed}/{metrics.clips}")

    _write_result(
        f"voice-stt-{label}-{_stamp()}",
        {
            "label": label,
            "vendor": vendor.name,
            "model": vendor.model,
            "verbatim": args.verbatim,
            "date": _stamp(),
            "git_sha": _git_sha(),
            "metrics": asdict(metrics),
            "results": [asdict(r) for r in results],
        },
    )


# --- corrections: the end-to-end measure ----------------------------------------------------


async def _correct_all(llm: AnthropicLLM, cases: list[Case]) -> list[CaseResult]:
    results = []
    for case in cases:
        started = time.perf_counter()
        try:
            located = await check_message(
                llm, case.message, case.context, case.level, case.input_mode
            )
        except Exception as exc:  # a failed call counts as a miss, as in evals.corrections
            print(f"  {case.id}: call failed ({type(exc).__name__})")
            results.append(score_case(case, [], 0, time.perf_counter() - started))
            continue
        results.append(
            score_case(case, located.corrections, located.dropped, time.perf_counter() - started)
        )
    return results


def cmd_corrections(args: argparse.Namespace) -> None:
    stt_runs = [r for r in _latest("voice-stt-*.json") if r["label"] == args.stt]
    if not stt_runs:
        labels = sorted({r["label"] for r in _latest("voice-stt-*.json")})
        raise SystemExit(f"no stt result labelled {args.stt!r}; have: {', '.join(labels)}")
    stt = stt_runs[0]
    settings.correction_model = args.model
    cases = {c.id: c for c in load_cases("all")}
    transcripts = {r["clip_id"]: r["transcript"] for r in stt["results"] if r["error"] is None}
    scripted = [
        c for c in load_clips() if c.kind is not ClipKind.SPONTANEOUS and c.id in transcripts
    ]
    typed = [cases[c.case_id] for c in scripted if c.case_id in cases]
    heard = [transcript_case(cases[c.case_id], transcripts[c.id]) for c in scripted if c.case_id]
    llm = AnthropicLLM()

    async def go() -> tuple[list[list[CaseResult]], list[list[CaseResult]]]:
        typed_runs, heard_runs = [], []
        for i in range(args.runs):
            print(f"run {i + 1}/{args.runs}: {len(heard)} transcripts and their typed baseline")
            typed_runs.append(await _correct_all(llm, typed))
            heard_runs.append(await _correct_all(llm, heard))
        return typed_runs, heard_runs

    typed_runs, heard_runs = asyncio.run(go())
    typed_m = merge_runs([aggregate(r) for r in typed_runs])
    heard_m = merge_runs([aggregate(r) for r in heard_runs])

    print(f"\n{args.stt} -> {args.model}  (mean of {args.runs} runs)")
    print(
        "Typed sentences use the text-mode prompt; transcripts use voice mode (prompt and filter,"
    )
    print("plan decision 8), as the app does.")
    print(f"\n{'metric':<22}{'typed':>8}{'heard':>8}{'delta':>8}")
    for name in ("recall", "clean_pass_rate", "false_positive_rate", "fix_accuracy"):
        t, h = typed_m[name]["mean"], heard_m[name]["mean"]
        print(f"{name:<22}{t:>8.3f}{h:>8.3f}{h - t:>+8.3f}")
    recall_drop = typed_m["recall"]["mean"] - heard_m["recall"]["mean"]
    fp_rise = heard_m["false_positive_rate"]["mean"] - typed_m["false_positive_rate"]["mean"]
    print(f"\nMVP bar: recall drop {recall_drop:+.3f} (<= 0.10), FP rise {fp_rise:+.3f} (<= 0.05)")

    print("\nflags on transcripts (last run):")
    for r in heard_runs[-1]:
        for line in r.explanations:
            print(f"  [{r.case_id}] {line}")

    _write_result(
        f"voice-corrections-{_slug(args.stt, args.model)}-{_stamp()}",
        {
            "label": _slug(args.stt, args.model),
            "stt": args.stt,
            "model": args.model,
            "runs": args.runs,
            "prompt": "voice",
            "date": _stamp(),
            "git_sha": _git_sha(),
            "typed": typed_m,
            "heard": heard_m,
        },
    )


# --- tts ------------------------------------------------------------------------------------


async def _synthesize_all(
    vendor: TtsVendor, voice: str, dialect: Dialect, speeds: list[float], out: Path
) -> list[dict[str, Any]]:
    sentences = load_sentences()
    timings: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=60) as client:
        await synthesize(client, vendor, sentences[0], voice, dialect)  # warm-up, not timed
        for speed in speeds:
            for number, text in enumerate(sentences, start=1):
                try:
                    result = await synthesize(client, vendor, text, voice, dialect, speed)
                except httpx.HTTPError as exc:
                    detail = (
                        exc.response.text[:200]
                        if isinstance(exc, httpx.HTTPStatusError)
                        else type(exc).__name__
                    )
                    print(f"  sentence {number} at {speed}x: failed ({detail})")
                    continue
                (out / f"{number:02d}-{speed:.2f}.mp3").write_bytes(result.audio)
                timings.append(
                    {
                        "sentence": number,
                        "speed": speed,
                        "chars": len(text),
                        "ttfb_s": result.ttfb_s,
                        "total_s": result.total_s,
                    }
                )
    return timings


def cmd_tts(args: argparse.Namespace) -> None:
    vendor = TTS_VENDORS[args.vendor](args.model)
    dialect = Dialect(args.dialect)
    voice = args.voice or vendor.default_voice(dialect)
    if voice is None:
        raise SystemExit(f"{vendor.name} has no default voice: pass --voice <id>")
    speeds = [float(s) for s in args.speeds.split(",")]
    if not vendor.supports_speed and any(s != 1.0 for s in speeds):
        print(f"{vendor.name}: no speed control in this adapter, synthesising 1.0x only")
        speeds = [1.0]
    label = _slug(vendor.name, vendor.model, dialect.value, voice)
    (TTS_AUDIO / label).mkdir(parents=True, exist_ok=True)
    timings = asyncio.run(_synthesize_all(vendor, voice, dialect, speeds, TTS_AUDIO / label))
    normal = [t for t in timings if t["speed"] == 1.0]
    ttfb = [t["ttfb_s"] for t in normal]
    total = [t["total_s"] for t in normal]
    print(f"\n{label}: {len(timings)} clips in {TTS_AUDIO / label}")
    print(f"  TTFB p50 / p90   {percentile(ttfb, 0.5):.2f}s / {percentile(ttfb, 0.9):.2f}s")
    print(f"  total p50 / p90  {percentile(total, 0.5):.2f}s / {percentile(total, 0.9):.2f}s")
    _write_result(
        f"voice-tts-{label}-{_stamp()}",
        {
            "label": label,
            "vendor": vendor.name,
            "model": vendor.model,
            "dialect": dialect.value,
            "voice": voice,
            "date": _stamp(),
            "git_sha": _git_sha(),
            "ttfb_p50": percentile(ttfb, 0.5),
            "ttfb_p90": percentile(ttfb, 0.9),
            "timings": timings,
        },
    )


# --- report ---------------------------------------------------------------------------------


def cmd_report(_: argparse.Namespace) -> None:
    """Markdown tables of the newest result per label, ready for the plan's results section."""
    stt = _latest("voice-stt-*.json")
    if stt:
        print("### STT\n")
        print("| Vendor / model | Preserved | Smoothed | Invented (clean) | WER | p50 | p90 |")
        print("|---|---|---|---|---|---|---|")
        for r in sorted(stt, key=lambda r: -r["metrics"]["preserved"]):
            m = r["metrics"]
            print(
                f"| {r['label']} | {m['preserved']:.2f} | {m['smoothed']:.2f} | "
                f"{m['invented']:.2f} | {m['wer']:.3f} | {m['latency_p50']:.2f}s | "
                f"{m['latency_p90']:.2f}s |"
            )
    corrections = _latest("voice-corrections-*.json")
    if corrections:
        print("\n### Corrections on transcripts\n")
        print("| STT -> model | Prompt for transcripts | Recall typed / heard | FP typed / heard |")
        print("|---|---|---|---|")
        for r in corrections:
            t, h = r["typed"], r["heard"]
            print(
                f"| {r['label']} | {r.get('prompt', 'text')} | "
                f"{t['recall']['mean']:.2f} / {h['recall']['mean']:.2f} | "
                f"{t['false_positive_rate']['mean']:.2f} / "
                f"{h['false_positive_rate']['mean']:.2f} |"
            )
    tts = _latest("voice-tts-[!r]*.json")  # skip voice-tts-ratings-*
    ratings: dict[str, list[int]] = {}
    for path in sorted(RESULTS.glob("voice-tts-ratings-*.json")):
        for rating in json.loads(path.read_text())["ratings"]:
            key = f"{rating['voice']} @ {rating['clip'].split('-', 1)[1]}x"
            ratings.setdefault(key, []).append(rating["score"])
    if tts:
        print("\n### TTS\n")
        print("| Voice | TTFB p50 | TTFB p90 | Rating 1.00x | Rating 0.85x |")
        print("|---|---|---|---|---|")
        for r in sorted(tts, key=lambda r: r["ttfb_p50"]):

            def mean(key: str) -> str:
                scores = ratings.get(key, [])
                return f"{sum(scores) / len(scores):.1f} (n={len(scores)})" if scores else "–"

            print(
                f"| {r['label']} | {r['ttfb_p50']:.2f}s | {r['ttfb_p90']:.2f}s | "
                f"{mean(r['label'] + ' @ 1.00x')} | {mean(r['label'] + ' @ 0.85x')} |"
            )
    if not (stt or corrections or tts):
        print(f"no voice results in {RESULTS} yet")


# --- CLI ------------------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("manifest", help="rebuild cases/voice_spike.jsonl from the correction cases")

    for name, help_text in (("record", "record clips in a browser"), ("rate", "blind-rate TTS")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--host", default="127.0.0.1")
        p.add_argument("--port", type=int, default=8765)

    p = sub.add_parser("stt", help="transcribe the recorded clips with one vendor")
    p.add_argument("--vendor", choices=sorted(STT_VENDORS), required=True)
    p.add_argument("--model", help="vendor model id; defaults to the adapter's")
    p.add_argument("--verbatim", action="store_true", help="send the verbatim prompt")

    p = sub.add_parser("corrections", help="run corrections on one STT result vs typed text")
    p.add_argument("--stt", required=True, help="an stt result label, e.g. deepgram-nova-3")
    p.add_argument("--model", default=settings.correction_model)
    p.add_argument("--runs", type=int, default=3)

    p = sub.add_parser("tts", help="synthesise the test sentences with one vendor and voice")
    p.add_argument("--vendor", choices=sorted(TTS_VENDORS), required=True)
    p.add_argument("--model", help="vendor model id; defaults to the adapter's")
    p.add_argument("--dialect", choices=[d.value for d in Dialect], default="neutral")
    p.add_argument("--voice", help="vendor voice id; defaults to the adapter's for the dialect")
    p.add_argument("--speeds", default="1.0,0.85")

    sub.add_parser("report", help="markdown tables of the newest results")

    args = parser.parse_args()
    {
        "manifest": cmd_manifest,
        "record": cmd_record,
        "rate": cmd_rate,
        "stt": cmd_stt,
        "corrections": cmd_corrections,
        "tts": cmd_tts,
        "report": cmd_report,
    }[args.command](args)


if __name__ == "__main__":
    main()
