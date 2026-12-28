"""Bot Tendance nailsbypam : un article beauté hebdomadaire (lundi).

Publie sur https://www.nailsbypam.fr un article « tendance du moment »
(ongles, épilation, cils, blanchiment ou beauté générale) avec un angle
local Toulouse / Blagnac, un encadré réservation en lien direct vers la
prestation concernée et un lien vers la page Prestations.

Déclenchement : brainbot (lundi 9 h Paris) ou cron GitHub de secours.
Idempotence : un seul article par semaine ISO (état dans
tendance/history.json, commité par le workflow).

Clés : récupérées auprès de brainbot avec le token du bot (capabilities
groq + unsplash). Identifiants WordPress : secrets GitHub WP_USER /
WP_APP_PASS (mot de passe d'application).
"""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests

PARIS = ZoneInfo("Europe/Paris")

WP_URL = os.environ.get("WP_URL", "https://www.nailsbypam.fr").strip().rstrip("/")
WP_USER = os.environ.get("WP_USER", "").strip()
WP_APP_PASS = os.environ.get("WP_APP_PASS", "").strip()

BRAINBOT_URL = os.environ.get("BRAINBOT_URL", "").strip().rstrip("/")
BRAINBOT_BOT_KEY = os.environ.get("BRAINBOT_BOT_KEY", "nailsbypam").strip()
BRAINBOT_BOT_TOKEN = os.environ.get("BRAINBOT_BOT_TOKEN", "").strip()

APP_URL = "https://nailsbypam-w5yg.onrender.com"
# L'hébergement de nailsbypam.fr renvoie 403 au User-Agent par défaut de
# requests (prouvé le 21/12/2026 : 403 en python-requests, 200 en UA
# navigateur) : toutes les requêtes WordPress portent un UA navigateur.
WP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; SM-S928B) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
    )
}
CATEGORY_NAME = "Tendance"
CATEGORY_SLUG = "tendance"
MIN_WORDS = 420
HISTORY_PATH = Path(__file__).resolve().parent / "tendance" / "history.json"

# Rotation thématique : une famille par semaine, jamais deux fois de suite.
THEMES = [
    {
        "key": "onglerie",
        "label": "ongles",
        "service_id": "ong_pose_gel",
        "service_label": "Gainage gel (pose sans extension)",
        "photo_query": "nail art manicure salon",
        "news_query": "tendance ongles manucure",
    },
    {
        "key": "epilation",
        "label": "épilation",
        "service_id": "ep_jambes_ent",
        "service_label": "Épilation jambes entières",
        "photo_query": "honey waxing spa treatment",
        "news_query": "tendance épilation beauté",
    },
    {
        "key": "cils",
        "label": "extensions de cils",
        "service_id": "cils_cil_a_cil",
        "service_label": "Extension de cils cil à cil",
        "photo_query": "eyelash extension beauty salon",
        "news_query": "tendance extensions de cils",
    },
    {
        "key": "blanchiment",
        "label": "blanchiment dentaire",
        "service_id": "blanch_am",
        "service_label": "Blanchiment dentaire américain",
        "photo_query": "bright white smile woman",
        "news_query": "tendance blanchiment dentaire sourire",
    },
    {
        "key": "beaute",
        "label": "beauté",
        "service_id": "ong_semi_perm",
        "service_label": "Vernis semi-permanent",
        "photo_query": "beauty salon woman care",
        "news_query": "tendance beauté institut",
    },
]

_META_FILLER_MARKERS = (
    "les éléments fournis ne précisent pas",
    "les informations fournies ne précisent pas",
    "il n'est pas précisé",
    "n'est pas précisé dans",
    "aucune information n'est fournie",
    "les détails ne sont pas connus",
    "on ne sait pas encore",
    "reste à confirmer",
)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def iso_week_key(today: date) -> str:
    iso = today.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def theme_for_week(today: date, history: list[dict]) -> dict:
    """Thème de la semaine : rotation par numéro de semaine, sans répéter
    le thème du dernier article publié."""
    iso = today.isocalendar()
    theme = THEMES[iso.week % len(THEMES)]
    if history and history[-1].get("theme") == theme["key"]:
        theme = THEMES[(iso.week + 1) % len(THEMES)]
    return theme


def load_history() -> list[dict]:
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_history(history: list[dict]) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_PATH.write_text(
        json.dumps(history[-52:], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def already_published_this_week(history: list[dict], today: date) -> bool:
    key = iso_week_key(today)
    return any(entry.get("week") == key for entry in history)


def _brainbot_headers() -> dict:
    headers = {}
    if BRAINBOT_BOT_TOKEN:
        headers["X-Bot-Token"] = BRAINBOT_BOT_TOKEN
    return headers


def fetch_brainbot_key(provider: str, sleep=None) -> str:
    """Clé via brainbot, avec retry long : brainbot dort sur Render
    gratuit et son cold start dépasse 15 s (timeout constaté le
    28/12/2026, run Tendance #7). 5 tentatives, timeout croissant
    20/30/45/60/60 s, backoff 5/10/20/30 s : fenêtre totale > 3 min.
    Un refus HTTP non-5xx (token/capability) n'est pas réessayé."""
    import time

    if sleep is None:
        sleep = time.sleep
    if not BRAINBOT_URL:
        return ""
    timeouts = [20, 30, 45, 60, 60]
    delays = [5, 10, 20, 30]
    for attempt, timeout in enumerate(timeouts, start=1):
        try:
            resp = requests.get(
                f"{BRAINBOT_URL}/api/bots/request-key",
                params={"provider": provider, "bot": BRAINBOT_BOT_KEY},
                headers=_brainbot_headers(),
                timeout=timeout,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok" and data.get("key"):
                    print(f"[Brainbot] Clé '{provider}' récupérée (tentative {attempt}).")
                    return str(data["key"]).strip()
                print(f"[Brainbot] Clé '{provider}' refusée (réponse sans clé).")
                return ""
            print(
                f"[Brainbot] Clé '{provider}' tentative {attempt}/{len(timeouts)} "
                f": HTTP {resp.status_code}."
            )
            if resp.status_code < 500:
                return ""
        except Exception as exc:  # noqa: BLE001
            print(
                f"[Brainbot] Clé '{provider}' tentative {attempt}/{len(timeouts)} "
                f": {exc}"
            )
        if attempt <= len(delays):
            sleep(delays[attempt - 1])
    print(f"[Brainbot] Clé '{provider}' introuvable après {len(timeouts)} tentatives.")
    return ""


def collect_news(theme: dict, limit: int = 8) -> list[dict]:
    """Titres d'actualité beauté récents pour nourrir l'article (Google News)."""
    query = theme["news_query"].replace(" ", "+")
    url = (
        f"https://news.google.com/rss/search?q={query}"
        "&hl=fr&gl=FR&ceid=FR:fr"
    )
    items: list[dict] = []
    try:
        feed = feedparser.parse(url)
        for entry in feed.entries[:limit]:
            title = (entry.get("title") or "").strip()
            summary = re.sub(r"<[^>]+>", " ", entry.get("summary") or "")
            summary = re.sub(r"\s+", " ", summary).strip()
            if title:
                items.append({"title": title, "summary": summary[:400]})
    except Exception as exc:  # noqa: BLE001
        print(f"[Flux] Lecture impossible : {exc}")
    print(f"[Flux] {len(items)} titre(s) d'actualité pour le thème {theme['key']}.")
    return items


def season_context(today: date) -> str:
    month = today.month
    if month in (12, 1, 2):
        return "l'hiver (fêtes, peau sèche, mains abîmées par le froid)"
    if month in (3, 4, 5):
        return "le printemps (renouveau, couleurs pastel, préparation des beaux jours)"
    if month in (6, 7, 8):
        return "l'été (soleil, plage, épilation et ongles colorés)"
    return "la rentrée d'automne (reprise des routines beauté après l'été)"


def build_prompt(theme: dict, news: list[dict], today: date) -> str:
    news_lines = "\n".join(
        f"- {item['title']}" + (f" — {item['summary']}" if item["summary"] else "")
        for item in news[:6]
    ) or "- (aucun titre d'actualité disponible cette semaine)"
    return f"""Tu es la rédactrice beauté du site nailsbypam.fr, institut de beauté à Blagnac, près de Toulouse.
Écris un article de blog « tendance du moment » sur le thème : {theme['label']}.
Nous sommes le {today.strftime('%d/%m/%Y')}, saison : {season_context(today)}.
Angle local obligatoire : parle aux clientes de Toulouse et Blagnac (saison locale, habitudes, occasions : soirées, mariages, vacances, rentrée...).
Titres d'actualité beauté récents (inspire-toi des sujets, ne copie aucun texte) :
{news_lines}

Contraintes :
- 600 à 750 mots, en français, ton chaleureux et expert, tutoiement léger ou vouvoiement doux.
- Structure : introduction accrocheuse, 3 à 4 sections avec des titres <h2>, conclusion.
- N'invente aucun fait précis (pas de prix d'autres instituts, pas de statistiques inventées, pas de noms de marques de produits). Reste sur des conseils et tendances générales.
- Mentionne naturellement Blagnac et Toulouse (2 à 3 fois au total).
- Réponds UNIQUEMENT avec un objet JSON valide, sans texte autour, au format :
{{"title": "titre de l'article (60 caractères max, avec le mot tendance ou le sujet)", "meta_description": "description SEO de 150 caractères max se terminant par un point", "content_html": "le corps de l'article en HTML (<p>, <h2>, <ul><li>), sans le titre", "faq": [{{"question": "...", "answer": "..."}}, {{"question": "...", "answer": "..."}}, {{"question": "...", "answer": "..."}}], "photo_query": "requête photo en anglais, 3-5 mots, concrète"}}
"""


def _extract_json(text: str) -> dict | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def count_words(html: str) -> int:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return len([w for w in re.split(r"\s+", text) if w.strip()])


def count_meta_fillers(html: str) -> int:
    norm = _norm(re.sub(r"<[^>]+>", " ", html or ""))
    return sum(norm.count(_norm(marker)) for marker in _META_FILLER_MARKERS)


def call_llm(prompt: str, api_key: str) -> dict | None:
    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": "openai/gpt-oss-120b",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 8192,
            "reasoning_effort": "low",
        },
        timeout=120,
    )
    if resp.status_code != 200:
        print(f"[LLM] Groq HTTP {resp.status_code} : {resp.text[:200]}")
        return None
    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    print(f"[LLM] Réponse Groq reçue ({len(content)} caractères).")
    return _extract_json(content)


def generate_article(theme: dict, news: list[dict], today: date) -> dict | None:
    api_key = fetch_brainbot_key("groq")
    if not api_key:
        print("[LLM] Aucune clé Groq disponible, abandon.")
        return None
    article = call_llm(build_prompt(theme, news, today), api_key)
    if not article or not article.get("content_html"):
        print("[LLM] Réponse inexploitable, abandon.")
        return None

    words = count_words(article["content_html"])
    if words < MIN_WORDS:
        print(f"[Longueur] Article trop court ({words} mots < {MIN_WORDS}) : relance d'expansion unique.")
        expand_prompt = build_prompt(theme, news, today) + (
            f"\n\nTon article précédent faisait {words} mots : réécris-le en "
            "600 à 750 mots en développant chaque section avec des conseils "
            "concrets supplémentaires, sans inventer de faits."
        )
        expanded = call_llm(expand_prompt, api_key)
        if expanded and expanded.get("content_html"):
            article = expanded
            words = count_words(article["content_html"])
    if words < MIN_WORDS:
        print(f"[Longueur] Toujours trop court ({words} mots), article rejeté.")
        return None

    fillers = count_meta_fillers(article["content_html"])
    if fillers >= 3:
        print(f"[Qualité] {fillers} phrases de remplissage détectées, article rejeté.")
        return None
    print(f"[Qualité] Article accepté : {words} mots, {fillers} phrase(s) méta.")
    return article


def build_cta_html(theme: dict) -> str:
    link = f"{APP_URL}/?service={theme['service_id']}"
    return (
        '<div style="background:#fdf2f8;border:1px solid #f9a8d4;border-radius:12px;'
        'padding:20px;margin:28px 0;text-align:center">'
        f"<p><strong>Envie d'essayer ?</strong> Réserve ta prestation "
        f"« {theme['service_label']} » en ligne, en quelques clics.</p>"
        f'<p><a href="{link}" style="display:inline-block;background:#c026d3;color:#fff;'
        'padding:12px 28px;border-radius:999px;text-decoration:none;font-weight:bold">'
        "Réserver mon rendez-vous</a></p>"
        '<p>Découvre aussi toutes nos <a href="/prestations/">prestations et tarifs</a> '
        "à Blagnac, près de Toulouse.</p></div>"
    )


def build_faq_html(faq: list[dict]) -> str:
    items = []
    for entry in faq[:3]:
        q = (entry.get("question") or "").strip()
        a = (entry.get("answer") or "").strip()
        if q and a:
            items.append(f"<h3>{q}</h3><p>{a}</p>")
    if not items:
        return ""
    return "<h2>Questions fréquentes</h2>" + "".join(items)


def build_faq_schema(faq: list[dict]) -> str:
    entities = []
    for entry in faq[:3]:
        q = (entry.get("question") or "").strip()
        a = (entry.get("answer") or "").strip()
        if q and a:
            entities.append(
                {
                    "@type": "Question",
                    "name": q,
                    "acceptedAnswer": {"@type": "Answer", "text": a},
                }
            )
    if not entities:
        return ""
    payload = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": entities}
    return (
        '<script type="application/ld+json">'
        + json.dumps(payload, ensure_ascii=False)
        + "</script>"
    )


def assemble_content(article: dict, theme: dict) -> str:
    body = (article.get("content_html") or "").strip()
    faq = article.get("faq") or []
    return body + build_faq_html(faq) + build_cta_html(theme) + build_faq_schema(faq)


# --- WordPress -------------------------------------------------------------


def wp_auth() -> tuple[str, str]:
    return (WP_USER, WP_APP_PASS)


def wp_health_ok() -> bool:
    """Santé WordPress avec fenêtre longue : les runners GitHub subissent
    des ConnectTimeout intermittents vers l'hébergement (constaté sur
    autodetails.fr et nailsbypam.fr) ; 7 tentatives sur ~6 minutes."""
    import time

    delays = [5, 10, 20, 40, 80, 120]
    for attempt in range(1, 8):
        try:
            resp = requests.get(f"{WP_URL}/wp-json/", headers=WP_HEADERS, timeout=(10, 20))
            if resp.status_code == 200:
                if attempt > 1:
                    print(f"[Santé WP] OK à la tentative {attempt}/7.")
                return True
            print(f"[Santé WP] Tentative {attempt}/7 : HTTP {resp.status_code}.")
            if resp.status_code < 500:
                return False
        except Exception as exc:  # noqa: BLE001
            print(f"[Santé WP] Tentative {attempt}/7 : {exc}")
        if attempt <= len(delays):
            time.sleep(delays[attempt - 1])
    return False


def ensure_category() -> int | None:
    resp = requests.get(
        f"{WP_URL}/wp-json/wp/v2/categories",
        params={"slug": CATEGORY_SLUG, "_fields": "id"},
        headers=WP_HEADERS,
        timeout=20,
    )
    if resp.status_code == 200 and resp.json():
        return int(resp.json()[0]["id"])
    resp = requests.post(
        f"{WP_URL}/wp-json/wp/v2/categories",
        auth=wp_auth(),
        headers=WP_HEADERS,
        json={"name": CATEGORY_NAME, "slug": CATEGORY_SLUG},
        timeout=20,
    )
    if resp.status_code in (200, 201):
        print(f"[WP] Catégorie {CATEGORY_NAME} créée (id {resp.json()['id']}).")
        return int(resp.json()["id"])
    print(f"[WP] Catégorie impossible (HTTP {resp.status_code}).")
    return None


def _upload_image_bytes(content: bytes, alt: str) -> int | None:
    up = requests.post(
        f"{WP_URL}/wp-json/wp/v2/media",
        auth=wp_auth(),
        headers={**WP_HEADERS,
            "Content-Disposition": 'attachment; filename="tendance-beaute.jpg"',
            "Content-Type": "image/jpeg",
        },
        data=content,
        timeout=60,
    )
    if up.status_code not in (200, 201):
        print(f"[Image] Upload WP HTTP {up.status_code}.")
        return None
    media_id = int(up.json()["id"])
    requests.post(
        f"{WP_URL}/wp-json/wp/v2/media/{media_id}",
        auth=wp_auth(),
        headers=WP_HEADERS,
        json={"alt_text": alt, "title": alt},
        timeout=20,
    )
    print(f"[Image] Média {media_id} téléversé ({alt}).")
    return media_id


def _photo_unsplash(query: str) -> int | None:
    key = fetch_brainbot_key("unsplash")
    if not key:
        print("[Image] Pas de clé Unsplash disponible.")
        return None
    resp = requests.get(
        "https://api.unsplash.com/search/photos",
        params={"query": query, "per_page": 5, "orientation": "landscape"},
        headers={"Authorization": f"Client-ID {key}"},
        timeout=20,
    )
    if resp.status_code != 200:
        print(f"[Image] Unsplash HTTP {resp.status_code} (quota ?).")
        return None
    results = resp.json().get("results") or []
    if not results:
        print("[Image] Aucun résultat Unsplash.")
        return None
    photo = results[0]
    img = requests.get(photo["urls"]["regular"], timeout=30)
    if img.status_code != 200:
        return None
    alt = (photo.get("alt_description") or query).strip()
    return _upload_image_bytes(img.content, alt)


def _photo_pixabay(query: str) -> int | None:
    """Deuxième source (clé brainbot, quota gratuit large).

    Pexels a mis l'émission de clés API en pause le 22/12/2026 ;
    Pixabay prend le relais avec la même place dans la chaîne.
    """
    key = fetch_brainbot_key("pixabay")
    if not key:
        print("[Image] Pas de clé Pixabay disponible.")
        return None
    resp = requests.get(
        "https://pixabay.com/api/",
        params={
            "key": key,
            "q": query,
            "image_type": "photo",
            "orientation": "horizontal",
            "per_page": 5,
            "safesearch": "true",
        },
        timeout=20,
    )
    if resp.status_code != 200:
        print(f"[Image] Pixabay HTTP {resp.status_code} (quota ?).")
        return None
    hits = resp.json().get("hits") or []
    if not hits:
        print("[Image] Aucun résultat Pixabay.")
        return None
    hit = hits[0]
    src_url = hit.get("largeImageURL") or hit.get("webformatURL")
    if not src_url:
        return None
    img = requests.get(src_url, timeout=30)
    if img.status_code != 200:
        return None
    alt = (hit.get("tags") or query).strip()
    print(f"[Image] Secours Pixabay : {alt}.")
    return _upload_image_bytes(img.content, alt)


def _photo_wikimedia(query: str) -> int | None:
    """Secours sans clé ni quota : Wikimedia Commons (images libres)."""
    resp = requests.get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}",
            "gsrnamespace": 6,
            "gsrlimit": 10,
            "prop": "imageinfo",
            "iiprop": "url|size|mime",
            "iiurlwidth": 1280,
        },
        headers=WP_HEADERS,
        timeout=20,
    )
    if resp.status_code != 200:
        print(f"[Image] Wikimedia HTTP {resp.status_code}.")
        return None
    pages = (resp.json().get("query") or {}).get("pages") or {}
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("mime") != "image/jpeg":
            continue
        if (info.get("width") or 0) < 1000 or (info.get("height") or 0) >= (info.get("width") or 0):
            continue
        thumb = info.get("thumburl") or info.get("url")
        img = requests.get(thumb, headers=WP_HEADERS, timeout=30)
        if img.status_code != 200:
            continue
        title = (page.get("title") or query).replace("File:", "").rsplit(".", 1)[0]
        print(f"[Image] Secours Wikimedia : {title}.")
        return _upload_image_bytes(img.content, title)
    print("[Image] Aucune image Wikimedia exploitable.")
    return None


def upload_photo(query: str) -> int | None:
    """Unsplash d'abord, Pixabay ensuite, Wikimedia Commons en dernier
    secours (quota Unsplash démo : 50 req/h partagées avec le bot
    autodetails)."""
    for label, fetcher in (
        ("Unsplash", _photo_unsplash),
        ("Pixabay", _photo_pixabay),
        ("Wikimedia", _photo_wikimedia),
    ):
        try:
            media_id = fetcher(query)
            if media_id:
                return media_id
        except Exception as exc:  # noqa: BLE001
            print(f"[Image] {label} en erreur : {exc}")
    return None


def write_surerank_meta(post_id: int, title: str, description: str) -> bool:
    try:
        resp = requests.post(
            f"{WP_URL}/wp-json/surerank/v1/post/seo-settings",
            auth=wp_auth(),
            headers=WP_HEADERS,
            json={
                "post_id": post_id,
                "metaData": {"title": title, "description": description},
            },
            timeout=20,
        )
        if resp.status_code != 200:
            print(f"[SureRank] HTTP {resp.status_code}.")
            return False
        check = requests.get(
            f"{WP_URL}/wp-json/surerank/v1/post/seo-settings",
            params={"post_id": post_id},
            auth=wp_auth(),
            headers=WP_HEADERS,
            timeout=20,
        )
        ok = check.status_code == 200 and description[:40] in check.text
        print(f"[SureRank] Méta {'confirmée' if ok else 'non confirmée'} pour l'article {post_id}.")
        return ok
    except Exception as exc:  # noqa: BLE001
        print(f"[SureRank] Erreur : {exc}")
        return False


def publish(article: dict, theme: dict, category_id: int, media_id: int | None) -> dict | None:
    payload = {
        "title": (article.get("title") or "Tendance beauté").strip(),
        "content": assemble_content(article, theme),
        "status": "publish",
        "categories": [category_id],
        "excerpt": (article.get("meta_description") or "").strip(),
    }
    if media_id:
        payload["featured_media"] = media_id
    resp = requests.post(
        f"{WP_URL}/wp-json/wp/v2/posts", auth=wp_auth(), headers=WP_HEADERS, json=payload, timeout=60
    )
    if resp.status_code not in (200, 201):
        print(f"[WP] Publication HTTP {resp.status_code} : {resp.text[:200]}")
        return None
    post = resp.json()
    print(f"[WP] Article {post['id']} publié : {post.get('link')}")
    write_surerank_meta(
        int(post["id"]), payload["title"], (article.get("meta_description") or "").strip()
    )
    return post


def report_to_brainbot(message: str) -> None:
    if not BRAINBOT_URL:
        return
    try:
        resp = requests.post(
            f"{BRAINBOT_URL}/api/report",
            headers=_brainbot_headers(),
            json={"bot": BRAINBOT_BOT_KEY, "message": message},
            timeout=15,
        )
        print(f"[Brainbot] Rapport HTTP {resp.status_code}.")
    except Exception as exc:  # noqa: BLE001
        print(f"[Brainbot] Rapport impossible : {exc}")


def main() -> int:
    today = datetime.now(PARIS).date()
    print(f"[Tendance] Run du {today.isoformat()} (semaine {iso_week_key(today)}).")
    if not WP_USER or not WP_APP_PASS:
        print("[Config] WP_USER / WP_APP_PASS manquants, abandon.")
        return 1
    history = load_history()
    if already_published_this_week(history, today):
        print("[Tendance] Article déjà publié cette semaine, rien à faire.")
        return 0
    if not wp_health_ok():
        print("[Santé WP] WordPress injoignable, abandon.")
        return 1

    theme = theme_for_week(today, history)
    print(f"[Tendance] Thème de la semaine : {theme['label']}.")
    news = collect_news(theme)
    article = generate_article(theme, news, today)
    if not article:
        report_to_brainbot("Tendance : génération rejetée ou impossible cette semaine.")
        return 1

    category_id = ensure_category()
    if not category_id:
        return 1
    photo_query = (article.get("photo_query") or theme["photo_query"]).strip()
    media_id = upload_photo(photo_query)
    post = publish(article, theme, category_id, media_id)
    if not post:
        return 1

    history.append(
        {
            "week": iso_week_key(today),
            "date": today.isoformat(),
            "theme": theme["key"],
            "post_id": post["id"],
            "title": post.get("title", {}).get("rendered", ""),
            "link": post.get("link", ""),
        }
    )
    save_history(history)
    report_to_brainbot(
        f"Tendance : article publié « {post.get('title', {}).get('rendered', '')} » "
        f"({post.get('link', '')})."
    )
    print("[Tendance] Terminé.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
