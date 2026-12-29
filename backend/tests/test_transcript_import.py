# ruff: noqa: F811 (pytest fixtures imported from test_consent)
"""VTT/SRT transcripts from Teams, Meet and Zoom become meetings with speakers and timestamps."""

from __future__ import annotations

import pytest

from backend.database import Meeting, MeetingStatus, Organization, Speaker, TranscriptSegment
from backend.meetings import ingestion, transcript_import
from backend.tests.test_consent import client, org  # noqa: F401  (fixtures)

TEAMS_VTT = """WEBVTT

NOTE exported by Teams

a1b2/1-0
00:00:01.000 --> 00:00:04.500
<v Aida Bek>Бюджетті бекітеміз.</v>

00:00:05.000 --> 00:00:07.000 align:start
<v.loud Ivan Petrov>Agreed &amp; noted.</v><v Aida Bek>Good.</v>
"""

ZOOM_VTT = """WEBVTT

1
00:00:00.500 --> 00:00:02.000
Aida Bek: Start at 10: sharp.

2
00:00:02.000 --> 00:00:03.000
Ivan Petrov: Ok.
"""

SRT = "1\r\n01:00:00,000 --> 01:00:02,250\r\nFirst line\r\nsecond <i>line</i>\r\n\r\n2\r\n01:00:03,000 --> 01:00:04,000\r\nNote: not a speaker\r\n\r\n3\r\n01:00:05,000 --> 01:00:06,000\r\n>> plain\r\n"


def _parse(text: str):
    return transcript_import.parse_transcript(text.encode("utf-8-sig"))


def test_teams_voice_tags_give_speakers_and_times():
    segments = _parse(TEAMS_VTT).segments

    assert [(s.speaker_label, s.start_ms, s.end_ms, s.text) for s in segments] == [
        ("Aida Bek", 1000, 4500, "Бюджетті бекітеміз."),
        ("Ivan Petrov", 5000, 7000, "Agreed & noted."),
        ("Aida Bek", 5000, 7000, "Good."),
    ]


def test_zoom_name_prefixes_give_speakers():
    segments = _parse(ZOOM_VTT).segments

    assert [(s.speaker_label, s.text) for s in segments] == [
        ("Aida Bek", "Start at 10: sharp."),
        ("Ivan Petrov", "Ok."),
    ]


def test_srt_without_speakers_keeps_the_text_whole():
    segments = _parse(SRT).segments

    assert [s.text for s in segments] == ["First line second line", "Note: not a speaker", ">> plain"]
    assert {s.speaker_label for s in segments} == {None}
    assert segments[0].start_ms == 3_600_000 and segments[0].end_ms == 3_602_250


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"WEBVTT\n\n",
        b"just some notes",
        b"00:00:05,000 --> 00:00:01,000\nbackwards\n",
        b"00:00:0x --> 00:00:01.000\nbad time\n",
        b"00:99:00.000 --> 00:99:01.000\nbad minutes\n",
        b"\xff\xfe\x00garbage",
        b"00:00:01.000 --> 00:00:02.000\nbin\x00ary\n",
    ],
)
def test_malformed_files_are_rejected(data):
    with pytest.raises(transcript_import.TranscriptError):
        transcript_import.parse_transcript(data)


def _import(client, org, data: bytes = TEAMS_VTT.encode(), name: str = "call.vtt", **extra):
    return client.post(
        "/api/meetings/import-transcript",
        files={"file": (name, data, "text/vtt")},
        data={"title": "Weekly", "org_id": org.id, "consent_confirmed": "true", **extra},
    )


def test_import_creates_a_meeting_with_speakers_and_queues_analysis(client, db, org, monkeypatch):
    queued: list[str] = []
    monkeypatch.setattr("backend.routes.meetings.schedule_processing", queued.append)

    response = _import(client, org, consent_note="Organiser asked")

    assert response.status_code == 202, response.text
    meeting = db.query(Meeting).one()
    assert queued == [meeting.id]
    assert meeting.status == MeetingStatus.ANALYZING.value
    assert meeting.consent_confirmed_at is not None and meeting.consent_note == "Organiser asked"
    assert meeting.recording_path is None and meeting.audio_duration_seconds == 7.0
    assert sorted(s.display_label for s in db.query(Speaker)) == ["Aida Bek", "Ivan Petrov"]
    assert db.query(TranscriptSegment).filter_by(meeting_id=meeting.id).count() == 3


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"consent_confirmed": "false"}, 422),
        ({"name": "call.docx"}, 400),
        ({"data": b"nothing here"}, 422),
        ({"language": "klingon"}, 400),
        ({"org_id": "someone-else"}, 404),
    ],
)
def test_refused_import_stores_nothing(client, db, org, kwargs, status):
    db.add(Organization(id="someone-else", name="Other", slug="other"))
    db.commit()

    response = _import(client, org, **kwargs)

    assert response.status_code == status, response.text
    assert db.query(Meeting).count() == 0


def test_oversized_transcript_is_refused(client, db, org, monkeypatch):
    monkeypatch.setattr(transcript_import, "MAX_TRANSCRIPT_BYTES", 16)

    assert _import(client, org).status_code == 413
    assert db.query(Meeting).count() == 0


async def test_processing_an_imported_meeting_analyzes_without_transcribing(client, db, org, monkeypatch):
    """Also the restart path: resume_interrupted must not fail it for having no recording."""
    analyzed: list[str] = []

    async def segment(meeting_id):
        analyzed.append(meeting_id)

    async def extract(meeting_id):
        ingestion._record_extraction_problems(meeting_id, [])

    monkeypatch.setattr(ingestion, "_try_segment", segment)
    monkeypatch.setattr(ingestion, "_try_extract", extract)
    meeting_id = _import(client, org).json()["id"]

    await ingestion.process_meeting(meeting_id)

    db.expire_all()
    meeting = db.get(Meeting, meeting_id)
    assert analyzed == [meeting_id]
    assert meeting.status == MeetingStatus.COMPLETED.value and meeting.processing_error is None
    assert db.query(TranscriptSegment).filter_by(meeting_id=meeting_id).count() == 3


def test_voice_tags_cannot_bypass_the_cue_limit(monkeypatch):
    monkeypatch.setattr(transcript_import, "MAX_CUES", 3)
    cue = "00:00:01.000 --> 00:00:02.000\n"

    assert len(_parse(cue + "<v A>x" * 3).segments) == 3
    with pytest.raises(transcript_import.TranscriptError):
        _parse(cue + "<v A>x" * 4)
    with pytest.raises(transcript_import.TranscriptError):
        _parse(f"{cue}<v A>x<v B>y\n\n" * 2)
