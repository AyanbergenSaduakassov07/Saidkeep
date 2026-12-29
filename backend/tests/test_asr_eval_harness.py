"""Tests for the offline KK/RU/KK-RU ASR evaluation fixture harness."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from backend.eval.run_asr_eval import (
    load_fixtures,
    main,
    markdown_table,
    render_fixture_report,
    score_fixtures,
)

FIXTURES_PATH = Path(__file__).resolve().parent.parent / "eval" / "fixtures" / "kk_asr_fixtures.json"
KAZAKH_LETTERS = "әғқңөұүһі"


def _write_json(tmp_path: Path, payload: object, name: str = "fixtures.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_real_fixtures_cover_languages_and_kazakh_script() -> None:
    entries = load_fixtures(FIXTURES_PATH)
    assert len(entries) >= 12

    by_lang: dict[str, list[dict]] = {"kk": [], "ru": [], "kk-ru": []}
    for entry in entries:
        by_lang[entry["lang"]].append(entry)
        assert {"baseline-stub", "candidate-stub"}.issubset(entry["hypotheses"])

    for lang in ("kk", "ru", "kk-ru"):
        assert len(by_lang[lang]) >= 4, f"expected >=4 entries for {lang}"

    kk_text = " ".join(entry["reference"].lower() for entry in by_lang["kk"])
    for char in KAZAKH_LETTERS:
        assert char in kk_text, f"missing Kazakh letter {char!r} in kk fixtures"

    kk_ru_text = " ".join(entry["reference"] for entry in by_lang["kk-ru"])
    for term in ("KPI", "Bitrix24", "протокол"):
        assert term in kk_ru_text, f"missing domain term {term!r} in kk-ru fixtures"


def test_load_fixtures_filters_by_lang_and_per_lang_limit(tmp_path: Path) -> None:
    payload = [
        {"id": "kk-1", "lang": "kk", "reference": "бір", "hypotheses": {"m1": "бір"}},  # noqa: RUF001
        {"id": "kk-2", "lang": "kk", "reference": "екі", "hypotheses": {"m1": "екі"}},
        {"id": "ru-1", "lang": "ru", "reference": "один", "hypotheses": {"m1": "один"}},
        {"id": "ru-2", "lang": "ru", "reference": "два", "hypotheses": {"m1": "два"}},
        {"id": "mx-1", "lang": "kk-ru", "reference": "KPI есеп", "hypotheses": {"m1": "KPI есеп"}},
    ]
    path = _write_json(tmp_path, payload)

    filtered = load_fixtures(path, langs=["kk", "ru"], limit=1)
    assert [entry["id"] for entry in filtered] == ["kk-1", "ru-1"]


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"not": "a list"}, "JSON list"),
        ([{"id": "1", "lang": "kk", "reference": "сәлем"}], "hypotheses"),
        ([{"id": "1", "lang": "en", "reference": "hi", "hypotheses": {"m": "hi"}}], "Unsupported language"),
        ([{"id": "1", "lang": "kk", "reference": 123, "hypotheses": {"m": "hi"}}], "reference"),
        ([{"id": "1", "lang": "kk", "reference": "   ", "hypotheses": {"m": "hi"}}], "reference"),
        ([{"id": "1", "lang": "kk", "reference": "сәлем", "hypotheses": ["bad"]}], "hypotheses"),
        ([{"id": "1", "lang": "kk", "reference": "сәлем", "hypotheses": {"m": 42}}], "hypotheses"),
        ([{"id": "1", "lang": "kk", "reference": "сәлем", "hypotheses": {"  ": "hi"}}], "hypotheses"),
        ([{"id": "1", "lang": "kk", "reference": "сәлем", "hypotheses": {}}], "hypotheses"),
    ],
)
def test_load_fixtures_rejects_invalid_schema(tmp_path: Path, payload: object, match: str) -> None:
    path = _write_json(tmp_path, payload)
    with pytest.raises(ValueError, match=match):
        load_fixtures(path)


def test_score_fixtures_computes_per_model_lang_rates() -> None:
    entries = [
        {
            "id": "kk-1",
            "lang": "kk",
            "reference": "жиналыс ертең сағат онда",
            "hypotheses": {
                "baseline-stub": "жиналыс ертең сағат ертең",
                "candidate-stub": "жиналыс ертең сағат онда",
            },
        },
        {
            "id": "ru-1",
            "lang": "ru",
            "reference": "кот",
            "hypotheses": {
                "baseline-stub": "кит",
                "candidate-stub": "кот",
            },
        },
    ]

    rates = score_fixtures(entries)
    by_key = {(rate.model, rate.lang): rate for rate in rates}
    assert set(by_key) == {
        ("baseline-stub", "kk"),
        ("baseline-stub", "ru"),
        ("candidate-stub", "kk"),
        ("candidate-stub", "ru"),
    }
    assert by_key[("baseline-stub", "kk")].wer == pytest.approx(0.25)
    assert by_key[("baseline-stub", "ru")].cer == pytest.approx(1 / 3)
    assert by_key[("candidate-stub", "kk")].wer == 0.0
    assert by_key[("baseline-stub", "kk")].seconds_per_utterance == 0.0

    only_candidate = score_fixtures(entries, models=["candidate-stub"])
    assert {rate.model for rate in only_candidate} == {"candidate-stub"}


def test_render_fixture_report_marks_offline_and_includes_summary() -> None:
    entries = [
        {
            "id": "kk-1",
            "lang": "kk",
            "reference": "жиналыс ертең сағат онда",
            "hypotheses": {"baseline-stub": "жиналыс ертең сағат ертең"},
        },
        {
            "id": "ru-1",
            "lang": "ru",
            "reference": "кот",
            "hypotheses": {"baseline-stub": "кот"},
        },
    ]
    rates = score_fixtures(entries)
    report = render_fixture_report(rates, Path("backend/eval/fixtures/kk_asr_fixtures.json"))

    lower = report.lower()
    assert "offline" in lower
    assert "local fixture" in lower or "local-fixture" in lower
    assert "no model downloads" in lower
    assert "no paid calls" in lower
    assert "not published fleurs" in lower
    assert markdown_table(rates) in report
    assert "Overall" in report
    assert "baseline-stub" in report


def test_cli_fixtures_mode_runs_offline_and_writes_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out_path = tmp_path / "report.md"
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_asr_eval",
            "--fixtures",
            str(FIXTURES_PATH),
            "--out",
            str(out_path),
        ],
    )

    assert main() == 0
    captured = capsys.readouterr().out
    assert "| model | lang | n | WER | CER | sec/utt |" in captured
    assert "baseline-stub" in captured
    assert "candidate-stub" in captured
    assert "kk-ru" in captured
    assert out_path.exists()
    assert out_path.read_text(encoding="utf-8").strip() == captured.strip()


def test_score_fixtures_rejects_unknown_model_and_deduplicates() -> None:
    entries = [
        {
            "id": "kk-1",
            "lang": "kk",
            "reference": "қол хат",
            "hypotheses": {"baseline-stub": "кол хат"},
        }
    ]
    with pytest.raises(ValueError, match="Unknown model"):
        score_fixtures(entries, models=["baseline-stub", "missing-model"])

    deduped = score_fixtures(entries, models=["baseline-stub", "baseline-stub"])
    assert len(deduped) == 1
    assert deduped[0].count == 1


def test_score_fixtures_scores_kk_ru_and_kazakh_diacritics() -> None:
    entries = [
        {
            "id": "mx-1",
            "lang": "kk-ru",
            "reference": "KPI есеп",
            "hypotheses": {"m": "КРI есеп"},  # noqa: RUF001
        },
        {
            "id": "kk-1",
            "lang": "kk",
            "reference": "Қол хат",
            "hypotheses": {"m": "Кол хат"},
        },
    ]
    by_lang = {rate.lang: rate for rate in score_fixtures(entries)}
    assert by_lang["kk-ru"].wer == pytest.approx(0.5)
    assert by_lang["kk-ru"].cer == pytest.approx(2 / 7)
    assert by_lang["kk"].wer == pytest.approx(0.5)
    assert by_lang["kk"].cer == pytest.approx(1 / 6)


def test_render_fixture_report_uses_utterance_weighted_overall_mean() -> None:
    entries = [
        {"id": "kk-1", "lang": "kk", "reference": "қол хат", "hypotheses": {"m": "қол хат"}},
        {"id": "kk-2", "lang": "kk", "reference": "қол хат", "hypotheses": {"m": "қол хат"}},
        {"id": "ru-1", "lang": "ru", "reference": "кот", "hypotheses": {"m": "кит"}},
    ]
    rates = score_fixtures(entries)
    report = render_fixture_report(rates, Path("fixtures.json"))
    # Utterance-weighted: (0 + 0 + 1) / 3 = 0.333 WER, (0 + 0 + 1/3) / 3 = 0.111 CER.
    # Unweighted mean of lang rows would have been 0.500 WER / 0.167 CER.
    assert "| m | 3 | 0.333 | 0.111 |" in report


def test_cli_fixtures_unknown_model_exits_2_without_writing_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_path = tmp_path / "should_not_exist.md"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_asr_eval",
            "--fixtures",
            str(FIXTURES_PATH),
            "--models",
            "nonexistent-model",
            "--out",
            str(out_path),
        ],
    )
    assert main() == 2
    assert not out_path.exists()


def test_cli_fixtures_empty_filtered_entries_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_kk = _write_json(
        tmp_path,
        [{"id": "kk-1", "lang": "kk", "reference": "сәлем", "hypotheses": {"m": "сәлем"}}],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_asr_eval", "--fixtures", str(only_kk), "--langs", "ru"],
    )
    assert main() == 2
