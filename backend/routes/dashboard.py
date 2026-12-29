"""Executive command centre: aggregate stats over the whole org.

Every number here is computed from the same queries the drill-through pages
use, and every number ships with the query params that reproduce it. That is
the design constraint: a dashboard figure a reader cannot get behind is a
number they have to take on faith, and this product exists to stop people
taking claims on faith.

So each stat carries a ``link`` — the path and filter that returns exactly the
rows counted. If the count and the list ever disagree, the bug is visible
rather than silent.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..ai import router as ai_router
from ..database import (
    Commitment,
    Decision,
    Evidence,
    Meeting,
    Risk,
    User,
)
from ..live.translate import get_translator
from ..meetings.commitments import list_commitments
from ..meetings.redaction import redact_for_egress
from ..meetings.scope import resolve_org
from .scoping import request_db as get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

DEFAULT_PERIOD_DAYS = 90

# Decision statuses grouped for the headline counters.
APPROVED = frozenset({"agreed"})
PENDING = frozenset({"proposed", "deferred"})
REVERSED = frozenset({"reversed", "superseded"})

# Risk severities worth surfacing on a board dashboard.
TOP_RISK_SEVERITIES = ("critical", "high")

MAX_PEOPLE = 5
MAX_RISKS = 5
SUPPORTED_LANGS = frozenset({"en", "ru", "kk"})
TRANSLATION_TIMEOUT_S = 3.0
FAILURE_CACHE_TTL_S = 60.0
_MAX_TRANSLATION_CACHE = 512
# Maps (redacted_title, source_lang, target_lang) -> (translation_or_none, expires_at_monotonic_or_none).
_RISK_TRANSLATION_CACHE: dict[tuple[str, str, str], tuple[str | None, float | None]] = {}


def clear_risk_translation_cache() -> None:
    """Clear the in-process risk-title translation cache."""
    _RISK_TRANSLATION_CACHE.clear()


def _store_translation(key: tuple[str, str, str], value: str | None) -> None:
    if len(_RISK_TRANSLATION_CACHE) >= _MAX_TRANSLATION_CACHE:
        _RISK_TRANSLATION_CACHE.clear()
    expires_at = None if value is not None else time.monotonic() + FAILURE_CACHE_TTL_S
    _RISK_TRANSLATION_CACHE[key] = (value, expires_at)


def _translator_host(translator) -> str | None:
    if getattr(translator, "name", None) == "google_translate":
        return "translation.googleapis.com"
    provider = getattr(translator, "_provider", None)
    if provider is not None:
        return ai_router._provider_host(provider)
    return None


def _normalize_lang(value: str | None) -> str | None:
    if not value:
        return None
    base = value.strip().split("-", 1)[0].split("_", 1)[0].lower()
    return base or None


class StatLink(BaseModel):
    """Where to go to see the rows behind a number.

    ``path`` plus ``query`` must return exactly what was counted. This is what
    makes a stat auditable rather than decorative.
    """

    path: str
    query: dict[str, str] = {}


class Stat(BaseModel):
    label: str
    value: int
    link: StatLink
    tone: str = "neutral"  # neutral | good | warn | destructive


def _toned(label: str, value: int, tone: str, link: StatLink) -> Stat:
    """A stat whose colour reflects whether there is anything to react to.

    Zero is always neutral. "Reversed: 0" painted in alarm-red trains a reader
    to ignore the colour, which costs the one time it is 3.
    """
    return Stat(label=label, value=value, tone=tone if value else "neutral", link=link)


class PersonActivity(BaseModel):
    person_id: str
    name: str | None = None
    meetings: int = 0
    decisions: int = 0
    commitments: int = 0
    total: int = 0
    link: StatLink


class RiskSummary(BaseModel):
    id: str
    title: str
    severity: str | None = None
    meeting_id: str | None = None
    meeting_title: str | None = None
    evidence_id: str | None = None
    start_ms: int | None = None
    verification_status: str | None = None
    source_language: str | None = None
    title_translation: str | None = None
    title_translation_language: str | None = None


async def _translate_risk_titles(risks: list[RiskSummary], target_lang: str, org_id: str) -> None:
    """Populate reader-language translations without mutating original risk titles."""
    pending: list[tuple[RiskSummary, str, tuple[str, str, str]]] = []
    for risk in risks:
        if not risk.title or risk.source_language == target_lang:
            continue
        redacted = redact_for_egress(risk.title)
        cache_key = (redacted, risk.source_language or "", target_lang)
        if cache_key in _RISK_TRANSLATION_CACHE:
            cached, expires_at = _RISK_TRANSLATION_CACHE[cache_key]
            if expires_at is None or time.monotonic() < expires_at:
                if cached:
                    risk.title_translation = cached
                    risk.title_translation_language = target_lang
                continue
            del _RISK_TRANSLATION_CACHE[cache_key]
        pending.append((risk, redacted, cache_key))

    if not pending:
        return

    try:
        translator = get_translator()
    except Exception as exc:
        logger.warning("Risk title translator unavailable (%s)", type(exc).__name__)
        for _, _, cache_key in pending:
            _store_translation(cache_key, None)
        return

    try:
        ai_router.enforce("translate", _translator_host(translator), org_id=org_id)
    except ai_router.PolicyError as exc:
        logger.warning("Risk title translation blocked by policy: %s", exc)
        return

    async def _translate_one(risk: RiskSummary, redacted: str, cache_key: tuple[str, str, str]) -> None:
        try:
            translated_map = await translator.translate(
                redacted,
                source=risk.source_language,
                targets=[target_lang],
                context=[],
            )
        except Exception as exc:
            logger.warning("Risk title translation failed for %s (%s)", risk.id, type(exc).__name__)
            _store_translation(cache_key, None)
            return
        translated = (translated_map.get(target_lang) or "").strip()
        if not translated:
            _store_translation(cache_key, None)
            return
        _store_translation(cache_key, translated)
        risk.title_translation = translated
        risk.title_translation_language = target_lang

    try:
        await asyncio.wait_for(
            asyncio.gather(*(_translate_one(r, text, key) for r, text, key in pending), return_exceptions=True),
            timeout=TRANSLATION_TIMEOUT_S,
        )
    except TimeoutError:
        logger.warning("Risk title translation timed out after %.2fs", TRANSLATION_TIMEOUT_S)
        for _, _, cache_key in pending:
            if cache_key not in _RISK_TRANSLATION_CACHE:
                _store_translation(cache_key, None)


class ExtractionQuality(BaseModel):
    """Aggregate confidence across everything extracted in the period.

    Surfaces what the verifier already computed. No new scoring — the numbers
    are counts of existing verification statuses, and ``low_confidence`` plus
    ``unsupported`` are reported rather than folded into a single score that
    would hide them.
    """

    total_items: int = 0
    verified: int = 0
    low_confidence: int = 0
    unsupported: int = 0
    unverified: int = 0
    # verified / total. None when nothing has been extracted — a rate over zero
    # items is not a rate.
    verified_rate: float | None = None
    mean_confidence: float | None = None
    # True when the verifier has not run on some items, so the picture is
    # incomplete rather than clean.
    has_unverified: bool = False
    link: StatLink


class DashboardOut(BaseModel):
    org_id: str
    period_days: int
    period_start: str
    meetings_in_period: int
    decisions_approved: Stat
    decisions_pending: Stat
    decisions_reversed: Stat
    overdue_commitments: Stat
    open_risks: Stat
    top_risks: list[RiskSummary] = []
    most_active_people: list[PersonActivity] = []
    extraction_quality: ExtractionQuality


@router.get("", response_model=DashboardOut)
async def get_dashboard(
    org_id: str | None = Query(None),
    period_days: int = Query(DEFAULT_PERIOD_DAYS, ge=1, le=3650),
    lang: str | None = Query(None, max_length=20),
    db: Session = Depends(get_db),
) -> DashboardOut:
    """Aggregate stats for the executive dashboard.

    Every counter is paired with the link that reproduces it, so no figure is
    a dead end.
    """
    organization = resolve_org(db, db.info["actor"].org_id, org_id)
    target_lang = _normalize_lang(lang)
    if lang is not None and target_lang not in SUPPORTED_LANGS:
        raise HTTPException(status_code=422, detail="lang must be one of: en, kk, ru")
    cutoff = datetime.now(UTC) - timedelta(days=period_days)

    meetings = db.query(Meeting).filter(Meeting.org_id == organization.id, Meeting.created_at >= cutoff).all()
    meeting_ids = [m.id for m in meetings]
    meeting_titles = {m.id: m.title for m in meetings}
    meeting_languages = {m.id: _normalize_lang(m.language) for m in meetings}

    decisions = db.query(Decision).filter(Decision.meeting_id.in_(meeting_ids)).all() if meeting_ids else []

    def decision_stat(label: str, statuses: frozenset[str], tone: str) -> Stat:
        return _toned(
            label,
            sum(1 for d in decisions if (d.status or "") in statuses),
            tone,
            StatLink(
                path="/decisions",
                query={"status": ",".join(sorted(statuses)), "period_days": str(period_days)},
            ),
        )

    overdue = list_commitments(db, org_id=organization.id, overdue=True, limit=500)

    risks = db.query(Risk).filter(Risk.meeting_id.in_(meeting_ids)).all() if meeting_ids else []
    open_risks = [r for r in risks if (r.status or "open") not in ("closed", "mitigated")]
    ranked_risks = sorted(
        open_risks,
        key=lambda r: (
            TOP_RISK_SEVERITIES.index(r.severity) if r.severity in TOP_RISK_SEVERITIES else 99,
            r.title or "",
        ),
    )

    top_risks = []
    for risk in ranked_risks[:MAX_RISKS]:
        evidence = risk.evidence
        top_risks.append(
            RiskSummary(
                id=risk.id,
                title=risk.title or "",
                severity=risk.severity,
                meeting_id=risk.meeting_id,
                meeting_title=meeting_titles.get(risk.meeting_id),
                evidence_id=evidence.id if evidence else None,
                start_ms=evidence.start_ms if evidence else None,
                verification_status=risk.verification_status,
                source_language=meeting_languages.get(risk.meeting_id),
            )
        )

    if target_lang and top_risks:
        await _translate_risk_titles(top_risks, target_lang, organization.id)

    # -- most active people ------------------------------------------------
    people = {u.id: u for u in db.query(User).filter(User.org_id == organization.id).all()}
    activity: dict[str, dict[str, int]] = {pid: {"meetings": 0, "decisions": 0, "commitments": 0} for pid in people}

    # Meetings attended, inferred from speaker rows resolved to a user.
    from ..database import Speaker

    if meeting_ids:
        for speaker in db.query(Speaker).filter(Speaker.meeting_id.in_(meeting_ids)).all():
            if speaker.user_id in activity:
                activity[speaker.user_id]["meetings"] += 1
        for decision in decisions:
            if decision.decision_maker_id in activity:
                activity[decision.decision_maker_id]["decisions"] += 1
        for commitment in db.query(Commitment).filter(Commitment.meeting_id.in_(meeting_ids)).all():
            if commitment.committer_id in activity:
                activity[commitment.committer_id]["commitments"] += 1

    most_active = sorted(
        (
            PersonActivity(
                person_id=pid,
                name=people[pid].full_name or people[pid].email,
                meetings=counts["meetings"],
                decisions=counts["decisions"],
                commitments=counts["commitments"],
                total=sum(counts.values()),
                link=StatLink(path=f"/people/{pid}/commitments"),
            )
            for pid, counts in activity.items()
        ),
        key=lambda person: person.total,
        reverse=True,
    )
    most_active = [person for person in most_active if person.total > 0][:MAX_PEOPLE]

    # -- extraction quality ------------------------------------------------
    evidence_rows = db.query(Evidence).filter(Evidence.meeting_id.in_(meeting_ids)).all() if meeting_ids else []
    counts = {"verified": 0, "low_confidence": 0, "unsupported": 0, "unverified": 0}
    confidences = []
    for row in evidence_rows:
        counts[row.verification_status] = counts.get(row.verification_status, 0) + 1
        if row.confidence is not None:
            confidences.append(row.confidence)

    total_items = len(evidence_rows)
    quality = ExtractionQuality(
        total_items=total_items,
        verified=counts.get("verified", 0),
        low_confidence=counts.get("low_confidence", 0),
        unsupported=counts.get("unsupported", 0),
        unverified=counts.get("unverified", 0),
        verified_rate=(round(counts.get("verified", 0) / total_items, 4) if total_items else None),
        mean_confidence=(round(sum(confidences) / len(confidences), 4) if confidences else None),
        has_unverified=counts.get("unverified", 0) > 0,
        link=StatLink(path="/quality", query={"period_days": str(period_days)}),
    )

    return DashboardOut(
        org_id=organization.id,
        period_days=period_days,
        period_start=cutoff.isoformat(),
        meetings_in_period=len(meetings),
        decisions_approved=decision_stat("Approved", APPROVED, "good"),
        decisions_pending=decision_stat("Pending", PENDING, "warn"),
        decisions_reversed=decision_stat("Reversed", REVERSED, "destructive"),
        overdue_commitments=_toned(
            "Overdue commitments",
            len(overdue),
            "destructive",
            StatLink(path="/commitments", query={"overdue": "true"}),
        ),
        open_risks=_toned(
            "Open risks",
            len(open_risks),
            "warn",
            StatLink(path="/risks", query={"period_days": str(period_days)}),
        ),
        top_risks=top_risks,
        most_active_people=most_active,
        extraction_quality=quality,
    )
