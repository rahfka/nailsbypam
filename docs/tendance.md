# Bot Tendance hebdomadaire

Publie chaque lundi vers 9 h (heure de Paris) un article « tendance du
moment » sur nailsbypam.fr : ongles, épilation, cils, blanchiment ou
beauté générale, avec un angle local Toulouse / Blagnac, un encadré
réservation en lien direct (`?service=<id>`) et un lien vers la page
Prestations. Un seul article par semaine ISO (état : `tendance/history.json`).

## Mise en service (gestes uniques)

1. **Créer le workflow** `.github/workflows/tendance.yml` dans ce dépôt
   avec exactement ce contenu :

```yaml
name: Tendance hebdomadaire

on:
  workflow_dispatch:
  schedule:
    - cron: "0 8 * * 1"

permissions:
  contents: write

jobs:
  tendance:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Installer les dépendances
        run: pip install requests feedparser
      - name: Publier l'article Tendance
        env:
          WP_URL: https://www.nailsbypam.fr
          WP_USER: ${{ secrets.WP_USER }}
          WP_APP_PASS: ${{ secrets.WP_APP_PASS }}
          BRAINBOT_URL: https://brainbot-wknq.onrender.com
          BRAINBOT_BOT_KEY: nailsbypam
          BRAINBOT_BOT_TOKEN: ${{ secrets.BRAINBOT_BOT_TOKEN }}
        run: python tendance_bot.py
      - name: Commit de l'historique
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          git add tendance/history.json
          git diff --cached --quiet || git commit -m "tendance: historique hebdomadaire"
          git push
```

2. **Secrets GitHub** (Settings → Secrets and variables → Actions) :
   - `WP_USER` : l'identifiant admin WordPress de nailsbypam.fr.
   - `WP_APP_PASS` : un mot de passe d'application WordPress
     (wp-admin → Profil → Mots de passe d'application → « tendance-bot »).
   - `BRAINBOT_BOT_TOKEN` : la valeur de la variable du même nom sur le
     service Render nailsbypam (copiée depuis Render, jamais dans un chat).

3. **Brainbot** : le job de dispatch « nailsbypam-tendance » (lundi 9 h
   Paris) déclenche ce workflow ; le PAT de dispatch doit inclure le
   dépôt `rahfka/nailsbypam`. Les capabilities `groq` et `unsplash`
   doivent être activées pour le bot `nailsbypam` dans brainbot.

Le cron GitHub du lundi 8 h UTC reste en secours ; l'idempotence par
semaine ISO empêche tout doublon si les deux déclencheurs tirent.
