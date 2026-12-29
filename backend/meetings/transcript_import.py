"""Parse exported meeting transcripts (Teams, Zoom, Meet: WebVTT or SRT). The input is untrusted."""

from __future__ import annotations

import html
import re

from ..transcription.base import TranscribedSegment, TranscriptionResult

ALLOWED_EXTS = {".vtt", ".srt"}
MAX_TRANSCRIPT_BYTES = 5 * 1024 * 1024  # a full day of speech is well under 1 MB
MAX_CUES = 20_000
MAX_SPEAKER_LENGTH = 200

_TIME = r"(?:(\d{1,3}):)?([0-5]\d):([0-5]\d)[.,](\d{3})"
_TIMING = re.compile(rf"{_TIME}[ \t]+-->[ \t]+{_TIME}(?:[ \t].*)?")
_VOICE = re.compile(r"<v(?:\.[^\s.<>]+)*\s([^<>]*)>")
_TAG = re.compile(r"</?[a-zA-Z0-9][^<>]*>|\{\\[^{}]*\}")
_PREFIX = re.compile(r"([^\W\d_][^:<>]{0,59}):\s+(\S.*)")


class TranscriptError(ValueError):
    """The file is not a transcript we can read."""


def _is_timing(line: str) -> bool:
    return "-->" in line and line[:1].isdigit()


def _ms(hours: str | None, minutes: str, seconds: str, millis: str) -> int:
    return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(millis)


def _cues(text: str) -> list[tuple[int, int, list[str]]]:
    lines = [line.strip() for line in text.splitlines()]
    cues: list[tuple[int, int, list[str]]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not _is_timing(line):
            continue  # header, cue id, NOTE/STYLE block
        match = _TIMING.fullmatch(line)
        if match is None:
            raise TranscriptError(f"Unreadable timestamp on line {index}.")
        start, end = _ms(*match.groups()[:4]), _ms(*match.groups()[4:])
        if end < start:
            raise TranscriptError(f"Cue ends before it starts on line {index}.")
        body = []
        while index < len(lines) and lines[index] and not _is_timing(lines[index]):
            body.append(lines[index])
            index += 1
        cues.append((start, end, body))
        if len(cues) > MAX_CUES:
            raise TranscriptError(f"Transcript has more than {MAX_CUES} cues.")
    return cues


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub("", text)).split())


def _voices(body: str) -> list[tuple[str | None, str]]:
    """Split a cue on ``<v Name>`` tags; text before the first tag has no speaker."""
    parts = _VOICE.split(body)
    pairs = [(None, parts[0]), *zip(parts[1::2], parts[2::2], strict=True)]
    return [
        (_clean(name or "")[:MAX_SPEAKER_LENGTH] or None, cleaned) for name, raw in pairs if (cleaned := _clean(raw))
    ]


def parse_transcript(data: bytes) -> TranscriptionResult:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise TranscriptError("Transcript must be UTF-8 text.") from exc
    if "\x00" in text:
        raise TranscriptError("Transcript must be UTF-8 text.")

    utterances: list[tuple[int, int, str | None, str]] = []
    for start, end, body in _cues(text):
        utterances += [(start, end, name, said) for name, said in _voices(" ".join(body))]
        # One cue can hold many voice tags, and each one becomes a row.
        if len(utterances) > MAX_CUES:
            raise TranscriptError(f"Transcript has more than {MAX_CUES} utterances.")
    if not utterances:
        raise TranscriptError("No timed text found. Upload a .vtt or .srt transcript.")

    # Zoom and Meet write "Name: text". shortcut: trusted only when most cues have it, so a stray
    # "Note: ..." is not a speaker; upgrade to a participant list if names are missed.
    if not any(name for _, _, name, _ in utterances):
        prefixes = [_PREFIX.fullmatch(said) for *_, said in utterances]
        if sum(map(bool, prefixes)) * 2 > len(utterances):
            utterances = [
                (start, end, match[1].strip(), match[2]) if match else (start, end, None, said)
                for (start, end, _, said), match in zip(utterances, prefixes, strict=True)
            ]

    segments = [
        TranscribedSegment(start_ms=start, end_ms=end, text=said, speaker_label=name)
        for start, end, name, said in sorted(utterances, key=lambda u: u[0])
    ]
    return TranscriptionResult(segments=segments, provider="import")
