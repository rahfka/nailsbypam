"""Environnement de test : secrets factices et base SQLite temporaire.

app.py lit ses secrets dès l'import et initialise la base : on pose des
valeurs de test et on se place dans un dossier temporaire avant l'import.
Aucun appel réseau réel n'est fait par les tests.
"""

import os
import tempfile

os.environ.setdefault("ADMIN_PASSWORD", "mot-de-passe-de-test")
os.environ.setdefault("SECRET_KEY", "cle-de-session-de-test")
os.environ.setdefault("ORCHESTRATOR_SECRET", "secret-orchestrateur-de-test")
os.environ.setdefault("DATABASE_URL", "")
os.environ.setdefault("BRAINBOT_URL", "")

os.chdir(tempfile.mkdtemp(prefix="nailsbypam-tests-"))
