"""Persist desk sessions, late-ticket pins and duration certificates."""

from uuid import uuid4


SUMMARY = "id, name, run_id, checksum, created_at"


def insert_session(conn, name, checksum, run_id, entries, exits, actor_id):
    session_id = uuid4()
    created = conn.execute(
        f"INSERT INTO desk_sessions(id,name,run_id,checksum,created_by) "
        f"VALUES (%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING RETURNING {SUMMARY}",
        (session_id, name, run_id, checksum, actor_id),
    ).fetchone()
    if created is None:
        return conn.execute(f"SELECT {SUMMARY} FROM desk_sessions WHERE name=%s", (name,)).fetchone(), False
    for entry in entries:
        conn.execute(
            "INSERT INTO desk_session_entries(session_id,number,entry_at) VALUES (%s,%s,%s)",
            (session_id, entry["number"], entry["entry_at"]),
        )
    for exit in exits:
        conn.execute(
            "INSERT INTO desk_session_exits(session_id,stamp,exit_at) VALUES (%s,%s,%s)",
            (session_id, exit["stamp"], exit["exit_at"]),
        )
    return created, True


def session_row(conn, session_id):
    return conn.execute("SELECT * FROM desk_sessions WHERE id=%s", (session_id,)).fetchone()


def entries(conn, session_id):
    return conn.execute(
        "SELECT number, entry_at FROM desk_session_entries WHERE session_id=%s ORDER BY number",
        (session_id,),
    ).fetchall()


def exits(conn, session_id):
    return conn.execute(
        "SELECT stamp, exit_at FROM desk_session_exits WHERE session_id=%s ORDER BY stamp",
        (session_id,),
    ).fetchall()


def pins(conn, session_id):
    return conn.execute(
        """SELECT number, stamp, ticket_ref, recorded_at FROM desk_session_pins
        WHERE session_id=%s ORDER BY number""", (session_id,),
    ).fetchall()


def pin_by_number(conn, session_id, number):
    return conn.execute(
        "SELECT number, stamp, ticket_ref, recorded_at FROM desk_session_pins WHERE session_id=%s AND number=%s",
        (session_id, number),
    ).fetchone()


def list_sessions(conn, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM desk_sessions ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def insert_pin(conn, session_id, number, stamp, ticket_ref, actor_id):
    existing = pin_by_number(conn, session_id, number)
    if existing is not None:
        if existing["stamp"] != stamp:
            return None, "conflict_number"
        return existing, False
    taken = conn.execute(
        "SELECT number FROM desk_session_pins WHERE session_id=%s AND stamp=%s", (session_id, stamp),
    ).fetchone()
    if taken is not None:
        return None, "conflict_stamp"
    conn.execute(
        """INSERT INTO desk_session_pins(session_id,number,stamp,ticket_ref,recorded_by)
        VALUES (%s,%s,%s,%s,%s)""",
        (session_id, number, stamp, ticket_ref, actor_id),
    )
    return pin_by_number(conn, session_id, number), True


def valid_certificate(conn, session_id, number):
    return conn.execute(
        """SELECT certificate_number, number, stamp, dwell_seconds, issued_share,
        status, voided_at, void_reason, issued_at
        FROM duration_certificates WHERE session_id=%s AND number=%s AND status='valid'""",
        (session_id, number),
    ).fetchone()


def certificate_by_number(conn, certificate_number):
    return conn.execute(
        "SELECT * FROM duration_certificates WHERE certificate_number=%s", (certificate_number,),
    ).fetchone()


def list_certificates(conn, session_id):
    return conn.execute(
        """SELECT certificate_number, session_id, number, stamp, dwell_seconds, issued_share,
        status, voided_at, void_reason, issued_at
        FROM duration_certificates WHERE session_id=%s ORDER BY number""",
        (session_id,),
    ).fetchall()


def insert_certificate(conn, session_id, number, stamp, dwell_seconds, issued_share, certificate_number, actor_id):
    created = conn.execute(
        """INSERT INTO duration_certificates(certificate_number,session_id,number,stamp,
            dwell_seconds,issued_share,issued_by) VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (certificate_number) DO NOTHING RETURNING *""",
        (certificate_number, session_id, number, stamp, dwell_seconds, issued_share, actor_id),
    ).fetchone()
    return created


def void_certificate(conn, certificate_number, reason, when):
    return conn.execute(
        """UPDATE duration_certificates SET status='voided', voided_at=%s, void_reason=%s
        WHERE certificate_number=%s AND status='valid' RETURNING certificate_number, number, stamp""",
        (when, reason, certificate_number),
    ).fetchone()


def request_numbers(conn, session_id, request_key):
    return conn.execute(
        "SELECT certificate_numbers FROM certificate_requests WHERE session_id=%s AND request_key=%s",
        (session_id, request_key),
    ).fetchone()


def record_request(conn, session_id, request_key, actor_id, certificate_numbers):
    conn.execute(
        """INSERT INTO certificate_requests(session_id,request_key,created_by,certificate_numbers)
        VALUES (%s,%s,%s,%s) ON CONFLICT (session_id,request_key) DO NOTHING""",
        (session_id, request_key, actor_id, list(certificate_numbers)),
    )
