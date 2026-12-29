"""Per-task model routing policy: may this task reach a cloud provider?

Policy per (org, task): ``local_only`` (never leaves this machine),
``cloud_allowed`` (default, today's behaviour) or ``cloud_preferred``, plus an
optional model id. Enforcement is ``enforce``, called from the provider guard
and ``egress_log.logged_call`` -- the places every outbound call passes through.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..database import ModelPolicy, new_session

logger = logging.getLogger(__name__)

# Only tasks with an enforced call site; add diarize/verify/tts when one exists.
TASKS = ("live_asr", "final_asr", "extract", "answer", "translate", "embed")
LOCAL_ONLY, CLOUD_ALLOWED, CLOUD_PREFERRED = "local_only", "cloud_allowed", "cloud_preferred"
POLICIES = (LOCAL_ONLY, CLOUD_ALLOWED, CLOUD_PREFERRED)
INSTALL_POLICY_ENV = "SAIDKEEP_MODEL_POLICY"


class PolicyError(RuntimeError):
    """The org's policy forbids sending this task to a cloud provider."""


@dataclass(frozen=True)
class Resolution:
    policy: str
    model: str | None = None


def _is_cloud(endpoint_host: str | None) -> bool:
    from ..meetings.egress_log import LOCAL_HOSTS

    return not (endpoint_host and endpoint_host in LOCAL_HOSTS)  # unknown host counts as cloud


def _block(task: str, endpoint_host: str | None) -> PolicyError:
    return PolicyError(f"Task {task!r} is local_only; refusing cloud destination {endpoint_host!r}")


def installation_local_only() -> bool:
    """Validate and return the installation-wide cloud model lock."""
    value = os.environ.get(INSTALL_POLICY_ENV, "").strip().lower()
    if value and value != LOCAL_ONLY:
        raise ValueError(f"{INSTALL_POLICY_ENV} must be {LOCAL_ONLY!r} or unset")
    return value == LOCAL_ONLY


def get_policy(db: Session, org_id: str, task: str) -> Resolution:
    row = db.query(ModelPolicy).filter(ModelPolicy.org_id == org_id, ModelPolicy.task == task).first()
    if installation_local_only():
        return Resolution(LOCAL_ONLY, row.model if row else None)
    return Resolution(row.policy, row.model) if row else Resolution(CLOUD_ALLOWED)


def list_policies(db: Session, org_id: str) -> dict[str, Resolution]:
    return {task: get_policy(db, org_id, task) for task in TASKS}


def set_policy(db: Session, org_id: str, task: str, policy: str, model: str | None = None) -> Resolution:
    if task not in TASKS or policy not in POLICIES:
        raise ValueError(f"Unknown task or policy: {task!r}/{policy!r}")
    if installation_local_only() and policy != LOCAL_ONLY:
        raise ValueError(f"{INSTALL_POLICY_ENV} locks all tasks to {LOCAL_ONLY!r}")
    row = db.query(ModelPolicy).filter(ModelPolicy.org_id == org_id, ModelPolicy.task == task).first()
    if row is None:
        row = ModelPolicy(org_id=org_id, task=task)
        db.add(row)
    row.policy, row.model = policy, (model or None)
    db.commit()
    return Resolution(policy, row.model)


def resolve(db: Session, org_id: str, task: str, provider) -> Resolution:
    """The org's policy for ``task``; raises ``PolicyError`` if it is local_only and ``provider`` is cloud.

    ``provider`` is a provider object (``config.base_url``) or an endpoint host string.
    """
    host = provider if isinstance(provider, str) or provider is None else _provider_host(provider)
    resolution = get_policy(db, org_id, task)
    if resolution.policy == LOCAL_ONLY and _is_cloud(host):
        raise _block(task, host)
    return resolution


def _provider_host(provider) -> str | None:
    from ..meetings.egress_log import host_of

    return host_of(provider.config.base_url, default=getattr(provider, "_default_host", lambda: None)())


def enforce_installation(endpoint_host: str | None) -> None:
    """Check the install-wide lock before contacting a model provider."""
    if installation_local_only() and _is_cloud(endpoint_host):
        logger.warning("Blocked cloud call by %s -> %s", INSTALL_POLICY_ENV, endpoint_host)
        raise PolicyError(f"{INSTALL_POLICY_ENV} is {LOCAL_ONLY!r}; refusing cloud destination {endpoint_host!r}")


def enforce(task: str, endpoint_host: str | None, *, org_id: str | None = None) -> None:
    """Raise ``PolicyError`` when a local_only policy forbids this call.

    shortcut: provider singletons do not know their org, so with no org_id any org's local_only
    blocks the task (strictest wins, like redaction); pass org_id through before hosted multi-tenant.
    """
    enforce_installation(endpoint_host)
    if not _is_cloud(endpoint_host):
        return
    db = new_session()
    try:
        query = db.query(ModelPolicy.id).filter(ModelPolicy.task == task, ModelPolicy.policy == LOCAL_ONLY)
        if org_id:
            query = query.filter(ModelPolicy.org_id == org_id)
        blocked = query.first() is not None
    finally:
        db.close()
    if blocked:
        logger.warning("Blocked cloud call for local_only task %s -> %s", task, endpoint_host)
        raise _block(task, endpoint_host)
