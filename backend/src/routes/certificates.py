"""Issue, retract and read duration certificates."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.schemas.certificates import (
    CertificateListItem, CertificateRead, SessionDetail, SessionInput, SessionItem, TicketInput,
)
from src.security import current_user, require
from src.services import certificates


router = APIRouter(tags=["Duration certificates"])


@router.get("/desk-sessions", response_model=list[SessionItem])
def list_sessions(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return certificates.list_sessions(limit, offset)


@router.post("/desk-sessions", response_model=SessionItem, status_code=201)
def create_session(data: SessionInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"session:{user['id']}", 20):
        raise Problem(429, "session_limited", "Session quota reached.")
    return certificates.create_session(data, user["id"])


@router.get("/desk-sessions/{session_id}", response_model=SessionDetail)
def session_detail(session_id: UUID, _user=Depends(current_user)):
    return certificates.session_detail(session_id)


@router.post("/desk-sessions/{session_id}/tickets", response_model=SessionDetail)
def record_ticket(session_id: UUID, data: TicketInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"ticket:{user['id']}", 30):
        raise Problem(429, "ticket_limited", "Ticket quota reached.")
    return certificates.record_ticket(session_id, data, user["id"])


@router.post(
    "/desk-sessions/{session_id}/certificates",
    response_model=list[CertificateListItem],
    status_code=201,
)
def issue_certificates(
    session_id: UUID,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"certify:{user['id']}", 30):
        raise Problem(429, "certificate_limited", "Certificate quota reached.")
    return certificates.issue_certificates(session_id, user["id"], key)


@router.get("/certificates/{certificate_number}", response_model=CertificateRead)
def read_certificate(certificate_number: str, _user=Depends(current_user)):
    return certificates.read_certificate(certificate_number)
