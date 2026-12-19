import importlib.util, os, sys, types
os.environ["BRAINBOT_BOT_TOKEN"] = "tok-test"
# app.py importe Flask/psycopg : on stubbe ce qui n'est pas installé en CI légère
for mod in ("psycopg2", "psycopg2.extras", "psycopg2.pool"):
    sys.modules.setdefault(mod, types.ModuleType(mod))
spec = importlib.util.spec_from_file_location("nails_app_token", os.path.join(os.path.dirname(__file__), "..", "app.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


def test_token_bot_dans_les_en_tetes():
    assert app._brainbot_headers().get("X-Bot-Token") == "tok-test"
