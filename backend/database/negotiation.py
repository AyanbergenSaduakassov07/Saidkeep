"""The negotiation ledger a host keeps by hand. Staff only: never part of any guest payload."""

from __future__ import annotations

from sqlalchemy import Column, DateTime, ForeignKey, String, Text

from .models import Base, _utcnow, _uuid

NEGOTIATION_KINDS = ("red_line", "we_gave", "they_gave")


class NegotiationItem(Base):
    """A red line set before the talks, or a concession noted during them."""

    __tablename__ = "negotiation_items"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    # The cascade is what removes these when retention deletes the meeting row.
    meeting_id = Column(String, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)
    text = Column(Text, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
