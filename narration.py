"""Offline narration timing from a timeline or a local 16 kHz PCM WAV."""

from __future__ import annotations

import math
from pathlib import Path
import wave


def _number(value: object) -> float:
    if type(value) not in (int, float):
        raise ValueError("Expected a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError("Value out of range") from exc
    if not math.isfinite(number):
        raise ValueError("Expected a finite number")
    return number


def evaluate_speech_intervals(
    duration: float, intervals: list, text: str, *,
    min_rate: float = 2.0, max_rate: float = 6.0,
    max_pause: float = 1.0, max_edge: float = 1.5,
) -> dict:
    """Validate ordered, non-overlapping intervals before scoring characters/second."""
    total, low, high, pause, edge = map(
        _number, (duration, min_rate, max_rate, max_pause, max_edge)
    )
    if total <= 0 or not 0 < low <= high or pause < 0 or edge < 0:
        raise ValueError("Invalid duration or timing limits")
    if not isinstance(intervals, list) or not isinstance(text, str):
        raise ValueError("Expected an interval list and plain text")
    spans = []
    for i, item in enumerate(intervals):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(f"Interval {i} must be [start, end]")
        start, end = map(_number, item)
        if not 0 <= start < end <= total:
            raise ValueError(f"Interval {i} is empty or outside the recording")
        if spans and start < spans[-1][1]:
            raise ValueError(f"Interval {i} overlaps or is out of order")
        spans.append((start, end))

    voiced = min(total, math.fsum(b - a for a, b in spans))
    count = sum(ch.isalnum() for ch in text)
    rate = count / voiced if voiced and count else None
    if rate is not None and not math.isfinite(rate):
        raise ValueError("Speech rate out of range")
    lead = spans[0][0] if spans else total
    tail = total - spans[-1][1] if spans else total
    gaps = [(a[1], b[0]) for a, b in zip(spans, spans[1:])]
    longest = max((b - a for a, b in gaps), default=0.0)
    long_pauses = [[a, b] for a, b in gaps if round(b - a, 9) > pause]
    issues = []
    if not spans:
        issues.append("no_speech")
    if not count:
        issues.append("empty_transcript")
    if rate is not None and not low <= round(rate, 9) <= high:
        issues.append("too_fast" if rate > high else "too_slow")
    if long_pauses:
        issues.append("long_pause")
    if spans and round(lead, 9) > edge:
        issues.append("late_start")
    if spans and round(tail, 9) > edge:
        issues.append("early_end")
    return {
        "passed": not issues, "issues": issues, "total_seconds": total,
        "speech_seconds": round(voiced, 6), "text_chars": count,
        "chars_per_voiced_second": round(rate, 4) if rate is not None else None,
        "max_internal_pause_s": round(longest, 6), "long_pauses": long_pauses,
        "lead_s": round(lead, 6), "tail_s": round(tail, 6),
    }


def _wav_activity(name: str, threshold: float) -> tuple[float, list]:
    """Read a bounded local PCM file; no external process or decoder is launched."""
    import numpy as np
    from voice_energy import _energy_timestamps

    if not isinstance(name, str) or "://" in name or not Path(name).is_file():
        raise ValueError("Expected a local WAV file")
    if not 0 < threshold <= 1:
        raise ValueError("threshold must be in (0, 1]")
    try:
        with wave.open(name, "rb") as source:
            n = source.getnframes()
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
                raise ValueError("Expected 16 kHz mono 16-bit PCM")
            if not 0 < n <= 16000 * 600:
                raise ValueError("WAV must be nonempty and at most 10 minutes")
            frames = source.readframes(n)
    except (OSError, wave.Error, EOFError) as exc:
        raise ValueError("Cannot read WAV") from exc
    if len(frames) != n * 2:
        raise ValueError("Truncated WAV")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    return n / 16000, _energy_timestamps(samples, threshold)


def check_narration(payload: dict) -> dict:
    """Read exactly one timeline source and return metrics without the transcript."""
    options = payload.get("limits", {})
    if not isinstance(options, dict) or set(options) - {"min_rate", "max_rate", "max_pause", "max_edge"}:
        raise ValueError("Unknown timing limits")
    if "input" in payload:
        if "duration" in payload or "intervals" in payload:
            raise ValueError("Use either input or duration and intervals")
        duration, spans = _wav_activity(payload["input"], _number(payload.get("threshold", .02)))
        source = "wav_energy"
    else:
        if "threshold" in payload:
            raise ValueError("threshold only applies to WAV input")
        duration, spans = payload["duration"], payload["intervals"]
        source = "intervals"
    return {"source": source, **evaluate_speech_intervals(duration, spans, payload["text"], **options)}
