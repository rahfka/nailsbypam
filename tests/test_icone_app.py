import base64
import json
import struct
from pathlib import Path

from icones_app import ICONES

ROOT = Path(__file__).resolve().parents[1]


def png_size(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_manifest_icons_locales_aux_bonnes_dimensions():
    manifest = json.loads((ROOT / "static/manifest.json").read_text())
    assert manifest["icons"]
    for icon in manifest["icons"]:
        assert icon["src"].startswith("/icones/"), icon
        declared = tuple(int(n) for n in icon["sizes"].split("x"))
        data = base64.b64decode(ICONES[icon["src"].rsplit("/", 1)[1]])
        assert png_size(data) == declared


def test_apple_touch_icon_local_180():
    html = (ROOT / "templates/index.html").read_text()
    assert 'rel="apple-touch-icon" href="/icones/apple-touch-icon.png"' in html
    data = base64.b64decode(ICONES["apple-touch-icon.png"])
    assert png_size(data) == (180, 180)


def test_route_icones_et_statiques_intacts():
    import app as app_module

    client = app_module.app.test_client()
    for nom in ICONES:
        reponse = client.get(f"/icones/{nom}")
        assert reponse.status_code == 200, nom
        assert reponse.content_type == "image/png"
    assert client.get("/static/manifest.json").status_code == 200
    assert client.get("/icones/inconnu.png").status_code == 404
