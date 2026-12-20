# Confirmation + rappel J-1 des clientes

## Ce que fait le code
- À chaque réservation web avec un email renseigné : email de confirmation
  immédiat (prestation, prix, date en français, horaires).
- Rappel la veille : `send_due_reminders()` envoie aux RDV confirmés de
  demain, une seule fois par RDV (colonne `reminder_sent_at`).
- Sans configuration SMTP, aucun email n'est envoyé et l'app fonctionne
  comme avant (alerte Telegram inchangée).

## Configuration (variables d'environnement Render, service nailsbypam-w5yg)
- `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`
  (optionnel, défaut = SMTP_USER). Fournisseur au choix : la messagerie
  de l'hébergeur ou un service gratuit type Resend (SMTP).

## Déclenchement quotidien du rappel
Créer le fichier `.github/workflows/rappels.yml` dans le dépôt :

```yaml
name: Rappels clientes
on:
  schedule:
    - cron: "0 17 * * *"   # 18h Paris l'hiver, 19h l'été
  workflow_dispatch:
jobs:
  rappels:
    runs-on: ubuntu-latest
    steps:
      - name: Envoyer les rappels J-1
        run: |
          curl -fsS -X POST https://nailsbypam-w5yg.onrender.com/api/reminders/run \
            -H "X-Bot-Token: ${{ secrets.BRAINBOT_BOT_TOKEN }}"
```

Le secret `BRAINBOT_BOT_TOKEN` existe déjà dans le dépôt (même valeur que
la variable Render du même nom). L'endpoint accepte aussi le secret
orchestrateur. En secours, l'admin a un bouton « Envoyer les rappels de
demain ».
