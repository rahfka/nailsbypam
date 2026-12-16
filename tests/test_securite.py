"""Tests de sécurité : connexion admin, fail-closed, sonde healthz."""

import pytest

import app as nails


@pytest.fixture()
def client():
    nails.app.config["TESTING"] = True
    nails._LOGIN_FAILURES.clear()
    with nails.app.test_client() as c:
        yield c


def test_healthz_ok(client):
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.get_json() == {"ok": True}


def test_login_mauvais_mot_de_passe_refuse(client):
    res = client.post("/admin/login", data={"password": "mauvais"})
    assert res.status_code == 200
    assert "Mot de passe incorrect" in res.get_data(as_text=True)


def test_login_bon_mot_de_passe_ouvre_admin(client):
    # base_url https : le cookie de session est Secure, comme en production.
    res = client.post(
        "/admin/login",
        data={"password": "mot-de-passe-de-test"},
        follow_redirects=False,
        base_url="https://localhost",
    )
    assert res.status_code == 302
    assert "/admin" in res.headers["Location"]
    res = client.get("/admin", base_url="https://localhost")
    assert res.status_code == 200


def test_login_ancien_mot_de_passe_par_defaut_refuse(client):
    # L'ancien mot de passe codé en dur ne doit plus fonctionner.
    res = client.post("/admin/login", data={"password": "pam2026"})
    assert res.status_code == 200
    assert "Mot de passe incorrect" in res.get_data(as_text=True)


def test_login_force_brute_bloquee(client):
    for _ in range(nails._LOGIN_MAX_FAILURES):
        client.post("/admin/login", data={"password": "mauvais"})
    res = client.post("/admin/login", data={"password": "mot-de-passe-de-test"})
    assert res.status_code == 429


def test_login_sans_admin_password_configure(client, monkeypatch):
    monkeypatch.setattr(nails, "ADMIN_PASSWORD", "")
    res = client.post("/admin/login", data={"password": "peu-importe"})
    assert res.status_code == 503


def test_status_brainbot_sans_secret_401(client):
    res = client.get("/api/brainbot/status")
    assert res.status_code == 401


def test_status_brainbot_fail_closed_sans_secret_configure(client, monkeypatch):
    monkeypatch.setattr(nails, "ORCHESTRATOR_SECRET", "")
    res = client.get(
        "/api/brainbot/status",
        headers={"Authorization": "Bearer nimporte-quoi"},
    )
    assert res.status_code == 401


def test_status_brainbot_avec_secret_200(client):
    res = client.get(
        "/api/brainbot/status",
        headers={"Authorization": "Bearer secret-orchestrateur-de-test"},
    )
    assert res.status_code == 200
    assert res.get_json()["ok"] is True


def test_debug_paths_supprime(client):
    res = client.get("/debug-paths")
    assert res.status_code == 404


def test_admin_sans_session_redirige_vers_login(client):
    res = client.get("/admin", follow_redirects=False)
    assert res.status_code == 302
    assert "/admin/login" in res.headers["Location"]


def test_cookie_session_securise(client):
    res = client.post("/admin/login", data={"password": "mot-de-passe-de-test"})
    cookie = res.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=Lax" in cookie
