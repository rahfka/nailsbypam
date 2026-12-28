"""Confirmation + rappel J-1 : envoi seulement si SMTP configuré et email
présent, rappel idempotent, endpoint protégé."""
from datetime import timedelta

import pytest

import app as appmod


@pytest.fixture()
def client():
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as c:
        yield c


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def _configure(monkeypatch):
    monkeypatch.setattr(appmod, "SMTP_HOST", "smtp.exemple.fr")
    monkeypatch.setattr(appmod, "SMTP_USER", "contact@nailsbypam.fr")
    monkeypatch.setattr(appmod, "SMTP_PASSWORD", "secret")
    monkeypatch.setattr(appmod, "MAIL_FROM", "contact@nailsbypam.fr")
    monkeypatch.setattr(appmod.smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent = []


def test_confirmation_envoyee_si_email(monkeypatch):
    _configure(monkeypatch)
    ok = appmod.send_confirmation_email(
        {"name": "Pose gel", "price": 35}, "2026-12-21", "10:00", "11:00",
        "Camille Martin", "camille@exemple.fr")
    assert ok is True
    assert len(FakeSMTP.sent) == 1
    body = FakeSMTP.sent[0].get_content()
    assert "lundi 21 décembre 2026" in body
    assert "Pose gel" in body


def test_pas_d_envoi_sans_smtp(monkeypatch):
    monkeypatch.setattr(appmod, "SMTP_HOST", "")
    assert appmod.send_confirmation_email(
        {"name": "Pose gel", "price": 35}, "2026-12-21", "10:00", "11:00",
        "Camille", "camille@exemple.fr") is False


def test_pas_d_envoi_sans_email(monkeypatch):
    _configure(monkeypatch)
    assert appmod.send_client_email("", "sujet", "corps") is False
    assert FakeSMTP.sent == []


def test_rappel_j1_idempotent(monkeypatch):
    _configure(monkeypatch)
    appmod.init_db()
    # « Aujourd'hui » figé un dimanche : demain est un lundi, jour d'ouverture.
    from datetime import datetime
    dimanche = datetime(2027, 1, 3, 18, 0, tzinfo=appmod.PARIS_TZ)
    monkeypatch.setattr(appmod, "_paris_now", lambda: dimanche)
    demain = "2027-01-04"
    svc = appmod.SERVICES_BY_ID["ong_pose_gel"]
    slots = appmod.get_available_slots(demain, svc["duration"])
    assert slots
    created, _ = appmod.create_appointment(
        svc, demain, slots[0]["start"], "Camille Martin", "0600000000",
        "camille@exemple.fr", "", "web")
    assert created
    first = appmod.send_due_reminders()
    assert first["sent"] == 1
    second = appmod.send_due_reminders()
    assert second["sent"] == 0  # déjà envoyé : pas de doublon


def test_endpoint_rappels_protege(client):
    r = client.post("/api/reminders/run")
    assert r.status_code == 401


def test_resend_prioritaire_sur_smtp(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(appmod, "RESEND_API_KEY", "re_test")
    calls = []
    class R:
        status_code = 200
    monkeypatch.setattr(appmod.requests, "post",
                        lambda url, json, headers, timeout: calls.append((url, json)) or R())
    assert appmod.send_email("camille@exemple.fr", "s", "b") is True
    assert calls[0][0] == "https://api.resend.com/emails"
    assert FakeSMTP.sent == []  # SMTP non utilisé (bloqué sur Render gratuit)


def test_notification_estheticienne(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(appmod, "RESEND_API_KEY", "")
    monkeypatch.setattr(appmod, "NOTIFY_EMAIL", "contact@nailsbypam.fr")
    assert appmod.notify_esthetician("Nouveau RDV", "détail",
                                     reply_to="camille@exemple.fr") is True
    assert FakeSMTP.sent[0]["To"] == "contact@nailsbypam.fr"
    assert FakeSMTP.sent[0]["Reply-To"] == "camille@exemple.fr"


def test_push_sans_vapid_ne_leve_pas(monkeypatch):
    monkeypatch.setattr(appmod, "VAPID_PUBLIC_KEY", "")
    monkeypatch.setattr(appmod, "VAPID_PRIVATE_KEY", "")
    assert appmod.send_push_admin("t", "b") == 0


def test_push_endpoints_admin_only(client):
    assert client.get("/admin/push/public-key").status_code in (302, 401)
    assert client.post("/admin/push/subscribe", json={}).status_code in (302, 401)
    assert client.post("/admin/push/test").status_code in (302, 401)


def test_sw_root_scope(client):
    r = client.get("/sw.js")
    assert r.status_code == 200
    assert r.headers.get("Service-Worker-Allowed") == "/"
    assert b"showNotification" in r.data
