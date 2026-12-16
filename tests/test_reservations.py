"""Tests anti-double-réservation : transaction, conflits, concurrence."""

import threading
from datetime import date, timedelta

import pytest

import app as nails


def _next_open_day() -> str:
    """Prochain jour d'ouverture (lundi-vendredi) à partir de demain."""
    d = date.today() + timedelta(days=1)
    while d.weekday() not in nails.OPENING_HOURS:
        d += timedelta(days=1)
    return d.isoformat()


@pytest.fixture()
def client():
    nails.app.config["TESTING"] = True
    nails._LOGIN_FAILURES.clear()
    with nails.app.test_client() as c:
        yield c


def _book(client, day, start="09:00", name="Cliente Test"):
    return client.post(
        "/book",
        json={
            "service_id": "ong_semi_perm",
            "appt_date": day,
            "start_time": start,
            "client_name": name,
            "client_phone": "0600000000",
        },
    )


def _count_appointments(day, start=None):
    conn = nails.get_db_connection()
    cur = conn.cursor()
    if start:
        cur.execute(
            "SELECT COUNT(*) AS n FROM appointments WHERE appt_date = ? AND start_time = ? AND status = 'confirmed'",
            (day, start),
        )
    else:
        cur.execute(
            "SELECT COUNT(*) AS n FROM appointments WHERE appt_date = ? AND status = 'confirmed'",
            (day,),
        )
    n = cur.fetchone()["n"]
    cur.close()
    conn.close()
    return n


def test_reservation_ok_puis_doublon_refuse(client):
    day = _next_open_day()
    res = _book(client, day)
    assert res.status_code == 200
    assert res.get_json()["ok"] is True

    res = _book(client, day, name="Autre Cliente")
    assert res.status_code == 409
    assert _count_appointments(day, "09:00") == 1


def test_reservation_chevauchement_refuse(client):
    day = _next_open_day()
    assert _book(client, day, start="13:00").status_code == 200
    # 13:30 chevauche le RDV de 13:00 (45 min + 5 min de battement).
    res = _book(client, day, start="13:30", name="Autre Cliente")
    assert res.status_code == 409


def test_reservations_simultanees_une_seule_reussit():
    day = _next_open_day()
    results = []

    def worker(name):
        with nails.app.test_client() as c:
            res = _book(c, day, start="10:00", name=name)
            results.append(res.status_code)

    threads = [threading.Thread(target=worker, args=(f"Cliente {i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == [200, 409, 409, 409]
    assert _count_appointments(day, "10:00") == 1


def test_reservation_jour_ferme_refusee(client):
    # Prochain dimanche : fermé.
    d = date.today() + timedelta(days=1)
    while d.weekday() != 6:
        d += timedelta(days=1)
    res = _book(client, d.isoformat())
    assert res.status_code == 409


def test_admin_ajout_en_conflit_refuse_avec_banniere(client):
    day = _next_open_day()
    assert _book(client, day, start="11:00").status_code == 200

    client.post(
        "/admin/login",
        data={"password": "mot-de-passe-de-test"},
        base_url="https://localhost",
    )
    res = client.post(
        "/admin/add-appointment",
        data={
            "service_id": "ong_semi_perm",
            "appt_date": day,
            "start_time": "11:00",
            "client_name": "Cliente Admin",
            "client_phone": "0600000000",
        },
        base_url="https://localhost",
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "erreur=conflit" in res.headers["Location"]
    assert _count_appointments(day, "11:00") == 1

    res = client.get("/admin?erreur=conflit", base_url="https://localhost")
    assert "chevauche" in res.get_data(as_text=True)
