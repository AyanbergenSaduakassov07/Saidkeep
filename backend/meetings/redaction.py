"""Redact identifiers from transcript text before it leaves the machine.

Why this exists
---------------
Everything Saidkeep knows about a meeting is sent to a third-party inference
API: the audio file itself goes to transcription, and the transcript then goes
out again for extraction, topic titling, embedding, and every copilot question.
For a student club discussing showcase dates, that is a defensible trade. For a
meeting where someone reads out a phone number, a home address, a bank
reference, or a medical detail, it is a disclosure to a vendor — and, with the
default configuration pointing at an aggregator, to whichever inference host
that aggregator routes to.

So: a redaction pass IS needed before this is pointed at anything beyond the
author's own meetings. This module is that pass.

What it does and does not do
----------------------------
This is pattern-based redaction — emails, phone numbers, long digit strings
(card and account numbers), IBANs, national insurance and social security
numbers, postcodes, and URLs. Those are the identifiers that appear verbatim in
speech-to-text output and that carry the most direct re-identification risk.

Known person names are masked at the cloud text provider boundary, independently
of the optional identifier rules below. Replies restore the original surfaces
locally when the provider returns the placeholders intact.

Off by default
--------------
Redaction changes what the model sees, and a redacted transcript extracts
slightly worse — a phone number becomes ``[redacted:phone]`` and any action
item about it loses its detail. Silently degrading extraction quality is not a
default anyone should get without asking for it, so this is opt-in via
``SAIDKEEP_REDACT_TRANSCRIPTS=1`` and logged loudly when it engages.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# Rules now live in redaction_rules.py, where they can be configured per org.
# The names and behaviour of everything below are unchanged, so no call site
# needed to move.
from .redaction_rules import ALL_RULES, RedactionConfig, Rule  # noqa: E402

RULES: tuple[Rule, ...] = ALL_RULES

ENV_FLAG = "SAIDKEEP_REDACT_TRANSCRIPTS"


@dataclass
class RedactionResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    @property
    def changed(self) -> bool:
        return self.total > 0


# Set by the settings layer at startup, or by a caller for one operation. When
# None the environment flag decides, which keeps the original behaviour for
# anyone who never opens the privacy page.
_active_config: RedactionConfig | None = None


def set_active_config(config: RedactionConfig | None) -> None:
    """Install the org's redaction config as the process default."""
    global _active_config
    _active_config = config
    if config is not None:
        logger.info(
            "Redaction config: enabled=%s, %d rule(s) active",
            config.enabled,
            len(config.active_rules()),
        )


# Each org's stored config. Egress call sites do not know their org yet, so the
# strictest stored config wins: one org can never switch redaction off for another.
# shortcut: org-blind union over-redacts for orgs that opted out, pass org_id at egress before hosted multi-tenant.
_org_configs: dict[str, RedactionConfig] = {}


def set_org_config(org_id: str, config: RedactionConfig) -> None:
    _org_configs[org_id] = config
    logger.info("Redaction config for org %s: enabled=%s", org_id, config.enabled)


def org_config(org_id: str) -> RedactionConfig | None:
    return _org_configs.get(org_id)


def reset_org_configs() -> None:
    _org_configs.clear()


def _strictest(configs: list[RedactionConfig]) -> RedactionConfig:
    enabled = [config for config in configs if config.enabled]
    if not enabled:
        return RedactionConfig(enabled=False)
    rules = {name for config in enabled for name in config.rules}
    return RedactionConfig(enabled=True, rules=[rule.name for rule in ALL_RULES if rule.name in rules])


def active_config() -> RedactionConfig:
    """The config in force: an explicit override, else the strictest org config, else the environment flag."""
    if _active_config is not None:
        return _active_config
    if _org_configs:
        return _strictest(list(_org_configs.values()))
    return RedactionConfig(
        enabled=os.environ.get(ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"},
        rules=[rule.name for rule in ALL_RULES],
    )


def is_enabled() -> bool:
    """Opt-in, because redaction trades extraction detail for exposure."""
    return active_config().enabled


def redact(text: str, *, config: RedactionConfig | None = None) -> RedactionResult:
    """Replace identifier-shaped spans with typed placeholders.

    The placeholder keeps the *type* so the model can still reason about the
    shape of the statement — "call [redacted:phone] before Friday" is still a
    recognisable action item, where blanking it entirely would not be.
    """
    if not text:
        return RedactionResult(text=text)

    counts: dict[str, int] = {}
    redacted = text
    for rule in (config or active_config()).active_rules():
        # A placeholder from an earlier rule must not be re-matched by a later
        # one, so match around the already-substituted spans.
        parts = re.split(r"(\[redacted:[a-z_]+\])", redacted)
        rebuilt = []
        for part in parts:
            if part.startswith("[redacted:"):
                rebuilt.append(part)
                continue
            replaced, count = rule.pattern.subn(rule.placeholder(), part)
            if count:
                counts[rule.name] = counts.get(rule.name, 0) + count
            rebuilt.append(replaced)
        redacted = "".join(rebuilt)

    return RedactionResult(text=redacted, counts=counts)


# shortcut: match roster tokens and common suffixes, add local NER for unlisted names.
# Provider singletons lack org context, so the roster is the union across orgs.
_NAME_MIN_LEN = 3
_CYRILLIC = re.compile(r"[а-яёәғқңөұүіһ]", re.IGNORECASE)  # noqa: RUF001
_CYRILLIC_SUFFIX = (
    r"(?:(?:ович|евич|овна|евна|ич|ична)(?:а|у|ем|е|ы|ой|ою)?"  # noqa: RUF001
    r"|(?:лар|лер|дар|дер|тар|тер)(?:дың|дің|ға|ге|ды|ді|да|де|дан|ден|мен)?"  # noqa: RUF001
    r"|(?:нікі|дікі|тікі)|\w{0,3})"
)
_request_pattern: ContextVar[tuple[re.Pattern[str] | None] | None] = ContextVar("roster_pattern", default=None)
_PERSON_TOKEN = re.compile(r"\[person:[0-9a-f]{16}:\d+\]")


def _name_pattern() -> re.Pattern[str] | None:
    from ..database import User, new_session

    with new_session() as db:
        tokens = {
            token
            for (name,) in db.query(User.full_name)
            for token in re.split(r"[\s,.]+", name or "")
            if len(token) >= _NAME_MIN_LEN and (token[0].isupper() or _CYRILLIC.search(token))
        }
    if not tokens:
        return None
    cyrillic = sorted((token for token in tokens if _CYRILLIC.search(token)), key=lambda t: (-len(t), t))
    other = sorted(tokens.difference(cyrillic), key=lambda t: (-len(t), t))
    branches = []
    if cyrillic:
        names = "|".join(map(re.escape, cyrillic))
        branches.append(rf"(?i:(?:{names}){_CYRILLIC_SUFFIX})")
    if other:
        names = "|".join(map(re.escape, other))
        branches.append(rf"(?:{names})\w{{0,3}}")
    return re.compile(rf"(?<!\w)(?:{'|'.join(branches)})(?!\w)")


@contextmanager
def roster_request(*, has_text: bool) -> Iterator[None]:
    """Share a fresh roster snapshot across the outbound calls for one request."""
    token = _request_pattern.set((_name_pattern() if has_text else None,))
    try:
        yield
    finally:
        _request_pattern.reset(token)


def redact_name_batch(texts: list[str], *, reversible: bool = True) -> tuple[list[str], dict[str, str], int]:
    """Mask roster names consistently across one request and count replacements."""
    cached = _request_pattern.get()
    pattern = (cached[0] if cached is not None else _name_pattern()) if any(texts) else None
    if pattern is None:
        return texts, {}, 0

    nonce = secrets.token_hex(8)
    by_surface: dict[str, str] = {}

    def replacement(match: re.Match[str]) -> str:
        if not reversible:
            # Embeddings need stable inputs across indexing and retrieval.
            return "[person]"
        surface = match.group()
        return by_surface.setdefault(surface, f"[person:{nonce}:{len(by_surface) + 1}]")

    results = [pattern.subn(replacement, text) for text in texts]
    return (
        [text for text, _ in results],
        {token: name for name, token in by_surface.items()},
        sum(count for _, count in results),
    )


def redact_names(text: str) -> tuple[str, dict[str, str]]:
    """Replace known person names and return a placeholder-to-name map."""
    texts, mapping, _ = redact_name_batch([text])
    return texts[0], mapping


def restore_names(text: str, mapping: dict[str, str]) -> str:
    """Restore only placeholders generated for this call."""
    if not mapping:
        return text
    return _PERSON_TOKEN.sub(lambda m: mapping.get(m.group(), m.group()), text)


class PlaceholderError(ValueError):
    """The response lost or altered a person placeholder."""


def _text_fields(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _text_fields(item)
    elif isinstance(value, dict):
        yield from value.keys()
        for item in value.values():
            yield from _text_fields(item)


def check_name_placeholders(value: Any, mapping: dict[str, str], *, source: str | None = None) -> None:
    """Require intact request tokens before any provider output is released."""
    if not mapping:
        return
    nonce = next(iter(mapping)).split(":")[1]
    found: Counter[str] = Counter()
    for text in _text_fields(value):
        found.update(token for token in _PERSON_TOKEN.findall(text) if token in mapping)
        residue = _PERSON_TOKEN.sub(lambda match: "" if match.group() in mapping else match.group(), text)
        if nonce in residue.lower():
            raise PlaceholderError("Response contains an altered person placeholder")
    if source is not None:
        expected = Counter(token for token in _PERSON_TOKEN.findall(source) if token in mapping)
        if found != expected:
            raise PlaceholderError("Response changed person placeholder occurrences")
    elif mapping.keys() - found.keys():
        raise PlaceholderError("Response is missing a person placeholder")


def check_extraction_placeholders(schema: type, value: Any, mapping: dict[str, str], *, prompt: str) -> None:
    """Let an extraction schema specify which input fields it copies."""
    if not mapping:
        return
    check = getattr(schema, "check_extraction_placeholders", None)
    if check is not None:
        check(value, mapping, prompt=prompt)
    else:
        check_name_placeholders(value, mapping)


def restore_name_values(value: Any, mapping: dict[str, str]) -> Any:
    """Restore structured replies after JSON decoding and before schema validation."""
    if not mapping:
        return value
    if isinstance(value, str):
        return restore_names(value, mapping)
    if isinstance(value, list):
        return [restore_name_values(item, mapping) for item in value]
    if isinstance(value, dict):
        return {restore_names(key, mapping): restore_name_values(item, mapping) for key, item in value.items()}
    return value


def redact_many_for_egress(texts: list[str]) -> list[str]:
    """Redact a batch before it goes to an embedding endpoint.

    Embeddings were the hole in this module's original claim to be "the single
    call site for outbound text". Prompts were redacted; the embedding calls
    that send *every* segment and chunk were not — so with the flag on, the
    complete unredacted transcript still left the machine, one vector at a
    time. Embedding text is egress like any other.
    """
    return [redact_for_egress(text) for text in texts]


def redact_for_egress(text: str, *, force: bool = False) -> str:
    """Redact when the flag is set — or when the caller says this text is
    sensitive whatever the flag says.

    ``force`` exists for content an operator has explicitly marked, where the
    org-wide opt-in is the wrong question. Someone who ticks "sensitive" on a
    contract has already answered it for that file.
    """
    if not (force or is_enabled()):
        return text
    result = redact(text)
    if result.changed:
        logger.info(
            "Redacted %d identifier(s) before egress: %s",
            result.total,
            ", ".join(f"{name}x{count}" for name, count in sorted(result.counts.items())),
        )
    return result.text
