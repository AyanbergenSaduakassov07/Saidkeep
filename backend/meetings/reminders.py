"""Deliver each chaser stage once per recipient and configured channel."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial

import httpx
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session

from ..connectors.base import ConnectorError
from ..connectors.bitrix24 import ORG_SETTING, Bitrix24, check_webhook_host
from ..database import ActionItem, Meeting, Organization, User, new_session
from ..database.models import ReminderChannel, ReminderDelivery, ReminderSent, TelegramLink
from . import agent_runs, ledger
from .accounts import OrgUser, _actor
from .followup import SMTPDeliveryError, send_smtp, smtp_configured
from .scope import scoped_session
from .telegram_bot import MY_KINDS, TelegramAPI

logger = logging.getLogger(__name__)

NEW, SOON, TODAY, OVERDUE, ESC_OFFICER, ESC_CHAIR = range(6)
LABELS = {
    "en": ("New assignment", "Due in 2 days", "Due today", "Overdue", "Escalation, overdue", "due", "owner", "Done"),
    "ru": (
        "Новое поручение",
        "Срок через 2 дня",
        "Срок сегодня",
        "Просрочено",
        "Эскалация просрочки",
        "срок",
        "исполнитель",
        "Готово",
    ),
    "kk": (
        "Жаңа тапсырма",
        "Мерзімі 2 күннен кейін",
        "Мерзімі бүгін",
        "Мерзімі өтті",
        "Мерзімі өткен тапсырма",
        "мерзімі",
        "орындаушы",
        "Орындалды",
    ),
}
SOON_DAYS = 2
NEW_WITHIN = timedelta(days=1)
OFFICER_AFTER_DAYS, CHAIR_AFTER_DAYS = 1, 3
RESERVED_FOR = timedelta(minutes=10)  # longer than any connect and lookup, shorter than the 15-minute tick


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def stage_for(record: ledger.RecordView, now: datetime) -> int | None:
    """The reminder stage a record is in right now, or None when nothing is worth sending."""
    due = _parse(record.due_date)
    if due is not None:
        days = (due.date() - now.date()).days
        if days < 0:
            return OVERDUE
        if days == 0:
            return TODAY
        if days <= SOON_DAYS:
            return SOON
    created = _parse(record.created_at)
    return NEW if created is not None and now - created <= NEW_WITHIN else None


@dataclass(frozen=True)
class Notice:
    record_id: str
    kind: str
    stage: int
    subject: str
    text: str
    buttons: list[list[tuple[str, str]]] | None = None


@dataclass(frozen=True)
class Channels:
    telegram: TelegramAPI | None
    email: bool
    bitrix: Bitrix24 | None
    down: set[str] = field(default_factory=set)  # channels that failed this tick, shared across orgs
    record_only: bool = False  # claim without sending: the baseline when a channel is first enabled


def _labels(db: Session, org_id: str, meeting_id: str | None) -> tuple[str, ...]:
    language = db.query(Meeting.language).filter_by(org_id=org_id, id=meeting_id).scalar() if meeting_id else None
    return LABELS.get(language, LABELS["en"])


def _claim(db: Session, user: User, notice: Notice, channel: str, *, settled: bool) -> Query | None:
    """Reserve this delivery and return a query matching only our reservation, or None when it is taken.

    ``settled`` records it as already sent.
    """
    if channel == "telegram":
        legacy = (
            db.query(ReminderSent)
            .join(User, User.id == ReminderSent.user_id)
            .filter(User.org_id == user.org_id)
            .filter(ReminderSent.user_id == user.id, ReminderSent.record_id == notice.record_id)
            .one_or_none()
        )
        if legacy and legacy.stage >= notice.stage:
            return None
    key = dict(org_id=user.org_id, user_id=user.id, record_id=notice.record_id, channel=channel)
    claims, now = db.query(ReminderDelivery).filter_by(**key), datetime.now(UTC)
    reserved, claimed_at = ReminderDelivery.submitted_at.is_(None), ReminderDelivery.claimed_at
    abandoned = now - RESERVED_FOR
    held = claims.filter(or_(~reserved, claimed_at.is_(None), claimed_at >= abandoned))
    if held.filter(ReminderDelivery.stage >= notice.stage).first() is not None:
        return None
    claims.filter(reserved, claimed_at < abandoned).delete()  # a worker died before submitting these
    db.add(ReminderDelivery(**key, stage=notice.stage, claimed_at=now, submitted_at=now if settled else None))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if db.query(ReminderDelivery).filter_by(**key, stage=notice.stage).first() is None:
            raise
        return None
    return claims.filter_by(stage=notice.stage, claimed_at=now)


def _submit(db: Session, claim: Query) -> None:
    """Called right before the irreversible provider request; from here on a lost worker is never retried."""
    marked = claim.filter(ReminderDelivery.submitted_at.is_(None)).update({"submitted_at": datetime.now(UTC)})
    db.commit()
    if not marked:
        raise RuntimeError("another worker took over this reservation")


def _attempt(
    db: Session,
    channels: Channels,
    user: User,
    notice: Notice,
    channel: str,
    send: Callable[[Callable[[], None]], bool | None],
) -> int:
    # one Bitrix24 portal per org; the SMTP relay and the bot are shared by all of them
    breaker = f"{channel}:{user.org_id}" if channel == "bitrix24" else channel
    if breaker in channels.down:
        return 0
    claim = _claim(db, user, notice, channel, settled=channels.record_only)
    if claim is None or channels.record_only:
        return 0
    down = False
    try:
        delivered = send(partial(_submit, db, claim)) is not False
    except SMTPDeliveryError as exc:
        delivered, retry, down = False, not (exc.ambiguous or exc.permanent), exc.down
    except ConnectorError as exc:
        delivered, retry, down = False, not exc.ambiguous, exc.unreachable
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code  # a 5xx is retried: a rare duplicate beats a lost reminder
        delivered, retry, down = False, status != 408, status >= 500 or status == 408
    except httpx.TransportError as exc:
        delivered, retry, down = False, isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)), True
    except Exception:  # isolate channel adapters and never log exception text that may contain credentials
        db.rollback()
        delivered, retry = False, claim.filter(ReminderDelivery.submitted_at.is_(None)).first() is not None
    else:
        if delivered:
            action = LABELS["en"][notice.stage] if notice.stage <= OVERDUE else "escalation"
            agent_runs.record_run(
                db,
                user.org_id,
                "chaser",
                action,
                trigger_kind=notice.kind,
                trigger_id=notice.record_id,
                target_user_id=user.id,
            )
            db.commit()
            return 1
        claim.delete()
        db.commit()
        return 0

    logger.warning("Chaser %s delivery failed for record %s (retry=%s)", channel, notice.record_id, retry)
    if down:
        channels.down.add(breaker)
        logger.warning("Chaser %s is failing; skipping it for the rest of this tick", breaker)
    # shortcut: ambiguous or interrupted sends keep their claim, add provider reconciliation before retrying them.
    if retry:
        claim.delete()
    else:  # settle it, or a refusal before submission would look like an abandoned reservation
        claim.update({"submitted_at": datetime.now(UTC)})
    db.commit()
    return 0


def _notify(db: Session, channels: Channels, user: User, chat: str | None, notice: Notice) -> int:
    sent = 0
    if channels.telegram is not None and chat is not None:

        def send_telegram(before_submit: Callable[[], None]) -> None:
            before_submit()
            channels.telegram.send_message(chat, notice.text, notice.buttons)

        sent += _attempt(db, channels, user, notice, "telegram", send_telegram)
    if channels.email and user.email:
        sent += _attempt(
            db, channels, user, notice, "email", partial(send_smtp, user.email, notice.subject, notice.text)
        )
    if channels.bitrix is not None and user.email:
        send = partial(channels.bitrix.send_reminder, user.email, notice.text)
        sent += _attempt(db, channels, user, notice, "bitrix24", send)
    return sent


def _org_channels(stack: ExitStack, api: TelegramAPI | None, settings: dict | None, down: set[str]) -> Channels:
    bitrix = None
    url = (settings or {}).get(ORG_SETTING)
    if isinstance(url, str) and (url := url.strip()):
        try:
            check_webhook_host(url)
            bitrix = Bitrix24(url)
            stack.callback(bitrix.close)
        except (ConnectorError, ValueError):
            logger.warning("Chaser could not configure the organization's Bitrix24 connector")
    return Channels(api, smtp_configured(), bitrix, down)


def _baseline(db: Session, org_id: str, channels: Channels, users: dict[str, User], now: datetime) -> None:
    """Record the current stages as delivered for a newly enabled channel, so its backlog is never sent.

    Telegram is excluded: it was live before delivery claims existed, and ``reminders_sent`` covers it.
    """
    enabled = {"email": channels.email, "bitrix24": channels.bitrix is not None}
    known = {row.channel for row in db.query(ReminderChannel).filter_by(org_id=org_id)}
    new = {name for name, on in enabled.items() if on and name not in known}
    if not new:
        return
    silent = replace(
        channels,
        telegram=None,
        email="email" in new,
        bitrix=channels.bitrix if "bitrix24" in new else None,
        down=set(),
        record_only=True,
    )
    for process in (_remind, _escalate):
        process(db, silent, users, {}, now)
    db.add_all(ReminderChannel(org_id=org_id, channel=name) for name in new)
    db.commit()


def _run(api: TelegramAPI | None, now: datetime, process: Callable, down: set[str] | None) -> int:
    down = set() if down is None else down
    with new_session() as db:
        orgs = db.query(Organization.id, Organization.settings).filter(Organization.is_active.is_(True)).all()
    sent = 0
    for org_id, settings in orgs:
        with ExitStack() as stack, scoped_session(OrgUser(org_id)) as db:
            channels = _org_channels(stack, api, settings, down)
            chats = {}
            if api is not None:
                links = db.query(TelegramLink).filter_by(org_id=org_id).order_by(TelegramLink.created_at)
                chats = {link.user_id: link.chat_id for link in links}
            if chats or channels.email or channels.bitrix:
                users = {user.id: user for user in db.query(User).filter_by(org_id=org_id)}
                _baseline(db, org_id, channels, users, now)
                sent += process(db, channels, users, chats, now)
    return sent


def _remind(db: Session, channels: Channels, users: dict[str, User], chats: dict[str, str], now: datetime) -> int:
    sent = 0
    for user in users.values():
        chat = chats.get(user.id)
        if not user.is_active or not (chat or (user.email and (channels.email or channels.bitrix))):
            continue
        with scoped_session(_actor(user)) as scoped:
            records = ledger.list_records(scoped, user.org_id, kinds=MY_KINDS, owner_id=user.id, limit=None, now=now)
            for record in records:
                if record.status not in ledger.OPEN_STATUSES[record.kind] or (stage := stage_for(record, now)) is None:
                    continue
                labels = _labels(scoped, user.org_id, record.meeting_id)
                subject = labels[stage]
                due = f" · {labels[5]} {record.due_date[:10]}" if record.due_date else ""
                text = f"{subject}: {record.text[:140]}{due}"
                buttons = None
                if record.kind != "commitment":
                    buttons = [[(labels[7], f"done:{record.kind}:{record.id}")]]
                notice = Notice(record.id, record.kind, stage, subject, text, buttons)
                sent += _notify(db, channels, user, chat, notice)
    return sent


def send_reminders(api: TelegramAPI | None, now: datetime | None = None, *, down: set[str] | None = None) -> int:
    """Push the current stage of each assignee's open records. Return successful channel deliveries."""
    return _run(api, now or datetime.now(UTC), _remind, down)


def _escalation_targets(item: ActionItem, owner: User, now: datetime) -> list[tuple[str, int]]:
    days = (now.date() - item.due_date.date()).days
    targets = []
    if days >= OFFICER_AFTER_DAYS and item.assigned_by_id and item.assigned_by_id != owner.id:
        targets.append((item.assigned_by_id, ESC_OFFICER))
    if days >= CHAIR_AFTER_DAYS and owner.manager_id and owner.manager_id != item.assigned_by_id:
        targets.append((owner.manager_id, ESC_CHAIR))
    return targets


def _overdue(db: Session, now: datetime) -> list[ActionItem]:
    statuses = set(ledger.OPEN_STATUSES["action_item"]) | set(ledger.OPEN_STATUSES["poruchenie"])
    return (
        db.query(ActionItem)
        .filter(
            ActionItem.org_id == db.info["actor"].org_id, ActionItem.status.in_(statuses), ActionItem.due_date < now
        )
        .all()
    )


def _escalate(db: Session, channels: Channels, users: dict[str, User], chats: dict[str, str], now: datetime) -> int:
    sent = 0
    org_id = db.info["actor"].org_id
    visible: dict[str, set[str]] = {}  # recipient -> overdue records their own scope lets them read
    for item in _overdue(db, now):
        owner = users.get(item.assignee_id)
        if owner is None:
            continue
        labels = _labels(db, org_id, item.meeting_id)
        text = f"{labels[4]}: {item.title} ({labels[6]}: {owner.full_name})"
        for user_id, stage in _escalation_targets(item, owner, now):
            if (user := users.get(user_id)) and user.is_active:
                if user_id not in visible:
                    with scoped_session(_actor(user)) as scoped:
                        visible[user_id] = {record.id for record in _overdue(scoped, now)}
                if item.id not in visible[user_id]:
                    continue
                notice = Notice(item.id, item.kind, stage, labels[4], text)
                sent += _notify(db, channels, user, chats.get(user_id), notice)
    return sent


def send_escalations(api: TelegramAPI | None, now: datetime | None = None, *, down: set[str] | None = None) -> int:
    """Tell the issuer after one overdue day and the assignee's manager after three."""
    return _run(api, now or datetime.now(UTC), _escalate, down)
