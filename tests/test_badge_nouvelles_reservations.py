"""Tests pastille nouvelles réservations admin."""

from datetime import date, timedelta

import pytest

import app as nails


def _next_open_day(offset=1):
    d = date.today() + timedelta(days=offset)
    while d.weekday() not in nails.OPENING_HOURS:
        d += timedelta(days=1)
    return d.isoformat()


@pytest.fixture()
def client():
    nails.app.config["TESTING"] = True
    nails._LOGIN_FAILURES.clear()
    with nails.app.test_client() as c:
        yield c


def _login(client):
    return client.post(
        "/admin/login",
        data={"password": "mot-de-passe-de-test"},
        base_url="https://localhost",
    )


def _book(client, day, start="09:00"):
    return client.post(
        "/book",
        json={
            "service_id": "ong_semi_perm",
            "appt_date": day,
            "start_time": start,
            "client_name": "Cliente Badge",
            "client_phone": "0600000000",
        },
    )


def test_badge_compte_puis_marque_vu_a_l_ouverture(client):
    day = _next_open_day(30)
    assert _book(client, day).status_code == 200
    _login(client)
    res = client.get("/admin/nouvelles-reservations.json", base_url="https://localhost")
    assert res.get_json()["nouvelles_reservations"] >= 1
    # Lecture seule : le compte ne bouge pas.
    res2 = client.get("/admin/nouvelles-reservations.json", base_url="https://localhost")
    assert res2.get_json() == res.get_json()
    page = client.get("/admin", base_url="https://localhost").get_data(as_text=True)
    assert "NOUVEAU" in page
    res3 = client.get("/admin/nouvelles-reservations.json", base_url="https://localhost")
    assert res3.get_json()["nouvelles_reservations"] == 0


def test_badge_endpoint_sans_session_refuse(client):
    res = client.get("/admin/nouvelles-reservations.json", follow_redirects=False)
    assert res.status_code in (302, 401, 403)


def test_rdv_admin_ne_compte_pas_comme_nouveau(client):
    _login(client)
    client.get("/admin", base_url="https://localhost")  # repart à zéro
    day = _next_open_day(37)
    client.post(
        "/admin/add-appointment",
        data={
            "service_id": "ong_semi_perm",
            "appt_date": day,
            "start_time": "09:00",
            "client_name": "Cliente Admin",
            "client_phone": "0600000000",
        },
        base_url="https://localhost",
    )
    res = client.get("/admin/nouvelles-reservations.json", base_url="https://localhost")
    assert res.get_json()["nouvelles_reservations"] == 0


def test_lien_admin_invisible_pour_clientes(client):
    page = client.get("/").get_data(as_text=True)
    assert "Accès gestionnaire" not in page
    assert "Espace gestionnaire" not in page
    assert 'id="titre-institut"' in page  # appui long discret


def test_lien_admin_visible_si_connectee(client):
    _login(client)
    page = client.get("/", base_url="https://localhost").get_data(as_text=True)
    assert "Espace gestionnaire" in page
