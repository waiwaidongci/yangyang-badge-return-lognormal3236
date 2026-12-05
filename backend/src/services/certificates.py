"""Issue, retract and read duration certificates for desk sessions.

A certificate is only ever issued when the approved model's weighted matchings
put at least the quorum of total weight behind one number/stamp pair.  A late
double ticket pins that pair for the session and re-scores everybody; a
certificate whose recorded pair falls below the quorum is voided and stays
readable under its original number.  Issuance and tickets share a per-session
row lock, so whichever arrives first is the state the other sees.
"""

import hashlib
import json
import secrets
from datetime import datetime, timezone

from src.database import pool
from src.domain import duration_model, matching
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, certificates, runs


def _checksum(entries, exits):
    payload = {
        "entries": sorted(
            (entry["number"], entry["entry_at"].astimezone(timezone.utc).isoformat())
            for entry in entries
        ),
        "exits": sorted(
            (exit["stamp"], exit["exit_at"].astimezone(timezone.utc).isoformat())
            for exit in exits
        ),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
    ).hexdigest()


def _approved_components(conn, run_id):
    run = runs.require_run(conn, run_id)
    if run["state"] != RunState.SUCCEEDED:
        raise Problem(409, "run_not_ready", "The duration model run must finish before use.")
    review = runs.fetch_review(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "model_not_approved", "The duration model run must be approved.")
    try:
        return duration_model.components_from_report(run["report"])
    except ValueError as error:
        raise Problem(409, "model_unusable", str(error)) from None


def _lock_session(conn, session_id):
    session = conn.execute(
        "SELECT * FROM desk_sessions WHERE id=%s FOR UPDATE", (session_id,),
    ).fetchone()
    if session is None:
        raise Problem(404, "session_missing", "Desk session was not found.")
    return session


def _state(conn, session_id, components, pins):
    entries = certificates.entries(conn, session_id)
    exits = certificates.exits(conn, session_id)
    try:
        result = matching.analyze(entries, exits, components, pins)
    except ValueError as error:
        raise Problem(409, "session_unscoreable", str(error)) from None
    return entries, exits, result


def _share(entries, exits, components, pins, number, stamp):
    try:
        return matching.share_of(entries, exits, components, number, stamp, pins)
    except ValueError:
        return 0.0


def create_session(data, actor_id):
    entries = [entry.model_dump() for entry in data.entries]
    exits = [exit.model_dump() for exit in data.exits]
    try:
        matching.validate(entries, exits, ())
    except ValueError as error:
        raise Problem(422, "invalid_session", str(error)) from None
    checksum = _checksum(entries, exits)
    with pool.connection() as conn:
        components = _approved_components(conn, data.run_id)
        try:
            matching.analyze(entries, exits, components)
        except ValueError as error:
            raise Problem(422, "unscoreable_session", str(error)) from None
        row, created = certificates.insert_session(
            conn, data.name, checksum, data.run_id, entries, exits, actor_id,
        )
        if row["checksum"] != checksum:
            raise Problem(409, "session_name_conflict", "That session name holds different marks.")
        if created:
            audit.record(conn, actor_id, "session.created", row["id"], {"checksum": checksum})
    return row


def _certificate_payload(row):
    return {
        "certificate_number": row["certificate_number"],
        "session_id": row["session_id"],
        "number": row["number"],
        "stamp": row["stamp"],
        "dwell_seconds": float(row["dwell_seconds"]),
        "issued_share": float(row["issued_share"]),
        "status": row["status"],
        "issued_at": row["issued_at"],
        "voided_at": row.get("voided_at"),
        "void_reason": row.get("void_reason"),
    }


def _void(conn, session_id, certificate_number, reason, actor_id):
    when = datetime.now(timezone.utc)
    voided = certificates.void_certificate(conn, certificate_number, reason, when)
    if voided is not None:
        audit.record(conn, actor_id, "certificate.voided", session_id, {
            "certificate_number": certificate_number, "reason": reason,
        })
    return voided


def _issue_one(conn, session_id, number, decision, actor_id):
    """Reuse a still-qualified certificate, otherwise issue a fresh number."""
    previous = certificates.valid_certificate(conn, session_id, number["number"])
    if previous is not None:
        if previous["stamp"] == decision["best_stamp"]:
            return previous["certificate_number"]
        _void(conn, session_id, previous["certificate_number"],
              "Superseded by a different qualified pairing.", actor_id)
    for _ in range(5):
        certificate_number = f"DC-{secrets.token_hex(10).upper()}"
        row = certificates.insert_certificate(
            conn, session_id, number["number"], decision["best_stamp"],
            decision["dwell_seconds"], decision["best_share"], certificate_number, actor_id,
        )
        if row is not None:
            return row["certificate_number"]
    raise Problem(500, "certificate_number_exhausted", "Could not allocate a unique certificate number.")


def issue_certificates(session_id, actor_id, request_key):
    with pool.connection() as conn:
        session = _lock_session(conn, session_id)
        if request_key is not None:
            prior = certificates.request_numbers(conn, session_id, request_key)
            if prior is not None:
                return [
                    _certificate_payload(certificates.certificate_by_number(conn, number))
                    for number in prior["certificate_numbers"]
                ]
        components = _approved_components(conn, session["run_id"])
        pins = [(pin["number"], pin["stamp"]) for pin in certificates.pins(conn, session_id)]
        _, _, result = _state(conn, session_id, components, pins)
        qualified = [number for number in result["numbers"] if number["qualified"]]
        issued = [
            _issue_one(conn, session_id, number, number, actor_id) for number in qualified
        ]
        if request_key is not None:
            certificates.record_request(conn, session_id, request_key, actor_id, issued)
        audit.record(conn, actor_id, "certificate.issued", session_id, {"count": len(issued)})
        return [
            _certificate_payload(certificates.certificate_by_number(conn, number))
            for number in issued
        ]


def record_ticket(session_id, data, actor_id):
    with pool.connection() as conn:
        session = _lock_session(conn, session_id)
        components = _approved_components(conn, session["run_id"])
        numbers = {entry["number"] for entry in certificates.entries(conn, session_id)}
        stamps = {exit["stamp"] for exit in certificates.exits(conn, session_id)}
        if data.number not in numbers or data.stamp not in stamps:
            raise Problem(422, "ticket_outside_session",
                          "The ticket names a number or stamp not in this session.")
        entry_at = next(e["entry_at"] for e in certificates.entries(conn, session_id) if e["number"] == data.number)
        exit_at = next(x["exit_at"] for x in certificates.exits(conn, session_id) if x["stamp"] == data.stamp)
        if exit_at <= entry_at:
            raise Problem(422, "ticket_out_of_order",
                          "An exit stamp must be later than the entry number it is pinned to.")
        existing, created = certificates.insert_pin(
            conn, session_id, data.number, data.stamp, data.ticket_ref, actor_id,
        )
        if existing is None:
            raise Problem(409, "ticket_conflict",
                          "That number or stamp is already pinned to another pair.")
        if created:
            audit.record(conn, actor_id, "ticket.recorded", session_id,
                         {"number": data.number, "stamp": data.stamp})
        pins = [(pin["number"], pin["stamp"]) for pin in certificates.pins(conn, session_id)]
        entries, exits, result = _state(conn, session_id, components, pins)
        for certificate in certificates.list_certificates(conn, session_id):
            if certificate["status"] != "valid":
                continue
            share = _share(entries, exits, components, pins,
                           certificate["number"], certificate["stamp"])
            if not matching.qualifies(share):
                _void(conn, session_id, certificate["certificate_number"],
                      "Late ticket pushed the pinned share below the quorum.", actor_id)
        return _session_detail(conn, session)


def _session_detail(conn, session):
    components = _approved_components(conn, session["run_id"])
    pins = [(pin["number"], pin["stamp"]) for pin in certificates.pins(conn, session["id"])]
    entries, exits, result = _state(conn, session["id"], components, pins)
    return {
        **session,
        "entries": entries,
        "exits": exits,
        "pins": certificates.pins(conn, session["id"]),
        "admissible_pairings": result["admissible_pairings"],
        "numbers": [
            {
                "number": number["number"],
                "best_stamp": number["best_stamp"],
                "best_share": round(number["best_share"], 6),
                "dwell_seconds": number["dwell_seconds"],
                "qualified": number["qualified"],
            }
            for number in result["numbers"]
        ],
        "certificates": [
            _certificate_payload(row) for row in certificates.list_certificates(conn, session["id"])
        ],
    }


def session_detail(session_id):
    with pool.connection() as conn:
        session = certificates.session_row(conn, session_id)
        if session is None:
            raise Problem(404, "session_missing", "Desk session was not found.")
        return _session_detail(conn, session)


def list_sessions(limit, offset):
    with pool.connection() as conn:
        return certificates.list_sessions(conn, limit, offset)


def read_certificate(certificate_number):
    with pool.connection() as conn:
        row = certificates.certificate_by_number(conn, certificate_number)
        if row is None:
            raise Problem(404, "certificate_missing", "Duration certificate was not found.")
        session = certificates.session_row(conn, row["session_id"])
        components = _approved_components(conn, session["run_id"])
        pins = [(pin["number"], pin["stamp"]) for pin in certificates.pins(conn, row["session_id"])]
        entries = certificates.entries(conn, row["session_id"])
        exits = certificates.exits(conn, row["session_id"])
        current_share = _share(entries, exits, components, pins, row["number"], row["stamp"])
        effective = row["status"] == "valid" and matching.qualifies(current_share)
        return {
            **_certificate_payload(row),
            "session_name": session["name"],
            "current_share": round(current_share, 6),
            "effective": effective,
            "voided_because": (
                None if effective else
                row["void_reason"] or "The current pinned share is below the quorum."
            ),
        }
