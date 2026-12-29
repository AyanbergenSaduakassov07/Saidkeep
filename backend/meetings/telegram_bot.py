"""Telegram bot: link a chat with a one-time code, list my open items, mark them Done or Blocked.

The Bot API sits behind a tiny client so handlers are tested with a fake. The token comes from
``SAIDKEEP_TELEGRAM_TOKEN`` and is never stored in the repo.
shortcut: Telegram only; Aitu (popular in KZ) would be a second client behind the same handlers.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Protocol

import httpx
from sqlalchemy.orm import Session

from ..database import Organization, User, new_session
from ..database.models import TelegramLink
from . import ledger
from .accounts import OrgUser, _actor, credential_actor, issue_credential, revoke_credential
from .scope import scoped_session

logger = logging.getLogger(__name__)

MY_KINDS = ("action_item", "poruchenie", "commitment")
DONE = {"commitment": "kept"}  # every other kind uses "done"
MAX_LIST = 10
REMINDER_EVERY_S = 900


class TelegramAPI(Protocol):
    def send_message(self, chat_id: str, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> None: ...
    def answer_callback(self, callback_id: str, text: str) -> None: ...


class BotAPI:
    """Bot API over HTTPS. ``get_updates`` long-polls; there is no webhook yet."""

    def __init__(self, token: str, client: httpx.Client | None = None) -> None:
        self._base = f"https://api.telegram.org/bot{token}"
        self._http = client or httpx.Client(timeout=40)

    def _call(self, method: str, **payload: Any) -> Any:
        response = self._http.post(f"{self._base}/{method}", json=payload)
        response.raise_for_status()
        return response.json().get("result")

    def send_message(self, chat_id: str, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> None:
        markup = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons or []]}
        self._call("sendMessage", chat_id=chat_id, text=text, **({"reply_markup": markup} if buttons else {}))

    def answer_callback(self, callback_id: str, text: str) -> None:
        self._call("answerCallbackQuery", callback_query_id=callback_id, text=text)

    def get_updates(self, offset: int | None) -> list[dict]:
        return self._call("getUpdates", offset=offset, timeout=30) or []


def new_link_code(actor: OrgUser) -> str:
    """One-time code the signed-in user sends to the bot (``/start <code>``); valid 15 minutes."""
    with new_session() as db:
        _, raw = issue_credential(db, actor.org_id, actor.user_id, "telegram")
        db.commit()
        return raw


def _link(db: Session, chat_id: str, code: str) -> bool:
    actor = credential_actor(db, code, "telegram")
    if actor is None or actor.user_id is None:
        return False
    if not revoke_credential(db, actor, actor.credential_id, "telegram"):  # single use, race-safe
        return False
    db.merge(TelegramLink(chat_id=chat_id, org_id=actor.org_id, user_id=actor.user_id))
    db.commit()
    return True


def _chat_actor(db: Session, chat_id: str) -> OrgUser | None:
    link = db.get(TelegramLink, chat_id)
    if link is None:
        return None
    user, org = db.get(User, link.user_id), db.get(Organization, link.org_id)
    return _actor(user) if user and user.is_active and org and org.is_active else None


def _line(record: ledger.RecordView) -> str:
    due = f" · due {record.due_date[:10]}" if record.due_date else ""
    flag = "OVERDUE " if record.overdue else ""
    return f"{flag}{record.text[:140]}{due}"


def _my(actor: OrgUser) -> tuple[str, list[list[tuple[str, str]]]]:
    with scoped_session(actor) as db:
        records = ledger.list_records(db, actor.org_id, kinds=MY_KINDS, owner_id=actor.user_id, limit=100)
    open_records = [r for r in records if r.status in ledger.OPEN_STATUSES[r.kind]][:MAX_LIST]
    if not open_records:
        return "Nothing open on your list.", []
    text = "\n\n".join(f"{i}. {_line(r)}" for i, r in enumerate(open_records, 1))
    buttons = [
        [(f"{i} Done", f"done:{r.kind}:{r.id}"), (f"{i} Blocked", f"blocked:{r.kind}:{r.id}")]
        for i, r in enumerate(open_records, 1)
        if r.kind != "commitment"
    ]
    return text, buttons


def _change(actor: OrgUser, action: str, kind: str, record_id: str) -> str:
    if not actor.can_write:
        return "Your account is read-only."
    status = DONE.get(kind, "done") if action == "done" else "blocked"
    try:
        with scoped_session(actor) as db:
            ledger.update_status(
                db, actor.org_id, kind, record_id, status, actor_id=actor.user_id, reason="Changed in Telegram"
            )
    except (ledger.LedgerError, ledger.RecordNotFoundError) as exc:
        return str(exc)
    return f"Marked {status}."


def handle_update(api: TelegramAPI, update: dict) -> None:
    """Route one Bot API update. Unknown chats can only link; everything else needs a linked user."""
    if callback := update.get("callback_query"):
        if "message" not in callback:
            api.answer_callback(callback["id"], "This button has expired.")
            return
        chat_id = str(callback["message"]["chat"]["id"])
        with new_session() as db:
            actor = _chat_actor(db, chat_id)
        parts = str(callback.get("data", "")).split(":", 2)
        if actor is None or len(parts) != 3 or parts[0] not in ("done", "blocked"):
            api.answer_callback(callback["id"], "Link this chat first: /start <code>.")
            return
        api.answer_callback(callback["id"], _change(actor, *parts))
        return
    message = update.get("message") or {}
    text = str(message.get("text", "")).strip()
    if not text.startswith("/"):
        return
    chat_id = str(message["chat"]["id"])
    command, _, argument = text.partition(" ")
    command = command.split("@", 1)[0]
    with new_session() as db:
        if command == "/start":
            private = message["chat"].get("type", "private") == "private"  # a group would share one identity
            ok = private and bool(argument.strip()) and _link(db, chat_id, argument.strip())
            api.send_message(
                chat_id,
                "Linked. Send /my to see your open items."
                if ok
                else "That code is not valid. Generate a new one in Saidkeep.",
            )
            return
        actor = _chat_actor(db, chat_id)
        if command == "/unlink" and actor is not None:
            db.query(TelegramLink).filter_by(chat_id=chat_id).delete()
            db.commit()
            api.send_message(chat_id, "Unlinked. This chat no longer receives reminders.")
            return
    if actor is None:
        api.send_message(chat_id, "This chat is not linked. Generate a code in Saidkeep, then send /start <code>.")
    elif command == "/my":
        body, buttons = _my(actor)
        api.send_message(chat_id, body, buttons or None)
    else:
        api.send_message(chat_id, "Commands: /my, /unlink")


def run_polling(token: str | None = None) -> None:
    token = token or os.environ.get("SAIDKEEP_TELEGRAM_TOKEN")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs contain the bot token
    from .followup import validate_smtp_config
    from .reminders import send_escalations, send_reminders

    validate_smtp_config()

    api, offset, next_reminders = BotAPI(token) if token else None, None, 0.0
    while True:
        if time.monotonic() >= next_reminders:
            next_reminders = time.monotonic() + REMINDER_EVERY_S
            try:
                down: set[str] = set()  # a dead channel is tried once per tick, not once per pass
                send_reminders(api, down=down)
                send_escalations(api, down=down)
            except Exception:
                logger.exception("chaser: scheduled tick failed")
        if api is None:
            time.sleep(max(0.0, next_reminders - time.monotonic()))
            continue
        try:
            updates = api.get_updates(offset)
        except httpx.HTTPError:
            logger.warning("telegram: getUpdates failed, retrying")
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            try:
                handle_update(api, update)
            except Exception:
                logger.exception("telegram: update %s failed", update.get("update_id"))


def unlink_user(user_id: str) -> int:
    """Remove every chat linked to a user (the web-side unlink). Returns how many were removed."""
    with new_session() as db:
        count = db.query(TelegramLink).filter_by(user_id=user_id).delete()
        db.commit()
    return count


if __name__ == "__main__":  # pragma: no cover
    from ..database import init_db

    logging.basicConfig(level=logging.INFO)
    init_db()
    run_polling()
