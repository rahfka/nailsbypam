"""Tests du bot Tendance hebdomadaire (logique pure, aucun réseau)."""

from datetime import date

import tendance_bot as tb


def test_iso_week_key():
    assert tb.iso_week_key(date(2026, 12, 21)) == "2026-W52"


def test_rotation_sans_repetition_immediate():
    history = [{"week": "2026-W51", "theme": "onglerie"}]
    theme = tb.theme_for_week(date(2026, 12, 21), history)
    assert theme["key"] != "onglerie" or len(tb.THEMES) == 1


def test_idempotence_semaine():
    history = [{"week": "2026-W52", "theme": "cils"}]
    assert tb.already_published_this_week(history, date(2026, 12, 21)) is True
    assert tb.already_published_this_week(history, date(2026, 12, 28)) is False


def test_comptage_mots_et_remplissage():
    html = "<p>Bonjour le monde</p><p>Les éléments fournis ne précisent pas ce point.</p>"
    assert tb.count_words(html) == 11
    assert tb.count_meta_fillers(html) == 1


def test_cta_lien_direct_et_prestations():
    html = tb.build_cta_html(tb.THEMES[0])
    assert "service=ong_pose_gel" in html
    assert "/prestations/" in html
    assert "Toulouse" in html


def test_faq_schema_valide():
    faq = [{"question": "Q ?", "answer": "R."}]
    html = tb.build_faq_schema(faq)
    assert "FAQPage" in html
    assert "Q ?" in html


def test_assemblage_contenu():
    article = {
        "content_html": "<p>Corps de l'article.</p>",
        "faq": [{"question": "Q ?", "answer": "R."}],
    }
    content = tb.assemble_content(article, tb.THEMES[2])
    assert "Corps de l'article" in content
    assert "Questions fréquentes" in content
    assert "service=cils_cil_a_cil" in content


def test_chaque_theme_a_un_service_valide():
    import app as nails

    for theme in tb.THEMES:
        assert theme["service_id"] in nails.SERVICES_BY_ID, theme["key"]


def test_extraction_json():
    data = tb._extract_json('texte {"title": "X"} fin')
    assert data == {"title": "X"}
    assert tb._extract_json("pas de json") is None


def test_secours_wikimedia_si_unsplash_echoue(monkeypatch):
    monkeypatch.setattr(tb, "_photo_unsplash", lambda q: None)
    monkeypatch.setattr(tb, "_photo_pixabay", lambda q: None)
    monkeypatch.setattr(tb, "_photo_wikimedia", lambda q: 4242)
    assert tb.upload_photo("nail art") == 4242


def test_pixabay_avant_wikimedia(monkeypatch):
    monkeypatch.setattr(tb, "_photo_unsplash", lambda q: None)
    monkeypatch.setattr(tb, "_photo_pixabay", lambda q: 333)
    monkeypatch.setattr(tb, "_photo_wikimedia", lambda q: 4242)
    assert tb.upload_photo("nail art") == 333


def test_unsplash_prioritaire(monkeypatch):
    monkeypatch.setattr(tb, "_photo_unsplash", lambda q: 111)
    monkeypatch.setattr(tb, "_photo_wikimedia", lambda q: 222)
    assert tb.upload_photo("nail art") == 111


class _FakeResp:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def test_fetch_brainbot_key_retry_cold_start(monkeypatch):
    """Cold start brainbot : 2 timeouts puis succès, backoff appliqué."""
    calls = []
    sleeps = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(timeout)
        if len(calls) < 3:
            raise tb.requests.Timeout("cold start")
        return _FakeResp(200, {"status": "ok", "key": "cle-test"})

    monkeypatch.setattr(tb, "BRAINBOT_URL", "https://brainbot.example")
    monkeypatch.setattr(tb.requests, "get", fake_get)
    key = tb.fetch_brainbot_key("groq", sleep=sleeps.append)
    assert key == "cle-test"
    assert calls == [20, 30, 45]
    assert sleeps == [5, 10]


def test_fetch_brainbot_key_refus_non_reessaye(monkeypatch):
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(timeout)
        return _FakeResp(403)

    monkeypatch.setattr(tb, "BRAINBOT_URL", "https://brainbot.example")
    monkeypatch.setattr(tb.requests, "get", fake_get)
    assert tb.fetch_brainbot_key("groq", sleep=lambda s: None) == ""
    assert calls == [20]


def test_fetch_brainbot_key_abandon_apres_5(monkeypatch):
    calls = []
    sleeps = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(timeout)
        return _FakeResp(503)

    monkeypatch.setattr(tb, "BRAINBOT_URL", "https://brainbot.example")
    monkeypatch.setattr(tb.requests, "get", fake_get)
    assert tb.fetch_brainbot_key("groq", sleep=sleeps.append) == ""
    assert calls == [20, 30, 45, 60, 60]
    assert sleeps == [5, 10, 20, 30]
