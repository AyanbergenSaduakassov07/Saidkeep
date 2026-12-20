"""Organization people directory."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..meetings.accounts import list_people
from .scoping import request_db

router = APIRouter(tags=["people"])


class PersonOut(BaseModel):
    id: str
    name: str | None
    is_active: bool


@router.get("/api/people", response_model=list[PersonOut])
async def get_people(db: Session = Depends(request_db)) -> list[PersonOut]:
    return [
        PersonOut(id=user_id, name=name, is_active=is_active)
        for user_id, name, is_active in list_people(db, db.info["actor"].org_id)
    ]
