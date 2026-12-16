"""Tests PR3 : fuseau Paris, créneaux passés, endpoint status minimisé."""

from datetime import date, datetime, timedelta

import pytest

import app as nails


@pytest.fixture()
def client():
    nails.app.config["TESTING"] = True
    nails._LOGIN_FAILURES.clear()
    with nails.app.test_client() as c:
        yield c


def _next_open_day() -> str:
    d = date.today() + timedelta(days=1)
    while d.weekday() not in nails.OPENING_HOURS:
        d += timedelta(days=1)
    return d.isoformat()


def _book(client, day, start, notes=""):
    return client.post(
        "/book",
        json={
            "service_id": "ong_semi_perm",
            "appt_date": day,
            "start_time": start,
            "client_name": "Cliente Status",
            "client_phone": "0600000000",
            "notes": notes,
        },
    )


def test_creneaux_passes_du_jour_exclus(monkeypatch):
    # Un lundi à 10:00 heure de Paris : aucun créneau ≤ 10:00 proposé.
    monday = date(2026, 12, 21)
    fake_now = datetime(2026, 12, 21, 10, 0, tzinfo=nails.PARIS_TZ)
    monkeypatch.setattr(nails, "_paris_now", lambda: fake_now)
    slots = nails.compute_slots(monday, 45, [])
    assert slots, "des créneaux doivent rester après 10:00"
    assert all(s["start"] > "10:00" for s in slots)
    assert slots[0]["start"] == "10:15"


def test_creneaux_jour_futur_inchanges(monkeypatch):
    monday = date(2026, 12, 21)
    fake_now = datetime(2026, 12, 20, 10, 0, tzinfo=nails.PARIS_TZ)
    monkeypatch.setattr(nails, "_paris_now", lambda: fake_now)
    slots = nails.compute_slots(monday, 45, [])
    # Le lundi ouvre à 09:00 : un jour futur propose tous ses créneaux.
    assert slots[0]["start"] == "09:00"


def test_status_sans_notes_ni_coordonnees(client):
    day = _next_open_day()
    res = _book(client, day, "14:00", notes="Allergie au latex, ne pas diffuser")
    assert res.status_code == 200

    res = client.get(
        "/api/brainbot/status",
        headers={"Authorization": "Bearer secret-orchestrateur-de-test"},
    )
    assert res.status_code == 200
    body = res.get_data(as_text=True)
    data = res.get_json()
    assert "Allergie" not in body
    assert "0600000000" not in body
    for appt in data["upcoming_appointments"]:
        assert "notes" not in appt
        assert "phone" not in appt
        assert "email" not in appt
    assert data["today"] == nails._paris_now().strftime("%Y-%m-%d")
    assert len(data["upcoming_appointments"]) <= 10


def test_status_stats_coherentes(client):
    day = _next_open_day()
    assert _book(client, day, "15:00").status_code == 200
    res = client.get(
        "/api/brainbot/status",
        headers={"Authorization": "Bearer secret-orchestrateur-de-test"},
    )
    data = res.get_json()
    assert data["stats"]["confirmed_total"] >= 1
    assert data["stats"]["ca_month_eur"] >= 30
    assert any(a["date"] == day for a in data["upcoming_appointments"])
