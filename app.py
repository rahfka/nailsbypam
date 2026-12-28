import hmac
import json
import os
import smtplib
from email.message import EmailMessage
import sqlite3
import threading
from datetime import datetime, timedelta, time, timezone
from functools import wraps
from zoneinfo import ZoneInfo

# L'activité est à Paris : toutes les dates « du jour » et les créneaux
# passés se jugent à l'heure de Paris, pas à l'heure UTC du serveur.
PARIS_TZ = ZoneInfo("Europe/Paris")


def _paris_now() -> datetime:
    return datetime.now(PARIS_TZ)
from flask import Flask, Response, render_template, request, redirect, url_for, session, jsonify
import requests

from icones_app import ICONES

app = Flask(__name__)

# Fail-closed : aucun secret de secours codé en dur. Sans SECRET_KEY, une clé
# éphémère est générée au démarrage (les sessions se réinitialisent à chaque
# redéploiement, mais aucun cookie ne peut être forgé avec une clé publique).
_secret_key = os.environ.get("SECRET_KEY", "").strip()
if not _secret_key:
    print("[Sécurité] SECRET_KEY absent : clé de session éphémère générée. Définissez SECRET_KEY sur le serveur.")
    _secret_key = os.urandom(32).hex()
app.secret_key = _secret_key
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)

# Sans ADMIN_PASSWORD, la connexion admin est désactivée (pas de mot de passe
# par défaut devinable).
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
# Envoi d'emails aux clientes (confirmation + rappel J-1). Sans configuration
# SMTP complète, aucun email n'est envoyé (l'app continue de fonctionner).
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587") or "587")
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
MAIL_FROM = os.environ.get("MAIL_FROM", "").strip() or SMTP_USER or "contact@nailsbypam.fr"
# Render gratuit bloque les ports SMTP 465/587 : l'API HTTPS Resend est
# prioritaire si RESEND_API_KEY est présent, SMTP reste en repli.
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "").strip()
# Adresse qui reçoit immédiatement chaque nouvelle réservation / annulation
# (l'esthéticienne). Sans elle, personne n'est prévenu hors pastille admin.
NOTIFY_EMAIL = os.environ.get("NOTIFY_EMAIL", "").strip() or "contact@nailsbypam.fr"
# Web Push admin (PWA) : clés VAPID en variables Render, jamais dans le code.
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "").strip() or "mailto:contact@nailsbypam.fr"

# Orchestration BrainBot
BRAINBOT_URL = os.environ.get("BRAINBOT_URL", "").strip().rstrip("/")
ORCHESTRATOR_SECRET = os.environ.get("ORCHESTRATOR_SECRET", "").strip()
BRAINBOT_BOT_KEY = os.environ.get("BRAINBOT_BOT_KEY", "nailsbypam").strip()
BRAINBOT_BOT_TOKEN = os.environ.get("BRAINBOT_BOT_TOKEN", "").strip()

BUFFER_MINUTES = 5

# 0 = Lundi ... 6 = Dimanche
OPENING_HOURS = {
    0: (time(9, 0), time(19, 0)),
    1: (time(8, 0), time(19, 0)),
    2: (time(8, 0), time(19, 0)),
    3: (time(8, 0), time(19, 0)),
    4: (time(8, 0), time(19, 0)),
}

SERVICES = [
    # Épilation
    {"id": "ep_sourcils", "category": "Épilation", "name": "Épilation sourcils", "price": 10, "duration": 15},
    {"id": "ep_levres", "category": "Épilation", "name": "Épilation lèvres", "price": 5, "duration": 10},
    {"id": "ep_aisselles", "category": "Épilation", "name": "Épilation aisselles", "price": 10, "duration": 15},
    {"id": "ep_maillot_semi", "category": "Épilation", "name": "Épilation maillot semi-intégral", "price": 15, "duration": 25},
    {"id": "ep_maillot_int", "category": "Épilation", "name": "Épilation maillot intégral", "price": 20, "duration": 35},
    {"id": "ep_jambes_ent", "category": "Épilation", "name": "Épilation jambes entières", "price": 20, "duration": 40},
    {"id": "ep_demi_jambes", "category": "Épilation", "name": "Épilation demi-jambes", "price": 15, "duration": 25},
    {"id": "ep_demi_bras", "category": "Épilation", "name": "Épilation demi-bras", "price": 10, "duration": 20},
    {"id": "ep_complet", "category": "Épilation", "name": "Complet : visage / aisselles / maillot intégral / jambes entières", "price": 50, "duration": 60},
    # Onglerie
    {"id": "ong_pose_gel_ext", "category": "Onglerie", "name": "Pose complète rallongement gel", "price": 50, "duration": 75},
    {"id": "ong_pose_gel", "category": "Onglerie", "name": "Pose gel sans extension", "price": 35, "duration": 60},
    {"id": "ong_remplissage_gel", "category": "Onglerie", "name": "Remplissage gel", "price": 40, "duration": 60},
    {"id": "ong_semi_perm", "category": "Onglerie", "name": "Pose semi-permanent", "price": 30, "duration": 45},
    {"id": "ong_depose", "category": "Onglerie", "name": "Dépose", "price": 15, "duration": 20},
    {"id": "ong_oncle_casse", "category": "Onglerie", "name": "Ongle cassé", "price": 2, "duration": 15},
    # Cils
    {"id": "cils_cil_a_cil", "category": "Cils", "name": "Cils à cils", "price": 50, "duration": 60},
    {"id": "cils_vol_mixte", "category": "Cils", "name": "Pose mixte", "price": 60, "duration": 60},
    {"id": "cils_vol_russe", "category": "Cils", "name": "Volume russe", "price": 70, "duration": 90},
    {"id": "cils_depose", "category": "Cils", "name": "Dépose extensions", "price": 20, "duration": 30},
    # Blanchiment dentaire
    {"id": "blanch_am", "category": "Blanchiment", "name": "Blanchiment dentaire américain", "price": 60, "duration": 60},
    {"id": "blanch_retouche", "category": "Blanchiment", "name": "Retouche blanchiment dentaire américain", "price": 50, "duration": 45},
]

SERVICES_BY_ID = {s["id"]: s for s in SERVICES}
_DB_INIT_LOCK = threading.Lock()
_DB_INITIALIZED = False


def use_postgres():
    return bool(DATABASE_URL)


def get_db_connection():
    if use_postgres():
        import psycopg2
        from psycopg2.extras import RealDictCursor
        conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
        return conn
    conn = sqlite3.connect("nailsbypam.db")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    global _DB_INITIALIZED
    with _DB_INIT_LOCK:
        conn = get_db_connection()
        cur = conn.cursor()
        if use_postgres():
            cur.execute("""
                CREATE TABLE IF NOT EXISTS appointments (
                    id SERIAL PRIMARY KEY,
                    client_name TEXT NOT NULL,
                    client_phone TEXT NOT NULL,
                    client_email TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    service_id TEXT NOT NULL,
                    service_name TEXT NOT NULL,
                    price INTEGER NOT NULL,
                    duration INTEGER NOT NULL,
                    appt_date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'confirmed',
                    source TEXT NOT NULL DEFAULT 'web',
                    created_at TEXT NOT NULL
                );
            """)
            cur.execute("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS notes TEXT DEFAULT '';")
            cur.execute("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS reminder_sent_at TEXT DEFAULT '';")
            cur.execute("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS admin_seen INTEGER DEFAULT 1;")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS blocked_slots (
                    id SERIAL PRIMARY KEY,
                    block_date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    reason TEXT DEFAULT 'Indisponible'
                );
            """)
        else:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS appointments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_name TEXT NOT NULL,
                    client_phone TEXT NOT NULL,
                    client_email TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    service_id TEXT NOT NULL,
                    service_name TEXT NOT NULL,
                    price INTEGER NOT NULL,
                    duration INTEGER NOT NULL,
                    appt_date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'confirmed',
                    source TEXT NOT NULL DEFAULT 'web',
                    created_at TEXT NOT NULL
                );
            """)
            cur.execute("PRAGMA table_info(appointments)")
            cols = [row["name"] for row in cur.fetchall()]
            if "notes" not in cols:
                cur.execute("ALTER TABLE appointments ADD COLUMN notes TEXT DEFAULT '';")
            if "reminder_sent_at" not in cols:
                cur.execute("ALTER TABLE appointments ADD COLUMN reminder_sent_at TEXT DEFAULT '';")
            if "admin_seen" not in cols:
                cur.execute("ALTER TABLE appointments ADD COLUMN admin_seen INTEGER DEFAULT 1;")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS blocked_slots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    block_date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    reason TEXT DEFAULT 'Indisponible'
                );
            """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                endpoint TEXT UNIQUE NOT NULL,
                p256dh TEXT NOT NULL,
                auth TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
        """ if not use_postgres() else """
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id SERIAL PRIMARY KEY,
                endpoint TEXT UNIQUE NOT NULL,
                p256dh TEXT NOT NULL,
                auth TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
        """)
        conn.commit()
        cur.close()
        conn.close()
        _DB_INITIALIZED = True


def _brainbot_headers() -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if BRAINBOT_BOT_TOKEN:
        # Token par bot : brainbot l'accepte sur les événements et
        # commandes du bot nailsbypam (moindre privilège que le secret
        # partagé, conservé pendant la transition).
        headers["X-Bot-Token"] = BRAINBOT_BOT_TOKEN
    if ORCHESTRATOR_SECRET:
        headers["Authorization"] = f"Bearer {ORCHESTRATOR_SECRET}"
        headers["X-Orchestrator-Secret"] = ORCHESTRATOR_SECRET
    return headers


def _check_orchestrator_secret() -> bool:
    # Fail-closed : sans secret configuré, l'endpoint reste fermé. L'ancien
    # comportement (ouvert si ORCHESTRATOR_SECRET absent) exposait noms de
    # clientes, notes et revenus à quiconque connaissait l'URL.
    if not ORCHESTRATOR_SECRET:
        return False
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        token = request.headers.get("X-Orchestrator-Secret", "").strip()
    return hmac.compare_digest(token, ORCHESTRATOR_SECRET)


def _today_snapshot() -> dict:
    """Instantané du jour pour l'affichage brainbot (sans données clientes)."""
    try:
        today_str = _paris_now().strftime("%Y-%m-%d")
        month_prefix = _paris_now().strftime("%Y-%m")
        conn = get_db_connection()
        cur = conn.cursor()
        ph = "%s" if use_postgres() else "?"
        cur.execute(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(price), 0) AS ca FROM appointments "
            f"WHERE status = 'confirmed' AND appt_date = {ph}",
            (today_str,),
        )
        row_today = cur.fetchone()
        cur.execute(
            f"SELECT COALESCE(SUM(price), 0) AS ca FROM appointments "
            f"WHERE status = 'confirmed' AND appt_date LIKE {ph}",
            (f"{month_prefix}%",),
        )
        row_month = cur.fetchone()
        cur.execute(
            f"SELECT appt_date, start_time, service_name FROM appointments "
            f"WHERE status = 'confirmed' AND appt_date >= {ph} "
            f"ORDER BY appt_date ASC, start_time ASC LIMIT 1",
            (today_str,),
        )
        nxt = cur.fetchone()
        cur.close()
        conn.close()
        return {
            "appointments_today": int(row_today["n"]),
            "ca_today_eur": int(row_today["ca"]),
            "ca_month_eur": int(row_month["ca"]),
            "next_appointment": (
                {
                    "date": str(nxt["appt_date"]),
                    "start": str(nxt["start_time"]),
                    "service": nxt["service_name"],
                }
                if nxt
                else None
            ),
        }
    except Exception:
        return {}


def report_to_brainbot(event_type: str, summary: str, status: str = "ok", details: dict | None = None):
    """Envoie un événement en arrière-plan vers BrainBot sans bloquer l'utilisateur."""
    if not BRAINBOT_URL:
        return

    payload = {
        "bot": BRAINBOT_BOT_KEY,
        "status": status,
        "type": event_type,
        "summary": summary,
        "message": summary,
        "details": details or {},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    def _send():
        try:
            requests.post(
                f"{BRAINBOT_URL}/api/bots/{BRAINBOT_BOT_KEY}/event",
                json=payload,
                headers=_brainbot_headers(),
                timeout=8,
            )
        except Exception:
            pass

    threading.Thread(target=_send, daemon=True).start()



_JOURS_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
            "août", "septembre", "octobre", "novembre", "décembre"]


def format_date_fr(date_str: str) -> str:
    """« 2026-12-21 » -> « lundi 21 décembre 2026 » (texte d'origine si illisible)."""
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return date_str
    return f"{_JOURS_FR[d.weekday()]} {d.day} {_MOIS_FR[d.month - 1]} {d.year}"


def smtp_configured() -> bool:
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASSWORD and MAIL_FROM)


def email_configured() -> bool:
    return bool(RESEND_API_KEY and MAIL_FROM) or smtp_configured()


def send_email(to_addr: str, subject: str, body: str, reply_to: str = "") -> bool:
    """Envoie un email (Resend HTTPS prioritaire, SMTP en repli).
    Ne lève jamais : sans configuration ou en cas d'échec, renvoie False."""
    to_addr = (to_addr or "").strip()
    if not to_addr or "@" not in to_addr or not email_configured():
        return False
    if RESEND_API_KEY:
        try:
            payload = {
                "from": f"Nailsbypam <{MAIL_FROM}>",
                "to": [to_addr],
                "subject": subject,
                "text": body,
            }
            if reply_to and "@" in reply_to:
                payload["reply_to"] = reply_to
            r = requests.post(
                "https://api.resend.com/emails",
                json=payload,
                headers={"Authorization": f"Bearer {RESEND_API_KEY}"},
                timeout=20,
            )
            if r.status_code in (200, 201):
                return True
            print(f"[Email] Resend a refusé l'envoi à {to_addr} : {r.status_code}")
            return False
        except Exception as e:
            print(f"[Email] Échec Resend à {to_addr} : {e}")
            return False
    try:
        msg = EmailMessage()
        msg["From"] = f"Nailsbypam <{MAIL_FROM}>"
        msg["To"] = to_addr
        msg["Subject"] = subject
        if reply_to and "@" in reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(body)
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20) as server:
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as server:
                server.starttls()
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.send_message(msg)
        return True
    except Exception as e:
        print(f"[Email] Échec d'envoi à {to_addr} : {e}")
        return False


def send_client_email(to_addr: str, subject: str, body: str) -> bool:
    return send_email(to_addr, subject, body, reply_to=NOTIFY_EMAIL)


def notify_esthetician(subject: str, body: str, reply_to: str = "") -> bool:
    """Prévient immédiatement l'esthéticienne (NOTIFY_EMAIL)."""
    return send_email(NOTIFY_EMAIL, subject, body, reply_to=reply_to)


def send_push_admin(title: str, body: str, url: str = "/admin") -> int:
    """Notification push à tous les appareils admin abonnés. Ne lève jamais ;
    sans clés VAPID ou sans abonnement, renvoie 0."""
    if not (VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
        return 0
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        print("[Push] pywebpush absent")
        return 0
    conn = get_db_connection(); cur = conn.cursor()
    ph = "%s" if use_postgres() else "?"
    try:
        cur.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions")
        rows = cur.fetchall()
    except Exception:
        conn.rollback(); cur.close(); conn.close(); return 0
    sent = 0
    for row in rows:
        endpoint, p256dh, auth = (row["endpoint"], row["p256dh"], row["auth"]) if use_postgres() else row
        try:
            webpush(
                subscription_info={"endpoint": endpoint,
                                   "keys": {"p256dh": p256dh, "auth": auth}},
                data=json.dumps({"title": title, "body": body, "url": url}),
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_SUBJECT},
                timeout=20,
            )
            sent += 1
        except WebPushException as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            print(f"[Push] Échec ({code}) : {e}")
            if code in (404, 410):  # abonnement expiré : on le retire
                cur.execute(f"DELETE FROM push_subscriptions WHERE endpoint = {ph}", (endpoint,))
        except Exception as e:
            print(f"[Push] Échec : {e}")
    conn.commit(); cur.close(); conn.close()
    return sent


def send_confirmation_email(service: dict, appt_date: str, start_time: str,
                            end_time: str, client_name: str, client_email: str) -> bool:
    prenom = (client_name or "").split(" ")[0] or "bonjour"
    body = (
        f"Bonjour {prenom},\n\n"
        f"Votre rendez-vous est confirmé :\n"
        f"- Prestation : {service['name']} ({service['price']} €)\n"
        f"- Date : {format_date_fr(appt_date)}\n"
        f"- Horaire : de {start_time} à {end_time}\n\n"
        f"Un rappel vous sera envoyé la veille. En cas d'empêchement, "
        f"merci de prévenir au plus tôt en répondant à cet email.\n\n"
        f"À très vite,\nNailsbypam"
    )
    return send_client_email(
        client_email,
        f"Confirmation de votre rendez-vous du {format_date_fr(appt_date)}",
        body,
    )


def send_due_reminders() -> dict:
    """Envoie le rappel J-1 aux clientes dont le RDV est demain (heure de
    Paris), une seule fois par rendez-vous (reminder_sent_at)."""
    if not email_configured():
        return {"sent": 0, "skipped": 0, "reason": "email_non_configure"}
    demain = (_paris_now().date() + timedelta(days=1)).isoformat()
    conn = get_db_connection()
    cur = conn.cursor()
    ph = "%s" if use_postgres() else "?"
    cur.execute(
        f"SELECT id, client_name, client_email, service_name, price, start_time, end_time "
        f"FROM appointments WHERE appt_date = {ph} AND status = 'confirmed' "
        f"AND client_email <> '' AND COALESCE(reminder_sent_at, '') = ''",
        (demain,),
    )
    rows = cur.fetchall()
    sent = 0
    for row in rows:
        if use_postgres():
            appt_id, name, email, svc, price, start, end = (
                row["id"], row["client_name"], row["client_email"], row["service_name"],
                row["price"], row["start_time"], row["end_time"])
        else:
            appt_id, name, email, svc, price, start, end = (
                row["id"], row["client_name"], row["client_email"], row["service_name"],
                row["price"], row["start_time"], row["end_time"])
        prenom = (name or "").split(" ")[0] or "bonjour"
        body = (
            f"Bonjour {prenom},\n\n"
            f"Petit rappel : votre rendez-vous est demain, {format_date_fr(demain)}, "
            f"de {start} à {end} ({svc}, {price} €).\n\n"
            f"En cas d'empêchement, merci de prévenir au plus tôt en répondant "
            f"à cet email.\n\nÀ demain,\nNailsbypam"
        )
        if send_client_email(email, f"Rappel : votre rendez-vous de demain {format_date_fr(demain)}", body):
            cur.execute(
                f"UPDATE appointments SET reminder_sent_at = {ph} WHERE id = {ph}",
                (_paris_now().isoformat(), appt_id),
            )
            sent += 1
    conn.commit()
    cur.close()
    conn.close()
    return {"sent": sent, "skipped": len(rows) - sent, "date": demain}


def parse_hm(hm_str: str) -> time:
    parts = str(hm_str).strip().split(":")
    return time(int(parts[0]), int(parts[1]))


def overlaps(start_a: time, end_a: time, start_b: time, end_b: time) -> bool:
    return start_a < end_b and end_a > start_b


def fetch_busy_intervals(cur, date_str: str, target_date) -> list:
    """Intervalles occupés d'une journée (RDV confirmés + blocages), via un curseur ouvert."""
    ph = "%s" if use_postgres() else "?"

    cur.execute(
        f"SELECT start_time, end_time FROM appointments WHERE appt_date = {ph} AND status = 'confirmed'",
        (date_str,),
    )
    booked_rows = cur.fetchall()

    cur.execute(
        f"SELECT start_time, end_time FROM blocked_slots WHERE block_date = {ph}",
        (date_str,),
    )
    blocked_rows = cur.fetchall()

    busy_intervals = []
    for r in booked_rows:
        b_start = parse_hm(r["start_time"])
        b_end_dt = datetime.combine(target_date, parse_hm(r["end_time"])) + timedelta(minutes=BUFFER_MINUTES)
        busy_intervals.append((b_start, b_end_dt.time()))

    for r in blocked_rows:
        busy_intervals.append((parse_hm(r["start_time"]), parse_hm(r["end_time"])))

    return busy_intervals


def compute_slots(target_date, duration_min: int, busy_intervals: list) -> list:
    """Créneaux libres d'une journée à partir des intervalles occupés (fonction pure)."""
    weekday = target_date.weekday()
    if weekday not in OPENING_HOURS:
        return []

    open_t, close_t = OPENING_HOURS[weekday]
    open_dt = datetime.combine(target_date, open_t)
    close_dt = datetime.combine(target_date, close_t)

    slots = []
    candidate_dt = open_dt
    step = timedelta(minutes=15)

    # Pour aujourd'hui, les créneaux déjà passés (heure de Paris) ne sont
    # plus proposés ni réservables.
    paris_now = _paris_now()
    earliest_start = None
    if target_date == paris_now.date():
        earliest_start = paris_now.replace(tzinfo=None)

    while True:
        finish_with_buffer_dt = candidate_dt + timedelta(minutes=duration_min + BUFFER_MINUTES)
        service_end_dt = candidate_dt + timedelta(minutes=duration_min)

        if finish_with_buffer_dt > close_dt:
            break

        cand_start = candidate_dt.time()
        cand_end = finish_with_buffer_dt.time()

        is_free = True
        if earliest_start is not None and candidate_dt <= earliest_start:
            is_free = False
        else:
            for b_start, b_end in busy_intervals:
                if overlaps(cand_start, cand_end, b_start, b_end):
                    is_free = False
                    break

        if is_free:
            slots.append({
                "start": candidate_dt.strftime("%H:%M"),
                "end": service_end_dt.strftime("%H:%M"),
            })

        candidate_dt += step

    return slots


def get_available_slots(date_str: str, duration_min: int):
    try:
        target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return []

    conn = get_db_connection()
    cur = conn.cursor()
    busy_intervals = fetch_busy_intervals(cur, date_str, target_date)
    cur.close()
    conn.close()

    return compute_slots(target_date, duration_min, busy_intervals)


def create_appointment(
    service: dict,
    appt_date: str,
    start_time_str: str,
    client_name: str,
    client_phone: str,
    client_email: str,
    notes: str,
    source: str,
) -> tuple[bool, str | None]:
    """Crée un rendez-vous sans risque de double réservation.

    La vérification du créneau et l'insertion se font dans la même
    transaction, verrouillée par journée : deux demandes simultanées pour le
    même créneau ne peuvent pas réussir toutes les deux (l'ancien code
    vérifiait puis insérait en deux temps, avec une fenêtre de course).

    Renvoie (True, heure_de_fin) si le RDV est créé, (False, None) si le
    créneau est indisponible ou en conflit.
    """
    try:
        target_date = datetime.strptime(appt_date, "%Y-%m-%d").date()
    except ValueError:
        return False, None

    conn = get_db_connection()
    cur = conn.cursor()
    ph = "%s" if use_postgres() else "?"
    try:
        if use_postgres():
            # Verrou consultatif par journée, libéré en fin de transaction.
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"nailsbypam-{appt_date}",))
        else:
            # SQLite : BEGIN IMMEDIATE sérialise les écrivains.
            conn.isolation_level = None
            cur.execute("BEGIN IMMEDIATE")

        busy_intervals = fetch_busy_intervals(cur, appt_date, target_date)
        valid_starts = {s["start"]: s["end"] for s in compute_slots(target_date, service["duration"], busy_intervals)}
        if start_time_str not in valid_starts:
            conn.rollback()
            return False, None

        end_time_str = valid_starts[start_time_str]
        now_str = _paris_now().isoformat(timespec="seconds")
        cur.execute(
            f"""
            INSERT INTO appointments
            (client_name, client_phone, client_email, notes, service_id, service_name, price, duration, appt_date, start_time, end_time, status, source, created_at, admin_seen)
            VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, 'confirmed', {ph}, {ph}, {ph})
            """,
            (
                client_name,
                client_phone,
                client_email,
                notes,
                service["id"],
                service["name"],
                service["price"],
                service["duration"],
                appt_date,
                start_time_str,
                end_time_str,
                source,
                now_str,
                1 if source == "admin" else 0,
            ),
        )
        conn.commit()
        return True, end_time_str
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return decorated


@app.route("/icones/<nom_icone>")
def icone_app(nom_icone):
    """Icônes PWA locales (voir icones_app.py) ; les autres fichiers
    statiques restent servis par Flask, cette route ne répond qu'aux
    quatre noms d'icônes connus."""
    import base64

    contenu = ICONES.get(nom_icone)
    if contenu is None:
        return Response(status=404)
    return Response(
        base64.b64decode(contenu),
        content_type="image/png",
        headers={"Cache-Control": "public, max-age=604800"},
    )


def _nouvelles_reservations_count() -> int:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) AS n FROM appointments WHERE admin_seen = 0 AND status = 'confirmed'"
    )
    n = cur.fetchone()["n"]
    cur.close()
    conn.close()
    return int(n)


@app.route("/")
def index():
    categories = ["Épilation", "Onglerie", "Cils", "Blanchiment"]
    nouvelles = _nouvelles_reservations_count() if session.get("is_admin") else 0
    return render_template("index.html", services=SERVICES, categories=categories, nouvelles_reservations=nouvelles, is_admin=bool(session.get("is_admin")))


@app.route("/api/brainbot/status")
def brainbot_status():
    """Endpoint interrogé en direct par le Cerveau de BrainBot ([FETCH_BOT: nailsbypam])."""
    if not _check_orchestrator_secret():
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    try:
        today_str = _paris_now().strftime("%Y-%m-%d")
        month_prefix = _paris_now().strftime("%Y-%m")

        # Requêtes ciblées : l'endpoint ne charge plus toute la table et ne
        # renvoie que les 10 prochains RDV, sans notes ni coordonnées.
        conn = get_db_connection()
        cur = conn.cursor()
        ph = "%s" if use_postgres() else "?"

        cur.execute(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(price), 0) AS ca FROM appointments "
            f"WHERE status = 'confirmed' AND appt_date = {ph}",
            (today_str,),
        )
        row_today = cur.fetchone()
        cur.execute(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(price), 0) AS ca FROM appointments "
            f"WHERE status = 'confirmed' AND appt_date LIKE {ph}",
            (f"{month_prefix}%",),
        )
        row_month = cur.fetchone()
        cur.execute("SELECT COUNT(*) AS n FROM appointments WHERE status = 'confirmed'")
        confirmed_total = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM blocked_slots")
        blocked_count = cur.fetchone()["n"]
        cur.execute(
            f"SELECT appt_date, start_time, end_time, service_name, price, client_name, source "
            f"FROM appointments WHERE status = 'confirmed' AND appt_date >= {ph} "
            f"ORDER BY appt_date ASC, start_time ASC LIMIT 10",
            (today_str,),
        )
        upcoming_appts = [dict(r) for r in cur.fetchall()]
        cur.close()
        conn.close()

        appointments_today = int(row_today["n"])
        ca_today = int(row_today["ca"])
        ca_month = int(row_month["ca"])

        executed_commands = []
        if BRAINBOT_URL:
            try:
                r = requests.get(
                    f"{BRAINBOT_URL}/api/bots/{BRAINBOT_BOT_KEY}/commands",
                    headers=_brainbot_headers(),
                    timeout=5,
                )
                if r.status_code == 200:
                    executed_commands = r.json().get("commands") or []
            except Exception:
                pass

        return jsonify({
            "ok": True,
            "status": "ok",
            "db_backend": "postgres" if use_postgres() else "sqlite",
            "today": today_str,
            "stats": {
                "confirmed_total": confirmed_total,
                "appointments_today": appointments_today,
                "blocked_slots_count": blocked_count,
                "ca_today_eur": ca_today,
                "ca_month_eur": ca_month,
            },
            "upcoming_appointments": [
                {
                    "date": str(a.get("appt_date", "")),
                    "start": str(a.get("start_time", "")),
                    "end": str(a.get("end_time", "")),
                    "service": a.get("service_name"),
                    "price": a.get("price"),
                    "client": a.get("client_name"),
                    "source": a.get("source"),
                }
                for a in upcoming_appts
            ],
            "executed_commands": executed_commands,
        })
    except Exception as exc:
        # Le détail reste dans les logs serveur, pas dans la réponse.
        print(f"[status] erreur interne : {exc!r}")
        return jsonify({"ok": False, "status": "error", "error": "Erreur interne"}), 500


@app.route("/api/slots")
def api_slots():
    date_str = request.args.get("date", "")
    service_id = request.args.get("service_id", "")
    service = SERVICES_BY_ID.get(service_id)
    if not service or not date_str:
        return jsonify({"slots": []})
    slots = get_available_slots(date_str, service["duration"])
    return jsonify({"slots": slots, "duration": service["duration"], "price": service["price"]})


@app.route("/book", methods=["POST"])
def book():
    data = request.get_json(silent=True) or request.form
    service_id = (data.get("service_id") or "").strip()
    appt_date = (data.get("appt_date") or "").strip()
    start_time_str = (data.get("start_time") or "").strip()
    client_name = (data.get("client_name") or "").strip()
    client_phone = (data.get("client_phone") or "").strip()
    client_email = (data.get("client_email") or "").strip()
    notes = (data.get("notes") or data.get("client_notes") or "").strip()[:500]

    service = SERVICES_BY_ID.get(service_id)
    if not service or not appt_date or not start_time_str or not client_name or not client_phone:
        return jsonify({"ok": False, "error": "Merci de remplir tous les champs obligatoires."}), 400

    created, end_time_str = create_appointment(
        service, appt_date, start_time_str, client_name, client_phone, client_email, notes, "web"
    )
    if not created:
        return jsonify({"ok": False, "error": "Ce créneau n'est plus disponible, choisissez-en un autre."}), 409

    send_confirmation_email(service, appt_date, start_time_str, end_time_str,
                            client_name, client_email)
    notify_esthetician(
        f"Nouveau rendez-vous : {service['name']} le {format_date_fr(appt_date)} à {start_time_str}",
        f"Nouvelle réservation en ligne :\n"
        f"- Cliente : {client_name}\n"
        f"- Téléphone : {client_phone}\n"
        f"- Email : {client_email or 'non renseigné'}\n"
        f"- Prestation : {service['name']} ({service['price']} €)\n"
        f"- Date : {format_date_fr(appt_date)} de {start_time_str} à {end_time_str}\n"
        f"- Note : {notes or 'aucune'}\n",
        reply_to=client_email,
    )
    send_push_admin(
        f"Nouveau rendez-vous : {service['name']}",
        f"{client_name} le {format_date_fr(appt_date)} à {start_time_str} ({client_phone})",
    )

    report_to_brainbot(
        "appointment_created",
        f"Nouveau RDV web : {service['name']} ({service['price']}€) le {appt_date} à {start_time_str} pour {client_name}.",
        details={
            "source": "web",
            "service_name": service["name"],
            "price": service["price"],
            "duration": service["duration"],
            "appt_date": appt_date,
            "start_time": start_time_str,
            "end_time": end_time_str,
            "client_name": client_name,
            "notes": notes,
            "snapshot": _today_snapshot(),
        },
    )

    return jsonify({
        "ok": True,
        "notes": notes,
        "message": f"Rendez-vous confirmé pour {service['name']} le {appt_date} à {start_time_str}."
    })


# Anti-force-brute sur la connexion admin : 5 échecs par adresse IP et par
# fenêtre de 5 minutes, puis blocage temporaire. En mémoire (un seul worker
# gunicorn) : suffisant pour une app mono-instance.
_LOGIN_FAILURES: dict[str, list[datetime]] = {}
_LOGIN_MAX_FAILURES = 5
_LOGIN_WINDOW = timedelta(minutes=5)


def _login_blocked(ip: str) -> bool:
    now = datetime.now(timezone.utc)
    recent = [t for t in _LOGIN_FAILURES.get(ip, []) if now - t < _LOGIN_WINDOW]
    _LOGIN_FAILURES[ip] = recent
    return len(recent) >= _LOGIN_MAX_FAILURES


def _record_login_failure(ip: str) -> None:
    _LOGIN_FAILURES.setdefault(ip, []).append(datetime.now(timezone.utc))


@app.route("/api/reminders/run", methods=["POST"])
def api_reminders_run():
    """Déclenche l'envoi des rappels J-1 (appelé chaque jour par le
    workflow GitHub « rappels »). Protégé comme /api/brainbot/status."""
    token_ok = BRAINBOT_BOT_TOKEN and hmac.compare_digest(
        request.headers.get("X-Bot-Token", ""), BRAINBOT_BOT_TOKEN)
    if not (_check_orchestrator_secret() or token_ok):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    return jsonify({"ok": True, **send_due_reminders()})


@app.route("/admin/send-reminders", methods=["POST"])
@admin_required
def admin_send_reminders():
    result = send_due_reminders()
    return jsonify({"ok": True, **result})


@app.route("/healthz")
def healthz():
    """Sonde légère pour le maintien en éveil (cron-job) : aucun accès base."""
    return jsonify({"ok": True})


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    error = None
    if request.method == "POST":
        if not ADMIN_PASSWORD:
            error = "Connexion admin non configurée sur le serveur (ADMIN_PASSWORD manquant)."
            return render_template("admin_login.html", error=error), 503
        ip = request.remote_addr or "inconnue"
        if _login_blocked(ip):
            error = "Trop de tentatives. Réessayez dans quelques minutes."
            return render_template("admin_login.html", error=error), 429
        pwd = request.form.get("password", "")
        if hmac.compare_digest(pwd, ADMIN_PASSWORD):
            _LOGIN_FAILURES.pop(ip, None)
            session.clear()
            session.permanent = True
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        _record_login_failure(ip)
        error = "Mot de passe incorrect."
    return render_template("admin_login.html", error=error)


@app.route("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("SELECT * FROM appointments ORDER BY appt_date ASC, start_time ASC")
    appointments = cur.fetchall()

    cur.execute("SELECT * FROM blocked_slots ORDER BY block_date ASC, start_time ASC")
    blocked = cur.fetchall()

    nouvelles = sum(
        1 for a in appointments
        if a["status"] == "confirmed" and not a["admin_seen"]
    )
    # Marquage vu à l'ouverture : la bannière ci-dessus montre le compte
    # de cette visite, la prochaine ouverture repart à zéro.
    cur.execute("UPDATE appointments SET admin_seen = 1 WHERE admin_seen = 0")
    conn.commit()

    cur.close()
    conn.close()

    today_str = _paris_now().strftime("%Y-%m-%d")
    month_prefix = _paris_now().strftime("%Y-%m")

    ca_today = sum(
        a["price"] for a in appointments
        if a["status"] == "confirmed" and a["appt_date"] == today_str
    )
    ca_month = sum(
        a["price"] for a in appointments
        if a["status"] == "confirmed" and str(a["appt_date"]).startswith(month_prefix)
    )

    return render_template(
        "admin.html",
        services=SERVICES,
        appointments=appointments,
        blocked=blocked,
        ca_today=ca_today,
        ca_month=ca_month,
        today_str=today_str,
        nouvelles_reservations=nouvelles,
        erreur=request.args.get("erreur", ""),
    )


@app.route("/admin/nouvelles-reservations.json")
@admin_required
def admin_nouvelles_reservations():
    # Lecture seule : ne marque rien comme vu (pastille en direct).
    return jsonify({"nouvelles_reservations": _nouvelles_reservations_count()})


@app.route("/admin/add-appointment", methods=["POST"])
@admin_required
def admin_add_appointment():
    service_id = request.form.get("service_id", "")
    service = SERVICES_BY_ID.get(service_id)
    appt_date = request.form.get("appt_date", "").strip()
    start_time_str = request.form.get("start_time", "").strip()
    client_name = request.form.get("client_name", "").strip()
    client_phone = request.form.get("client_phone", "").strip()
    notes = (request.form.get("notes") or request.form.get("client_notes") or "").strip()[:500]

    if service and appt_date and start_time_str and client_name:
        created, end_time_str = create_appointment(
            service, appt_date, start_time_str, client_name, client_phone or "N/A", "", notes, "admin"
        )
        if not created:
            # Conflit avec un RDV ou un blocage existant : rien n'est ajouté,
            # l'admin est prévenue par la bannière du tableau de bord.
            report_to_brainbot(
                "appointment_conflict_admin",
                f"Ajout admin refusé (conflit de créneau) : {service['name']} le {appt_date} à {start_time_str} pour {client_name}.",
                status="warning",
                details={"source": "admin", "appt_date": appt_date, "start_time": start_time_str},
            )
            return redirect(url_for("admin_dashboard", erreur="conflit"))

        report_to_brainbot(
            "appointment_created_admin",
            f"RDV ajouté via admin : {service['name']} ({service['price']}€) le {appt_date} à {start_time_str} pour {client_name}.",
            details={
                "source": "admin",
                "service_name": service["name"],
                "price": service["price"],
                "appt_date": appt_date,
                "start_time": start_time_str,
                "client_name": client_name,
                "notes": notes,
                "snapshot": _today_snapshot(),
            },
        )

    return redirect(url_for("admin_dashboard"))



@app.route("/sw.js")
def service_worker():
    resp = app.send_static_file("sw.js")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/admin/push/public-key")
@admin_required
def admin_push_public_key():
    return jsonify({"public_key": VAPID_PUBLIC_KEY})


@app.route("/admin/push/subscribe", methods=["POST"])
@admin_required
def admin_push_subscribe():
    data = request.get_json(silent=True) or {}
    endpoint = (data.get("endpoint") or "").strip()
    keys = data.get("keys") or {}
    p256dh, auth = (keys.get("p256dh") or "").strip(), (keys.get("auth") or "").strip()
    if not endpoint.startswith("https://") or not p256dh or not auth:
        return jsonify({"ok": False}), 400
    init_db()
    conn = get_db_connection(); cur = conn.cursor()
    ph = "%s" if use_postgres() else "?"
    cur.execute(f"DELETE FROM push_subscriptions WHERE endpoint = {ph}", (endpoint,))
    cur.execute(
        f"INSERT INTO push_subscriptions (endpoint, p256dh, auth, created_at) VALUES ({ph},{ph},{ph},{ph})",
        (endpoint, p256dh, auth, _paris_now().isoformat(timespec="seconds")))
    conn.commit(); cur.close(); conn.close()
    return jsonify({"ok": True})


@app.route("/admin/push/test", methods=["POST"])
@admin_required
def admin_push_test():
    return jsonify({"sent": send_push_admin("Test Nailsbypam",
                                            "Les notifications fonctionnent sur cet appareil.")})

@app.route("/admin/cancel/<int:appt_id>", methods=["POST"])
@admin_required
def admin_cancel_appointment(appt_id):
    conn = get_db_connection()
    cur = conn.cursor()
    ph = "%s" if use_postgres() else "?"
    cur.execute(
        f"SELECT client_name, client_phone, client_email, service_name, price, appt_date, start_time, end_time "
        f"FROM appointments WHERE id = {ph}", (appt_id,))
    row = cur.fetchone()
    cur.execute(f"UPDATE appointments SET status = 'cancelled' WHERE id = {ph}", (appt_id,))
    conn.commit()
    cur.close()
    conn.close()
    if row:
        vals = list(row.values()) if use_postgres() else list(row)
        c_name, c_phone, c_email, svc_name, price, a_date, a_start, a_end = vals
        detail = (f"{svc_name} ({price} €) le {format_date_fr(a_date)} "
                  f"de {a_start} à {a_end}")
        if c_email:
            send_client_email(
                c_email, f"Annulation de votre rendez-vous du {format_date_fr(a_date)}",
                f"Bonjour {(c_name or '').split(' ')[0]},\n\n"
                f"Votre rendez-vous ({detail}) a été annulé. "
                f"Pour reprendre rendez-vous, répondez à cet email.\n\nNailsbypam")
        notify_esthetician(
            f"Rendez-vous annulé : {svc_name} le {format_date_fr(a_date)} à {a_start}",
            f"Annulation depuis l'espace admin :\n- Cliente : {c_name} ({c_phone})\n"
            f"- {detail}\n", reply_to=c_email or "")
        send_push_admin(f"Rendez-vous annulé : {svc_name}",
                        f"{c_name} le {format_date_fr(a_date)} à {a_start}")

    report_to_brainbot(
        "appointment_cancelled",
        f"Rendez-vous #{appt_id} annulé depuis l'espace admin.",
        status="warning",
        details={"appointment_id": appt_id},
    )
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/block-slot", methods=["POST"])
@admin_required
def admin_block_slot():
    block_date = request.form.get("block_date", "").strip()
    start_time_str = request.form.get("start_time", "").strip()
    end_time_str = request.form.get("end_time", "").strip()
    reason = request.form.get("reason", "Indisponible").strip() or "Indisponible"

    if block_date and start_time_str and end_time_str:
        conn = get_db_connection()
        cur = conn.cursor()
        ph = "%s" if use_postgres() else "?"
        cur.execute(
            f"INSERT INTO blocked_slots (block_date, start_time, end_time, reason) VALUES ({ph}, {ph}, {ph}, {ph})",
            (block_date, start_time_str, end_time_str, reason),
        )
        conn.commit()
        cur.close()
        conn.close()

        report_to_brainbot(
            "slot_blocked",
            f"Créneau bloqué le {block_date} ({start_time_str}-{end_time_str}) : {reason}.",
            details={
                "block_date": block_date,
                "start_time": start_time_str,
                "end_time": end_time_str,
                "reason": reason,
            },
        )

    return redirect(url_for("admin_dashboard"))


@app.route("/admin/unblock/<int:block_id>", methods=["POST"])
@admin_required
def admin_unblock_slot(block_id):
    conn = get_db_connection()
    cur = conn.cursor()
    ph = "%s" if use_postgres() else "?"
    cur.execute(f"DELETE FROM blocked_slots WHERE id = {ph}", (block_id,))
    conn.commit()
    cur.close()
    conn.close()

    report_to_brainbot(
        "slot_unblocked",
        f"Créneau #{block_id} débloqué.",
        details={"block_id": block_id},
    )
    return redirect(url_for("admin_dashboard"))


try:
    init_db()
    if not os.environ.get("GUNICORN_WORKER_SKIP_STARTUP_REPORT"):
        report_to_brainbot("app_started", "Application web Nailsbypam démarrée et base initialisée.")
except Exception as exc:
    report_to_brainbot("app_init_error", f"Erreur initialisation DB Nailsbypam : {exc}", status="error")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
