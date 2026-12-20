from __future__ import annotations

import asyncio
from pathlib import Path

from backend.live import session as live_session
from backend.live.session import LiveRuntime


class _PartialTranslator:
    name = "fake"

    async def translate(self, text, *, source, targets, context):
        return {"ru": "привет"}  # drops "kk"


def test_partial_translation_publishes_failed_for_dropped_languages(monkeypatch):
    monkeypatch.setattr(live_session, "_store_translations", lambda *a, **k: None)

    async def run():
        rt = LiveRuntime(
            session_id="s",
            meeting_id="m",
            source_language="en",
            asr=None,
            translator=_PartialTranslator(),
            recording_path=Path("x.wav"),
        )
        await rt._translate("seg1", "hello", "en", ["kk", "ru"], [])
        backlog, _ = rt.log.subscribe(after_seq=0)
        return [(e.type, e.data) for e in backlog]

    events = asyncio.run(run())
    assert events[0][0] == "translation.final"
    failed = [d for t, d in events if t == "translation.failed"]
    assert len(failed) == 1 and failed[0]["langs"] == ["kk"] and failed[0]["segment_id"] == "seg1"
