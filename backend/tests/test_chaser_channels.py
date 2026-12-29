"""Chaser delivery through fake SMTP and Bitrix24, using an isolated database."""

from __future__ import annotations

import json
import smtplib
import socketserver
import ssl
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import inspect, text

from backend.connectors.bitrix24 import ORG_SETTING, Bitrix24
from backend.database import ActionItem, Meeting, Organization, User, init_db, session
from backend.database.models import Commitment, ReminderChannel, ReminderDelivery, ReminderSent, TelegramLink
from backend.meetings.followup import send_smtp
from backend.meetings.reminders import send_escalations, send_reminders

NOW = datetime(2027, 1, 4, 12, tzinfo=UTC)
WEBHOOK = "https://acme.example.test/rest/1/test/"


def assignment(db, slug: str, webhook: str | None = None, *, enabled: bool = True) -> tuple[User, ActionItem]:
    org = Organization(name=slug, slug=slug, settings={ORG_SETTING: webhook} if webhook else {})
    db.add(org)
    db.flush()
    user = User(org_id=org.id, full_name=slug, email=f"{slug}@example.test")
    db.add(user)
    db.flush()
    if enabled:  # channels already past their first-enable baseline
        db.add_all(ReminderChannel(org_id=org.id, channel=c) for c in ("email", "bitrix24"))
    item = ActionItem(org_id=org.id, title=f"{slug} report", assignee_id=user.id, due_date=NOW + timedelta(days=2))
    db.add(item)
    db.commit()
    return user, item


class FakeTelegram:
    sent: list[str]

    def __init__(self) -> None:
        self.sent = []

    def send_message(self, chat_id: str, text: str, buttons: list | None = None) -> None:
        self.sent.append(text)


@pytest.fixture
def smtp(monkeypatch):
    class Relay:
        sent = []
        attempts = 0
        error = None
        connects = 0
        connect_error = None

        def __init__(self, host, port, timeout, context=None):
            assert (host, timeout) == ("smtp.example.test", 10)
            Relay.connects += 1
            if Relay.connect_error:
                raise Relay.connect_error
            if port == 465:
                self.starttls(context)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context):
            assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname

        def send(self, data):
            pass

        def close(self):
            pass

        def send_message(self, message):
            Relay.attempts += 1
            if not isinstance(Relay.error, smtplib.SMTPRecipientsRefused):
                self.send(b"body")
            if Relay.error:
                raise Relay.error
            Relay.sent.append(message)

        def login(self, username, password):
            pass

    monkeypatch.setattr(smtplib, "SMTP_SSL", Relay)
    monkeypatch.setattr(smtplib, "SMTP", Relay)
    for name in ("PORT", "USER", "PASSWORD"):
        monkeypatch.delenv(f"SAIDKEEP_SMTP_{name}", raising=False)
    monkeypatch.setenv("SAIDKEEP_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SAIDKEEP_SMTP_FROM", "noreply@example.test")
    return Relay


@pytest.fixture
def bitrix(monkeypatch):
    original = Bitrix24.__init__
    calls = []
    response = {}

    def handle(request):
        method = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content)
        assert str(request.url).startswith(WEBHOOK)
        if response.get("down"):
            response["hits"] = response.get("hits", 0) + 1
            return httpx.Response(response["down"])
        if method == "user.get.json":
            response["lookups"] = response.get("lookups", 0) + 1
            if response.get("lookup_error"):
                raise response["lookup_error"]
            if response.get("lookup_status"):
                return httpx.Response(response["lookup_status"])
            email = response.get("matched_email", payload["FILTER"]["EMAIL"])
            return httpx.Response(200, json={"result": [{"ID": "57", "EMAIL": email}]})
        assert method == "im.message.add.json"
        calls.append(payload)
        if response.get("send_error"):
            raise response["send_error"]
        if response.get("timeout"):
            raise httpx.ReadTimeout("response lost")
        return httpx.Response(200, json={"result": 123})

    def init(self, url):
        original(self, url, transport=httpx.MockTransport(handle), sleep=lambda _delay: None)

    monkeypatch.setattr(Bitrix24, "__init__", init)
    monkeypatch.setenv("BITRIX24_WEBHOOK_URL", "https://fallback.example.test/rest/1/test/")
    return calls, response


@pytest.mark.parametrize("port", ["465", "587"])
def test_due_schedule_fans_out_without_telegram_link(db, smtp, bitrix, monkeypatch, port):
    monkeypatch.setenv("SAIDKEEP_SMTP_PORT", port)
    user, _ = assignment(db, "acme", WEBHOOK)
    calls, _ = bitrix

    for days, label in ((0, "Due in 2 days"), (2, "Due today"), (3, "Overdue")):
        tick = NOW + timedelta(days=days)
        assert send_reminders(None, tick) == 2
        assert send_reminders(None, tick) == 0
        assert smtp.sent[-1]["To"] == user.email
        assert smtp.sent[-1]["Subject"] == label
        assert calls[-1]["DIALOG_ID"] == "57" and label in calls[-1]["MESSAGE"]
    assert len(smtp.sent) == len(calls) == 3


def test_safe_retry_and_ambiguous_bitrix_failure_are_independent(db, smtp, bitrix):
    user, _ = assignment(db, "acme", WEBHOOK)
    db.add(TelegramLink(org_id=user.org_id, user_id=user.id, chat_id="7"))
    db.commit()
    telegram = FakeTelegram()
    calls, response = bitrix
    response["timeout"] = True
    smtp.error = smtplib.SMTPDataError(450, b"Try again later")

    assert send_reminders(telegram, NOW) == 1
    smtp.error = None
    assert send_reminders(telegram, NOW) == 1
    assert send_reminders(telegram, NOW) == 0
    assert len(telegram.sent) == len(smtp.sent) == len(calls) == 1
    assert smtp.attempts == 2


def test_ambiguous_smtp_failure_is_not_retried_and_other_channels_send(db, smtp, bitrix):
    assignment(db, "acme", WEBHOOK)
    calls, _ = bitrix
    smtp.error = smtplib.SMTPServerDisconnected("response lost")

    assert send_reminders(None, NOW) == 1
    smtp.error = None
    assert send_reminders(None, NOW) == 0
    assert smtp.attempts == len(calls) == 1


def test_bitrix_skips_an_unmatched_account_silently(db, smtp, bitrix, caplog):
    assignment(db, "acme", WEBHOOK)
    calls, response = bitrix
    response["matched_email"] = "someone-else@example.test"

    assert send_reminders(None, NOW) == 1
    assert len(smtp.sent) == 1 and calls == []
    assert caplog.records == []


@pytest.mark.parametrize(("language", "label"), [("ru", "Срок через 2 дня"), ("kk", "Мерзімі 2 күннен кейін")])
def test_notice_uses_meeting_language(db, smtp, bitrix, language, label):
    user, item = assignment(db, "acme", WEBHOOK)
    meeting = Meeting(org_id=user.org_id, title="Review", language=language)
    db.add(meeting)
    db.flush()
    item.meeting_id = meeting.id
    db.commit()
    calls, _ = bitrix

    assert send_reminders(None, NOW) == 2
    assert smtp.sent[0]["Subject"] == label
    assert calls[0]["MESSAGE"].startswith(label)


def test_org_without_webhook_skips_bitrix_and_legacy_telegram_stage_survives(db, smtp, bitrix):
    user, item = assignment(db, "acme", WEBHOOK)
    other, _ = assignment(db, "other")
    db.add(TelegramLink(org_id=user.org_id, user_id=user.id, chat_id="7"))
    db.add(ReminderSent(user_id=user.id, record_id=item.id, stage=1))
    db.commit()
    telegram = FakeTelegram()
    calls, _ = bitrix

    assert send_reminders(telegram, NOW) == 3
    assert send_reminders(telegram, NOW) == 0
    assert {str(m["To"]) for m in smtp.sent} == {user.email, other.email}
    assert len(calls) == 1 and "acme report" in calls[0]["MESSAGE"]
    assert telegram.sent == []


def test_escalation_channels_follow_issuer_and_manager_schedule(db, smtp, bitrix):
    user, item = assignment(db, "acme", WEBHOOK)
    other, _ = assignment(db, "other")
    issuer = User(org_id=user.org_id, full_name="Issuer", email="issuer@example.test")
    manager = User(org_id=user.org_id, full_name="Manager", email="manager@example.test")
    db.add_all([issuer, manager])
    db.flush()
    user.manager_id = manager.id
    item.assigned_by_id, item.due_date = issuer.id, NOW - timedelta(days=1)
    db.add(
        ActionItem(
            org_id=other.org_id,
            title="Foreign",
            assignee_id=other.id,
            assigned_by_id=issuer.id,
            due_date=NOW - timedelta(days=1),
        )
    )
    db.commit()
    calls, _ = bitrix

    assert send_escalations(None, NOW) == 2
    assert send_escalations(None, NOW) == 0
    assert send_escalations(None, NOW + timedelta(days=2)) == 2
    assert send_escalations(None, NOW + timedelta(days=2)) == 0
    assert [str(m["To"]) for m in smtp.sent] == [issuer.email, manager.email]
    assert len(calls) == 2 and all("Escalation, overdue: acme report" in call["MESSAGE"] for call in calls)


def test_chaser_worker_ticks_without_telegram_token(monkeypatch):
    from backend.meetings import reminders, telegram_bot

    calls = []
    monkeypatch.delenv("SAIDKEEP_TELEGRAM_TOKEN", raising=False)
    monkeypatch.setattr(reminders, "send_reminders", lambda api, **_: calls.append(("remind", api)))
    monkeypatch.setattr(reminders, "send_escalations", lambda api, **_: calls.append(("escalate", api)))

    class EndTickError(Exception):
        pass

    def sleep(seconds):
        assert 0 < seconds <= telegram_bot.REMINDER_EVERY_S
        raise EndTickError

    monkeypatch.setattr(telegram_bot.time, "sleep", sleep)
    with pytest.raises(EndTickError):
        telegram_bot.run_polling()
    assert calls == [("remind", None), ("escalate", None)]


def add_item(db, user: User, title: str) -> None:
    db.add(ActionItem(org_id=user.org_id, title=title, assignee_id=user.id, due_date=NOW + timedelta(days=2)))
    db.commit()


def test_dead_smtp_relay_is_tried_once_per_tick(db, smtp, bitrix):
    user, _ = assignment(db, "acme")
    add_item(db, user, "second")
    assignment(db, "other")
    smtp.connect_error = TimeoutError("timed out")
    down: set[str] = set()

    assert send_reminders(None, NOW, down=down) == 0
    assert send_escalations(None, NOW, down=down) == 0
    assert smtp.connects == 1
    smtp.connect_error = None
    assert send_reminders(None, NOW) == 3


@pytest.mark.parametrize(("code", "later"), [(450, 1), (550, 0)])
def test_recipient_rejection_does_not_disable_smtp(db, smtp, bitrix, code, later):
    user, _ = assignment(db, "acme")
    add_item(db, user, "second")
    smtp.error = smtplib.SMTPRecipientsRefused({user.email: (code, b"no")})

    assert send_reminders(None, NOW) == 0
    assert smtp.attempts == 2
    smtp.error = None
    assert send_reminders(None, NOW) == 2 * later


@pytest.mark.parametrize("status", [500, 503])
def test_dead_bitrix_portal_is_disabled_per_org(db, smtp, bitrix, status):
    user, _ = assignment(db, "acme", WEBHOOK)
    add_item(db, user, "second")
    assignment(db, "other", WEBHOOK)
    _, response = bitrix
    response["down"] = status

    assert send_reminders(None, NOW) == 3  # email is unaffected
    assert response["hits"] == 2 * 3  # one user.get with its retries per org
    response["down"] = None
    assert send_reminders(None, NOW) == 3


def test_bitrix_recipient_is_looked_up_once_per_tick(db, smtp, bitrix):
    user, _ = assignment(db, "acme", WEBHOOK)
    add_item(db, user, "second")
    calls, response = bitrix

    assert send_reminders(None, NOW) == 4
    assert len(calls) == 2 and response["lookups"] == 1


def test_first_enable_records_the_backlog_without_sending(db, smtp, bitrix):
    user, item = assignment(db, "acme", WEBHOOK, enabled=False)
    issuer = User(org_id=user.org_id, full_name="Issuer", email="issuer@example.test")
    db.add(issuer)
    db.flush()
    item.assigned_by_id, item.due_date = issuer.id, NOW - timedelta(days=1)
    db.commit()
    calls, _ = bitrix

    assert send_reminders(None, NOW) == 0
    assert send_escalations(None, NOW) == 0
    assert smtp.connects == 0 and calls == []
    add_item(db, user, "fresh")
    assert send_reminders(None, NOW) == 2


def test_telegram_server_error_is_retried_next_tick(db, smtp, monkeypatch):
    monkeypatch.delenv("SAIDKEEP_SMTP_HOST")
    user, _ = assignment(db, "acme")
    add_item(db, user, "second")
    db.add(TelegramLink(org_id=user.org_id, user_id=user.id, chat_id="7"))
    db.commit()

    class Failing(FakeTelegram):
        attempts = 0

        def send_message(self, chat_id, text, buttons=None):
            self.attempts += 1
            request = httpx.Request("POST", "https://telegram.example.test")
            raise httpx.HTTPStatusError("bad gateway", request=request, response=httpx.Response(502))

    failing = Failing()
    assert send_reminders(failing, NOW) == 0
    assert failing.attempts == 1
    assert send_reminders(FakeTelegram(), NOW) == 2


@pytest.mark.parametrize(
    ("name", "value"),
    [("SAIDKEEP_SMTP_USER", "bot"), ("SAIDKEEP_SMTP_PORT", "nope"), (None, "not an address")],
)
def test_local_smtp_error_releases_the_claim(db, smtp, monkeypatch, name, value):
    user, _ = assignment(db, "acme")
    good = user.email
    if name:
        monkeypatch.setenv(name, value)
    else:
        user.email = value
        db.commit()

    assert send_reminders(None, NOW) == 0
    if name:
        monkeypatch.delenv(name)
    else:
        user.email = good
        db.commit()
    assert send_reminders(None, NOW) == 1


def test_chaser_worker_rejects_half_set_smtp_config(monkeypatch):
    from backend.meetings import telegram_bot

    monkeypatch.delenv("SAIDKEEP_TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("SAIDKEEP_SMTP_HOST", "smtp.example.test")
    monkeypatch.delenv("SAIDKEEP_SMTP_FROM", raising=False)
    monkeypatch.setattr(telegram_bot.time, "sleep", lambda _: pytest.fail("worker started"))
    with pytest.raises(ValueError, match="SAIDKEEP_SMTP_FROM"):
        telegram_bot.run_polling()


class KilledError(BaseException):
    """The worker process dies: nothing in the app may handle it."""


def age_claims(db) -> None:
    db.query(ReminderDelivery).update({"claimed_at": datetime.now(UTC) - timedelta(hours=1)})
    db.commit()


def test_restart_before_submission_recovers_the_email(db, smtp):
    assignment(db, "acme")
    smtp.connect_error = KilledError()
    with pytest.raises(KilledError):
        send_reminders(None, NOW)
    smtp.connect_error = None

    assert send_reminders(None, NOW) == 0  # another worker may still hold the reservation
    age_claims(db)
    assert send_reminders(None, NOW) == 1
    age_claims(db)
    assert send_reminders(None, NOW) == 0


def test_stale_reservation_does_not_block_an_earlier_stage(db, smtp):
    _, item = assignment(db, "acme")
    smtp.connect_error = KilledError()
    with pytest.raises(KilledError):
        send_reminders(None, NOW + timedelta(days=3))  # overdue
    smtp.connect_error = None
    age_claims(db)

    assert send_reminders(None, NOW) == 1  # the deadline moved, so the record is only due soon


def test_restart_after_submission_never_duplicates_the_email(db, smtp):
    assignment(db, "acme")
    smtp.error = KilledError()
    with pytest.raises(KilledError):
        send_reminders(None, NOW)
    smtp.error = None
    age_claims(db)

    assert send_reminders(None, NOW) == 0


@pytest.mark.parametrize(("phase", "later"), [("lookup_error", 1), ("send_error", 0)])
def test_restart_during_bitrix_delivery(db, bitrix, phase, later):
    assignment(db, "acme", WEBHOOK)
    _, response = bitrix
    response[phase] = KilledError()
    with pytest.raises(KilledError):
        send_reminders(None, NOW)
    response[phase] = None
    age_claims(db)

    assert send_reminders(None, NOW) == later


def test_a_worker_that_lost_its_reservation_does_not_send(db, smtp, monkeypatch):
    user, _ = assignment(db, "acme")
    add_item(db, user, "second")
    assignment(db, "other")
    taken = []

    def takeover(*_):
        if not taken:  # only the first record is taken over
            taken.append(db.query(ReminderDelivery).one().record_id)
            db.query(ReminderDelivery).update({"claimed_at": datetime.now(UTC) + timedelta(seconds=1)})
            db.commit()

    monkeypatch.setattr(smtp, "starttls", takeover)
    down: set[str] = set()

    assert send_reminders(None, NOW, down=down) == 2  # the other record and the other org still get theirs
    assert down == set() and len(smtp.sent) == 2
    lost = db.query(ReminderDelivery).filter_by(record_id=taken[0]).one()
    assert lost.submitted_at is None  # the new holder's reservation survives


@pytest.mark.parametrize("failure", [520, httpx.ReadTimeout("lost")])
def test_bitrix_lookup_failure_is_retried(db, bitrix, failure):
    assignment(db, "acme", WEBHOOK)
    calls, response = bitrix
    key = "lookup_status" if isinstance(failure, int) else "lookup_error"
    response[key] = failure

    assert send_reminders(None, NOW) == 0 and calls == []
    response[key] = None
    assert send_reminders(None, NOW) == 1


@pytest.fixture
def relay(monkeypatch):
    """A real SMTP conversation that can drop the connection at any phase, or reply with a code."""

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            server = self.server
            server.connects += 1
            self.wfile.write(b"220 ready\r\n")
            while line := self.rfile.readline():
                verb = line[:4].decode().strip().lower()
                if verb == server.fail and server.reply is None:
                    return
                if verb == server.fail:
                    self.wfile.write(server.reply)
                    continue
                if verb != "data":
                    self.wfile.write(b"221 bye\r\n" if verb == "quit" else b"250 ok\r\n")
                    continue
                self.wfile.write(b"354 go\r\n")
                while self.rfile.readline() != b".\r\n":
                    pass
                if server.fail == "body":
                    if server.reply:
                        self.wfile.write(server.reply)
                    return
                server.accepted += 1
                self.wfile.write(b"250 ok\r\n")

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        server.fail, server.reply, server.accepted, server.connects = None, None, 0, 0
        threading.Thread(target=server.serve_forever, daemon=True).start()
        real, port = smtplib.SMTP, server.server_address[1]
        monkeypatch.setattr(
            smtplib, "SMTP_SSL", lambda host, _port, timeout, context: real(host, port, timeout=timeout)
        )
        for name in ("PORT", "USER", "PASSWORD"):
            monkeypatch.delenv(f"SAIDKEEP_SMTP_{name}", raising=False)
        monkeypatch.setenv("SAIDKEEP_SMTP_HOST", "127.0.0.1")
        monkeypatch.setenv("SAIDKEEP_SMTP_FROM", "noreply@example.test")
        yield server
        server.shutdown()


@pytest.mark.parametrize(
    ("fail", "reply", "connects", "later"),
    [
        # nothing was submitted and the relay is failing: one try per tick, then a retry
        ("ehlo", None, 1, 2),
        ("mail", None, 1, 2),
        ("mail", b"550 sender refused\r\n", 1, 2),
        ("rcpt", None, 1, 2),
        ("rcpt", b"421 closing\r\n", 1, 2),
        ("data", None, 1, 2),
        # one recipient or message was refused
        ("rcpt", b"450 later\r\n", 2, 2),
        ("rcpt", b"550 no such user\r\n", 2, 0),
        ("body", b"554 rejected\r\n", 2, 0),
        # the relay may have accepted the body
        ("body", None, 1, 1),
        ("body", b"garbage\r\n", 1, 1),
    ],
)
def test_smtp_failure_phase_decides_the_retry(db, relay, fail, reply, connects, later):
    user, _ = assignment(db, "acme")
    add_item(db, user, "second")
    relay.fail, relay.reply = fail, reply

    assert send_reminders(None, NOW) == 0
    assert relay.connects == connects
    relay.fail = None
    age_claims(db)  # a settled refusal must not look like an abandoned reservation
    assert send_reminders(None, NOW) == relay.accepted == later


def test_aborting_before_submission_closes_at_once_and_is_not_an_smtp_error(relay):
    def abort():
        raise LookupError("reservation lost")

    started = time.monotonic()
    with pytest.raises(LookupError):
        send_smtp("user@example.test", "Subject", "Text", abort)
    assert time.monotonic() - started < 5  # a QUIT inside the message body would wait for the 10 s timeout
    assert relay.accepted == 0


def test_tls_setup_failure_is_retried(db, smtp, monkeypatch):
    assignment(db, "acme")
    with monkeypatch.context() as patch:
        patch.setattr(ssl, "create_default_context", lambda: (_ for _ in ()).throw(ssl.SSLError("bad CA bundle")))
        assert send_reminders(None, NOW) == 0
    assert send_reminders(None, NOW) == 1


def test_real_telegram_adapter_sends_without_buttons(db, monkeypatch):
    from backend.meetings.telegram_bot import BotAPI

    user, item = assignment(db, "acme")
    issuer = User(org_id=user.org_id, full_name="Issuer", email="issuer@example.test")
    db.add(issuer)
    db.flush()
    item.assigned_by_id, item.due_date = issuer.id, NOW - timedelta(days=1)
    db.add(Commitment(org_id=user.org_id, text="Send the offer", committer_id=user.id, due_date=NOW))
    db.add_all(TelegramLink(org_id=user.org_id, user_id=u.id, chat_id=c) for u, c in ((user, "7"), (issuer, "8")))
    db.commit()
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"result": {}})

    api = BotAPI("token", httpx.Client(transport=httpx.MockTransport(handle)))
    assert send_reminders(api, NOW) == 2
    assert send_escalations(api, NOW) == 1
    assert sorted((m["chat_id"], "reply_markup" in m) for m in sent) == [("7", False), ("7", True), ("8", False)]


def test_escalation_is_not_sent_to_someone_who_cannot_see_the_record(db, smtp):
    user, item = assignment(db, "acme")
    manager = User(org_id=user.org_id, full_name="Manager", email="manager@example.test")
    issuer = User(org_id=user.org_id, full_name="Issuer", email="issuer@example.test")
    db.add_all([manager, issuer])
    db.flush()
    meeting = Meeting(org_id=user.org_id, title="Board", visibility="private", created_by_id=issuer.id)
    db.add(meeting)
    db.flush()
    user.manager_id = manager.id
    item.assigned_by_id, item.due_date, item.meeting_id = issuer.id, NOW - timedelta(days=5), meeting.id
    db.commit()

    assert send_escalations(None, NOW) == 1
    assert [str(m["To"]) for m in smtp.sent] == [issuer.email]
    meeting.visibility = "org"
    db.commit()
    assert send_escalations(None, NOW) == 1  # no claim was used up while it was hidden


def test_backlog_beyond_the_ledger_page_is_covered(db, smtp):
    user, first = assignment(db, "acme", enabled=False)
    first.due_date = NOW - timedelta(days=1)
    db.add_all(
        ActionItem(org_id=user.org_id, title=f"old {i}", assignee_id=user.id, due_date=NOW - timedelta(days=1))
        for i in range(1004)
    )
    db.commit()

    assert send_reminders(None, NOW) == 0
    assert db.query(ReminderDelivery).count() == 1005
    add_item(db, user, "fresh")  # sorted after every overdue record
    age_claims(db)
    assert send_reminders(None, NOW) == 1


def test_claim_table_without_tracking_columns_is_migrated(db, smtp):
    user, item = assignment(db, "acme")
    db.add(ReminderDelivery(org_id=user.org_id, user_id=user.id, record_id=item.id, channel="email", stage=1))
    db.commit()
    for column in ("claimed_at", "submitted_at"):
        db.execute(text(f"ALTER TABLE reminder_deliveries DROP COLUMN {column}"))
    db.commit()
    db.close()

    init_db()
    assert {"claimed_at", "submitted_at"} <= {
        c["name"] for c in inspect(session.engine).get_columns("reminder_deliveries")
    }
    assert send_reminders(None, NOW) == 0  # an old claim counts as sent
