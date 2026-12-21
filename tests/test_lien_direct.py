"""Tests du lien direct ?service=<id> depuis le site vitrine.

La page d'accueil doit contenir le mécanisme de pré-sélection, et chaque
identifiant de prestation exposé aux boutons « Réserver » du site vitrine
doit exister dans SERVICES (sinon le lien retombe silencieusement sur le
parcours normal, sans pré-sélection).
"""

import pytest

import app as nails


@pytest.fixture()
def client():
    nails.app.config["TESTING"] = True
    nails._LOGIN_FAILURES.clear()
    with nails.app.test_client() as c:
        yield c


def test_page_contient_la_preselection_par_url(client):
    html = client.get("/").get_data(as_text=True)
    assert "preselectServiceFromUrl" in html
    assert 'params.get("service")' in html
    assert "URLSearchParams" in html


def test_chaque_service_est_lien_direct_compatible(client):
    html = client.get("/").get_data(as_text=True)
    for svc in nails.SERVICES:
        # L'id doit être présent dans ALL_SERVICES rendu côté page,
        # sinon ?service=<id> ne peut pas le retrouver.
        assert f'"{svc["id"]}"' in html, svc["id"]
        assert svc["id"] in nails.SERVICES_BY_ID


def test_categories_des_services_ont_une_sous_categorie():
    # La pré-sélection cherche la sous-catégorie via les listes d'ids du
    # template ; on vérifie ici le pendant serveur : chaque catégorie
    # utilisée par SERVICES est bien l'une des 4 catégories de l'interface.
    categories_interface = {"Épilation", "Onglerie", "Cils", "Blanchiment"}
    for svc in nails.SERVICES:
        assert svc["category"] in categories_interface, svc["id"]
