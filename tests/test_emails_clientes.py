"""Confirmation + rappel J-1 : envoi seulement si un envoi est configuré
(API Resend en priorité, SMTP en repli) et email présent, rappel
idempotent, endpoint protégé."""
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
    monkeypatch.setattr(appmod, "RESEND_API_KEY", "")
    monkeypatch.setattr(appmod, "SMTP_HOST", "smtp.exemple.fr")
    monkeypatch.setattr(appmod, "SMTP_USER", "contact@nailsbypam.fr")
    monkeypatch.setattr(appmod, "SMTP_PASSWORD", "secret")
    monkeypatch.setattr(appmod, "MAIL_FROM", "contact@nailsbypam.fr")
    monkeypatch.setattr(appmod.smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent = []


class FakeResponse:
    def __init__(self, status_code=200, text="{}"):
        self.status_code = status_code
        self.text = text


class FakeResend:
    calls = []
    status_code = 200

    @classmethod
    def post(cls, url, headers=None, json=None, timeout=None):
        cls.calls.append({"url": url, "headers": headers, "json": json})
        return FakeResponse(cls.status_code)


def _configure_resend(monkeypatch):
    monkeypatch.setattr(appmod, "RESEND_API_KEY", "re_test")
    monkeypatch.setattr(appmod, "SMTP_HOST", "")
    monkeypatch.setattr(appmod, "MAIL_FROM", "contact@nailsbypam.fr")
    monkeypatch.setattr(appmod.requests, "post", FakeResend.post)
    FakeResend.calls = []
    FakeResend.status_code = 200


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


def test_pas_d_envoi_sans_configuration(monkeypatch):
    monkeypatch.setattr(appmod, "RESEND_API_KEY", "")
    monkeypatch.setattr(appmod, "SMTP_HOST", "")
    assert appmod.send_confirmation_email(
        {"name": "Pose gel", "price": 35}, "2026-12-21", "10:00", "11:00",
        "Camille", "camille@exemple.fr") is False


def test_confirmation_via_resend(monkeypatch):
    _configure_resend(monkeypatch)
    ok = appmod.send_confirmation_email(
        {"name": "Pose gel", "price": 35}, "2026-12-21", "10:00", "11:00",
        "Camille Martin", "camille@exemple.fr")
    assert ok is True
    assert len(FakeResend.calls) == 1
    call = FakeResend.calls[0]
    assert call["url"] == "https://api.resend.com/emails"
    assert call["headers"]["Authorization"] == "Bearer re_test"
    assert call["json"]["from"] == "Nailsbypam <contact@nailsbypam.fr>"
    assert call["json"]["to"] == ["camille@exemple.fr"]
    assert call["json"]["reply_to"] == "contact@nailsbypam.fr"
    assert "lundi 21 décembre 2026" in call["json"]["text"]


def test_resend_prioritaire_sur_smtp(monkeypatch):
    _configure(monkeypatch)
    _configure_resend(monkeypatch)
    monkeypatch.setattr(appmod, "SMTP_HOST", "smtp.exemple.fr")
    assert appmod.send_client_email("camille@exemple.fr", "s", "c") is True
    assert len(FakeResend.calls) == 1
    assert FakeSMTP.sent == []


def test_resend_refus_renvoie_false(monkeypatch):
    _configure_resend(monkeypatch)
    FakeResend.status_code = 422
    assert appmod.send_client_email("camille@exemple.fr", "s", "c") is False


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
