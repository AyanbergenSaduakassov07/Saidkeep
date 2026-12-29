"""The meeting copilot's conversation, one row per question and answer.

``create_all`` adds the table to existing databases. The cascading foreign keys
remove a conversation with its meeting (retention, live cleanup) or its user.
Segment text is not copied here: citations are rebuilt from the segment ids.
"""

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, String, Text

from .models import Base, _utcnow, _uuid


class CopilotTurn(Base):
    __tablename__ = "copilot_turns"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    # NULL is the shared-key actor, who has no account.
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    question = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    segment_ids = Column(JSON, nullable=False, default=list)
    not_discussed = Column(Boolean, nullable=False, default=False)
    unsupported = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
