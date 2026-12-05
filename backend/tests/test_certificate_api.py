"""Integration checks against a live PostgreSQL + Redis + API + worker stack.

Run with the project's real environment, for example:

    DATABASE_URL=postgresql://lab@127.0.0.1:17833/lab \
    REDIS_URL=redis://127.0.0.1:16379/0 JWT_SECRET=... \
    SEED_DEMO=true DEMO_PASSWORD='Local-badge-2026!' \
    pytest backend/tests/test_certificate_api.py -q

The tests are skipped unless ``CERTIFICATE_API_BASE`` points at a running API.
"""
import datetime as dt
import os
import time
import uuid

import httpx
import pytest

BASE = os.getenv("CERTIFICATE_API_BASE", "")
PASSWORD = os.getenv("DEMO_PASSWORD", "Local-badge-2026!")

pytestmark = pytest.mark.skipif(not BASE, reason="set CERTIFICATE_API_BASE to a running API")


@pytest.fixture(scope="module")
def client():
    with httpx.Client(base_url=BASE, timeout=30) as session:
        yield session


@pytest.fixture(scope="module")
def tokens(client):
    cache = {}

    def token(user):
        if user not in cache:
            response = client.post("/api/auth/login", json={"username": user, "password": PASSWORD})
            response.raise_for_status()
            cache[user] = {"Authorization": "Bearer " + response.json()["access_token"]}
        return cache[user]

    return token


@pytest.fixture(scope="module")
def approved_run(client, tokens):
    analyst = tokens("analyst")
    reviewer = tokens("reviewer")
    datasets = client.get("/api/meeting-return-desk-dwell", headers=analyst).json()
    dataset = next(item for item in datasets if item["name"] == "duqiao-return-desk-D61.csv")
    run = client.post("/api/runs", headers=analyst, json={"dataset_id": dataset["id"]}).json()
    for _ in range(120):
        current = client.get(f"/api/runs/{run['id']}", headers=analyst).json()
        if current["state"] in ("succeeded", "failed"):
            break
        time.sleep(0.25)
    assert current["state"] == "succeeded", current
    client.put(f"/api/runs/{run['id']}/review", headers=reviewer,
               json={"verdict": "approve", "note": "approved for certificate tests"})
    return run["id"]


BASE_CLOCK = dt.datetime(2026, 1, 1, 8, 30, tzinfo=dt.timezone.utc)


def at(seconds):
    return (BASE_CLOCK + dt.timedelta(seconds=seconds)).isoformat()


def make_session(client, run_id, entries, exits, analyst):
    body = {
        "name": "T-" + uuid.uuid4().hex[:8], "run_id": run_id,
        "entries": [{"number": number, "entry_at": at(second)} for number, second in entries],
        "exits": [{"stamp": stamp, "exit_at": at(second)} for stamp, second in exits],
    }
    return client.post("/api/desk-sessions", headers=analyst, json=body)


# Share evidence probed from the engine: N1->E0 carries 0.905, so it certifies;
# pinning N2->E1 drops it to 0.892, below the quorum.
LIFECYCLE = {
    "entries": [("N0", 9), ("N1", 92), ("N2", 118)],
    "exits": [("E0", 115), ("E1", 153), ("E2", 172)],
}


def test_symmetric_session_earns_nothing(client, approved_run, tokens):
    analyst = tokens("analyst")
    response = make_session(client, approved_run, [("A", 0), ("B", 0)], [("X", 20), ("Y", 100)], analyst)
    assert response.status_code == 201
    sid = response.json()["id"]
    detail = client.get(f"/api/desk-sessions/{sid}", headers=analyst).json()
    assert all(number["best_share"] < 0.9 for number in detail["numbers"])
    issued = client.post(f"/api/desk-sessions/{sid}/certificates", headers=analyst)
    assert issued.status_code == 201 and issued.json() == []


def test_quorum_certificate_then_late_ticket_voids_it(client, approved_run, tokens):
    analyst = tokens("analyst")
    session = make_session(client, approved_run, LIFECYCLE["entries"], LIFECYCLE["exits"], analyst)
    assert session.status_code == 201
    sid = session.json()["id"]

    issued = client.post(f"/api/desk-sessions/{sid}/certificates",
                         headers={**analyst, "Idempotency-Key": "first"})
    assert issued.status_code == 201
    certificates = issued.json()
    assert len(certificates) == 1
    certified = certificates[0]
    assert certified["number"] == "N1" and certified["stamp"] == "E0"
    assert certified["issued_share"] >= 0.9
    number = certified["certificate_number"]

    before = client.get(f"/api/certificates/{number}", headers=analyst).json()
    assert before["effective"] is True and before["current_share"] >= 0.9

    ticket = client.post(f"/api/desk-sessions/{sid}/tickets", headers=analyst,
                         json={"number": "N2", "stamp": "E1", "ticket_ref": "T-1"})
    assert ticket.status_code == 200
    after = client.get(f"/api/certificates/{number}", headers=analyst).json()
    assert after["status"] == "voided" and after["effective"] is False
    assert after["current_share"] < 0.9 and after["voided_because"]

    replay = client.post(f"/api/desk-sessions/{sid}/certificates",
                         headers={**analyst, "Idempotency-Key": "first"})
    assert [item["certificate_number"] for item in replay.json()] == [number]
    assert replay.json()[0]["status"] == "voided"


def test_tickets_are_idempotent_and_conflicts_rejected(client, approved_run, tokens):
    analyst = tokens("analyst")
    session = make_session(client, approved_run, LIFECYCLE["entries"], LIFECYCLE["exits"], analyst)
    sid = session.json()["id"]
    first = client.post(f"/api/desk-sessions/{sid}/tickets", headers=analyst,
                        json={"number": "N2", "stamp": "E1"})
    assert first.status_code == 200
    again = client.post(f"/api/desk-sessions/{sid}/tickets", headers=analyst,
                        json={"number": "N2", "stamp": "E1"})
    assert again.status_code == 200
    conflict = client.post(f"/api/desk-sessions/{sid}/tickets", headers=analyst,
                           json={"number": "N0", "stamp": "E1"})
    assert conflict.status_code == 409


def test_session_validation_and_roles(client, approved_run, tokens):
    analyst = tokens("analyst")
    reviewer = tokens("reviewer")
    unequal = make_session(client, approved_run, [("A", 0)], [("X", 10), ("Y", 20)], analyst)
    assert unequal.status_code == 422
    reversed_marks = make_session(client, approved_run, [("A", 100), ("B", 100)], [("X", 10), ("Y", 10)], analyst)
    assert reversed_marks.status_code == 422
    assert client.post("/api/desk-sessions", headers=reviewer, json={
        "name": "R-" + uuid.uuid4().hex[:8], "run_id": approved_run,
        "entries": [{"number": "A", "entry_at": at(0)}],
        "exits": [{"stamp": "X", "exit_at": at(10)}],
    }).status_code == 403
