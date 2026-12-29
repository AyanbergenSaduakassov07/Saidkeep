"""Bitrix24 over an incoming webhook (works on the on-prem "коробка"; no marketplace app needed)."""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from ..meetings.accounts import teams_enabled
from .base import ConnectorError, TaskPayload

log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs full request URLs, which hold the webhook secret

WEBHOOK_ENV = "BITRIX24_WEBHOOK_URL"  # deployment-wide fallback when an org has set no webhook of its own
ORG_SETTING = "bitrix24_webhook_url"
BACKOFF_S = (1.0, 4.0)
RETRY_STATUS = {429, 500, 502, 503, 504}


def check_webhook_host(url: str) -> None:
    """Multi-tenant only: an org admin must not aim server-side POSTs at the operator's network.

    shortcut: resolved once here, not re-checked at connect time (DNS rebinding); pin the IP when this matters.
    Operators with an on-prem LAN portal list its host in BITRIX24_ALLOWED_HOSTS (comma separated).
    """
    if not teams_enabled():
        return
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if host in {h.strip() for h in os.environ.get("BITRIX24_ALLOWED_HOSTS", "").split(",") if h.strip()}:
        return
    if parsed.scheme != "https":
        raise ConnectorError("The webhook must use https.")
    try:
        addresses = {ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, parsed.port or 443)}
    except (socket.gaierror, ValueError) as exc:
        raise ConnectorError("The webhook host does not resolve.") from exc
    if any(not ip.is_global for ip in addresses):
        raise ConnectorError("The webhook host is not a public address.")


class Bitrix24:
    system = "bitrix24"

    def __init__(
        self,
        webhook_url: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base = webhook_url.rstrip("/") + "/"
        self._client = httpx.Client(transport=transport, timeout=httpx.Timeout(10.0, connect=3.0))
        self._sleep = sleep
        self._recipients: dict[str, str] = {}  # reminder email -> user id, for the life of this client

    @classmethod
    def for_org(cls, org_settings: dict | None) -> Bitrix24:
        """The org's own webhook wins; the deployment-wide env var is the fallback."""
        url = ((org_settings or {}).get(ORG_SETTING) or "").strip()
        return cls(url) if url else cls.from_env()

    @classmethod
    def from_env(cls) -> Bitrix24:
        url = os.environ.get(WEBHOOK_ENV, "").strip()
        if not url:
            raise ConnectorError(f"{WEBHOOK_ENV} is not set.")
        return cls(url)

    def _call(self, method: str, payload: dict, *, idempotent: bool = True) -> dict:
        """POST with retry. The webhook URL carries a secret, so it is never logged or put in errors.

        A create (``idempotent=False``) is retried only when the request provably never reached Bitrix: connect
        failures and rate limits. Anything else may have created the task, so it raises as ambiguous.
        """
        last = "no attempt"
        for delay in (0.0, *BACKOFF_S):
            if delay:
                self._sleep(delay)
            try:
                response = self._client.post(f"{self._base}{method}.json", json=payload)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                last = type(exc).__name__
                continue
            except httpx.TransportError as exc:
                last = type(exc).__name__
                if idempotent:
                    continue
                raise ConnectorError(f"Bitrix24 did not answer ({last}).", ambiguous=True, unreachable=True) from exc
            limited = response.status_code == 429 or (response.status_code == 503 and "QUERY_LIMIT" in response.text)
            if limited or (idempotent and response.status_code in RETRY_STATUS):
                last = f"HTTP {response.status_code}"
                continue
            if response.status_code >= 500:
                raise ConnectorError(
                    f"Bitrix24 failed {method}: HTTP {response.status_code}",
                    ambiguous=not idempotent,
                    unreachable=True,
                )
            if response.status_code >= 400:
                # shortcut: "not found" is matched on the error text; confirm Bitrix's exact code on a live portal
                gone = response.status_code in {400, 404} and "NOT_FOUND" in response.text.upper().replace(" ", "_")
                raise ConnectorError(f"Bitrix24 rejected {method}: HTTP {response.status_code}", gone=gone)
            try:
                return response.json()
            except ValueError as exc:
                raise ConnectorError("Bitrix24 returned a non-JSON response.", ambiguous=not idempotent) from exc
        log.warning("Bitrix24 %s failed after retries: %s", method, last)
        raise ConnectorError(f"Bitrix24 is unavailable ({last}).", unreachable=True)

    def _user_id(self, email: str | None) -> str | None:
        """Mapping the responsible user is optional: a webhook without the user scope must not block the push."""
        if not email:
            return None
        try:
            found = self._call("user.get", {"FILTER": {"EMAIL": email}}).get("result") or []
        except ConnectorError:
            log.warning("Bitrix24 user lookup failed; pushing without a responsible user.")
            return None
        return str(found[0]["ID"]) if found else None

    def push_task(self, task: TaskPayload, external_id: str | None = None) -> str:
        fields = {"TITLE": task.title, "DESCRIPTION": task.description}
        if task.deadline:
            fields["DEADLINE"] = task.deadline
        if (responsible := self._user_id(task.responsible_email)) is not None:
            fields["RESPONSIBLE_ID"] = responsible
        if external_id:
            try:
                self._call("tasks.task.update", {"taskId": external_id, "fields": fields})
                return external_id
            except ConnectorError as exc:
                if not exc.gone:
                    raise
                log.warning("Bitrix24 task %s was deleted there; creating a new one.", external_id)
        result = self._call("tasks.task.add", {"fields": fields}, idempotent=False).get("result") or {}
        try:
            return str(result["task"]["id"])
        except (KeyError, TypeError) as exc:
            raise ConnectorError("Bitrix24 did not return a task id.") from exc

    def send_reminder(self, email: str, text: str, before_submit: Callable[[], None]) -> bool:
        recipient = self._recipients.get(email)
        if recipient is None:
            users = self._call("user.get", {"FILTER": {"EMAIL": email, "ACTIVE": True}}).get("result") or []
            matches = [user for user in users if (user.get("EMAIL") or "").casefold() == email.casefold()]
            recipient = self._recipients[email] = str(matches[0].get("ID")) if len(matches) == 1 else ""
        if not recipient.isascii() or not recipient.isdecimal() or int(recipient) <= 0:
            return False
        before_submit()
        result = self._call("im.message.add", {"DIALOG_ID": recipient, "MESSAGE": text}, idempotent=False)
        if result.get("error"):
            raise ConnectorError("Bitrix24 rejected the reminder.")
        if not result.get("result"):
            raise ConnectorError("Bitrix24 did not confirm the reminder.", ambiguous=True)
        return True

    def close(self) -> None:
        self._client.close()

    def health(self) -> bool:
        try:
            self._call("profile", {})
        except ConnectorError:
            return False
        return True
