"""One interface every external-system connector implements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class ConnectorError(RuntimeError):
    """The external system refused or could not be reached; safe to show to the host.

    ``ambiguous`` means the request may have been applied (timeout, 5xx on a create), so a blind retry could duplicate.

    ``unreachable`` means the system itself is failing (no connection, timeout, 5xx), not this one request.

    ``gone`` means the external object no longer exists (deleted on their side), so an update can become a create.
    """

    def __init__(self, message: str, *, ambiguous: bool = False, gone: bool = False, unreachable: bool = False) -> None:
        super().__init__(message)
        self.ambiguous = ambiguous
        self.gone = gone
        self.unreachable = unreachable


class PushInProgressError(ConnectorError):
    """Another push for the same record is running or may have half-finished."""


@dataclass(frozen=True)
class TaskPayload:
    title: str
    description: str
    deadline: str | None = None
    responsible_email: str | None = None


class Connector(Protocol):
    system: str

    def push_task(self, task: TaskPayload, external_id: str | None = None) -> str:
        """Create the task, or update it when ``external_id`` is given. Returns the external id."""
        ...

    def health(self) -> bool: ...
