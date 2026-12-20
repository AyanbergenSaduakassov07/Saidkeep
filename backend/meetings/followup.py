# ruff: noqa: RUF001
"""Follow-up agent: draft a letter to the counterparty after a negotiation; it is sent only once a human approves.

The draft is an ``Approval`` (artifact_type ``followup``) so the existing review/approve routes gate it.
``send`` claims the unique ``sent`` agent run first, then delivers over SMTP (``SAIDKEEP_SMTP_*``, shared with
magic links); a failed delivery releases the claim so the send can be retried.
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from datetime import UTC, datetime
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import Approval, ApprovalState, Meeting
from ..database.models import AgentRun, AgreedPointSet
from . import agent_runs, approvals, entities
from .redaction import redact_for_egress

logger = logging.getLogger(__name__)

ARTIFACT = "followup"
AGENT = "followup"
LANGUAGES = ("en", "ru", "kk")
LLM_MAX_TOKENS = 700
AI_LABEL = {
    "en": "AI-generated draft. A person reviews and approves it before it is sent.",
    "ru": "Черновик составлен ИИ. Перед отправкой его проверяет и одобряет человек.",
    "kk": "Жобаны жасанды интеллект дайындады. Жіберер алдында адам тексеріп, бекітеді.",
}
HEADINGS = {
    "en": ("Dear {name},", 'Thank you for the meeting "{title}". Points we agreed:', "Open commitments:"),
    "ru": (
        "Уважаемые коллеги из {name},",
        "Благодарим за встречу «{title}». Согласованные пункты:",
        "Открытые обязательства:",
    ),
    "kk": ("Құрметті {name} өкілдері,", "«{title}» кездесуі үшін рақмет. Келісілген тармақтар:", "Ашық міндеттемелер:"),
}
_SYSTEM = (
    "You write a short, polite business follow-up letter body from the facts given. Use only those facts: "
    "no new figures, dates or promises. Output the body only, no greeting, no signature."
)


class FollowupError(ValueError):
    """The request is not valid or the draft is not in a sendable state."""


class FollowupNotFoundError(FollowupError):
    """Unknown meeting, counterparty or follow-up draft."""


class FollowupUnavailableError(FollowupError):
    """No SMTP relay is configured."""


class FollowupDeliveryError(FollowupError):
    """The SMTP relay refused or could not be reached."""


def validate_smtp_config() -> None:
    """Fail fast at startup on a half-set SMTP config. Nothing set means sending is simply unavailable."""
    if not (os.environ.get("SAIDKEEP_SMTP_HOST") or os.environ.get("SAIDKEEP_SMTP_FROM")):
        return
    if not (os.environ.get("SAIDKEEP_SMTP_HOST") and os.environ.get("SAIDKEEP_SMTP_FROM")):
        raise ValueError("Set both SAIDKEEP_SMTP_HOST and SAIDKEEP_SMTP_FROM, or neither.")
    if bool(os.environ.get("SAIDKEEP_SMTP_USER")) != bool(os.environ.get("SAIDKEEP_SMTP_PASSWORD")):
        raise ValueError("Configure both SAIDKEEP_SMTP_USER and SAIDKEEP_SMTP_PASSWORD, or neither.")
    if (
        not os.environ.get("SAIDKEEP_SMTP_PORT", "465").isdigit()
        or not 1 <= int(os.environ.get("SAIDKEEP_SMTP_PORT", "465")) <= 65535
    ):
        raise ValueError("SAIDKEEP_SMTP_PORT must be between 1 and 65535.")


def _deliver(to: str, text: str) -> None:
    """Port 465 is implicit TLS; any other port must upgrade with STARTTLS (never plaintext)."""
    message = EmailMessage()
    message["From"] = os.environ["SAIDKEEP_SMTP_FROM"]
    message["To"] = to
    message["Subject"] = "Meeting follow-up"
    message.set_content(text)
    host, port = os.environ["SAIDKEEP_SMTP_HOST"], int(os.environ.get("SAIDKEEP_SMTP_PORT", "465"))
    context = ssl.create_default_context()  # verifies the server certificate and hostname
    client = (
        smtplib.SMTP_SSL(host, port, timeout=10, context=context)
        if port == 465
        else smtplib.SMTP(host, port, timeout=10)
    )
    with client as smtp:
        if port != 465:
            smtp.starttls(context=context)
        if username := os.environ.get("SAIDKEEP_SMTP_USER"):
            smtp.login(username, os.environ["SAIDKEEP_SMTP_PASSWORD"])
        smtp.send_message(message)


def _facts(db: Session, org_id: str, meeting_id: str, entity_id: str, language: str) -> tuple[list[str], list[str]]:
    sets = db.scalars(
        select(AgreedPointSet).where(AgreedPointSet.meeting_id == meeting_id, AgreedPointSet.org_id == org_id)
    )
    points = [
        p["text"].get(language) or p["text"].get("en") or next(iter(p["text"].values())) for s in sets for p in s.points
    ]
    open_commitments = [r.text for r in entities.dossier(db, org_id, entity_id).open_records if r.kind == "commitment"]
    return points, open_commitments


def _template(language: str, name: str, title: str, points: list[str], commitments: list[str]) -> str:
    _, intro, open_head = HEADINGS[language]
    lines = [intro.format(title=title), *[f"- {p}" for p in points]]
    if commitments:
        lines += ["", open_head, *[f"- {c}" for c in commitments]]
    return "\n".join(lines)


async def _body(language: str, facts_text: str, fallback: str, provider) -> str:
    """LLM wording of the letter body; any provider failure falls back to the plain template."""
    try:
        if provider is None:
            from ..ai import get_llm_provider

            provider = get_llm_provider()
        prompt = f"Write the letter body in the language with ISO code '{language}'.\n\n{redact_for_egress(facts_text)}"
        return (await provider.generate(prompt, system=_SYSTEM, max_tokens=LLM_MAX_TOKENS)).text.strip() or fallback
    except Exception as exc:  # providers raise many types; the template is a safe substitute
        logger.warning("Follow-up wording unavailable, using template: %s", exc)
        return fallback


async def draft(db: Session, org_id: str, meeting_id: str, entity_id: str, language: str, *, provider=None) -> Approval:
    """Store an AI-labelled draft letter for human review. Nothing is sent."""
    if language not in LANGUAGES:
        raise FollowupError(f"Language must be one of {', '.join(LANGUAGES)}")
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id, Meeting.org_id == org_id))
    if meeting is None:
        raise FollowupNotFoundError("Meeting not found")
    entity = next((e for e in entities.list_entities(db, org_id) if e.id == entity_id), None)
    if entity is None:
        raise FollowupNotFoundError("Counterparty not found")
    points, commitments = _facts(db, org_id, meeting_id, entity_id, language)
    if not points and not commitments:
        raise FollowupError("Nothing to follow up: no agreed points or open commitments")
    fallback = _template(language, entity.name, meeting.title or "", points, commitments)
    facts = "\n".join(["Agreed points:", *points, "Open commitments:", *commitments])
    body = await _body(language, facts, fallback, provider)
    greeting = HEADINGS[language][0].format(name=entity.name)
    text = f"[{AI_LABEL[language]}]\n\n{greeting}\n\n{body}"
    row = approvals.save_draft(db, org_id, f"{meeting_id}:{entity_id}", text, language=language, artifact_type=ARTIFACT)
    agent_runs.record_run(db, org_id, AGENT, "drafted", trigger_kind="meeting", trigger_id=meeting_id)
    db.commit()
    return row


def _sent_run(db: Session, approval_id: str) -> AgentRun | None:
    return db.scalar(
        select(AgentRun)
        .where(AgentRun.agent == AGENT, AgentRun.action == "sent", AgentRun.trigger_id == approval_id)
        .order_by(AgentRun.created_at, AgentRun.id)
    )


def send(db: Session, approval_id: str, to: str) -> dict:
    """Email an approved draft once. The unique ``sent`` run is claimed before delivery, so a repeat or
    concurrent call returns the same message without a second email."""
    row = db.get(Approval, approval_id)
    if row is None or row.artifact_type != ARTIFACT:
        raise FollowupNotFoundError("Follow-up draft not found")
    if row.state not in (ApprovalState.APPROVED.value, ApprovalState.SIGNED.value) or not approvals.verify(row):
        raise FollowupError("The follow-up must be approved by a person before it is sent")
    prior = _sent_run(db, approval_id)
    if prior is None:
        if not (os.environ.get("SAIDKEEP_SMTP_HOST") and os.environ.get("SAIDKEEP_SMTP_FROM")):
            raise FollowupUnavailableError("Email is not configured on this server")
        claim = agent_runs.record_run(
            db, row.org_id, AGENT, "sent", trigger_kind="approval", trigger_id=approval_id, approver_id=row.approver_id
        )
        try:
            db.commit()
        except IntegrityError:  # a concurrent sender holds the unique "sent" slot; it delivers, we do not
            db.rollback()
            prior = _sent_run(db, approval_id)
            if prior is None:
                raise
        else:
            try:
                _deliver(to, row.text)
            except Exception as exc:  # any failure must release the claim, or later calls report a false 'sent'
                logger.warning("Follow-up %s not delivered: %s", approval_id, exc)
                # shortcut: the one delete in append-only agent_runs (a claim with no delivery), so a retry can
                # claim again; a crash between claim and delivery leaves a stuck claim. Upgrade: a "sending" state.
                db.delete(claim)
                db.commit()
                raise FollowupDeliveryError("The email could not be delivered; try again later") from exc
            prior = claim
    sent_at = prior.created_at or datetime.now(UTC)
    return {
        "approval_id": row.id,
        "language": row.language,
        "message": row.text,
        "sent_at": sent_at,
        "approved_by": row.approver_name,
    }
