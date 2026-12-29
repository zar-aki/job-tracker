"""Envoi des messages Telegram et mise en forme du récapitulatif quotidien."""
import os
import re
import time
from datetime import datetime

import requests
from dotenv import load_dotenv

from core import ROOT

load_dotenv(os.path.join(ROOT, ".env"))

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

MAX_MESSAGE_LENGTH = 4000    # limite de Telegram : 4096, où un emoji compte double
SEND_ATTEMPTS = 5
BUDGETS = {"collect": "offres et accès gratuits", "discovery": "nouvelles entreprises", "review": "tri des offres"}
MAX_NAMES = 15           # noms d'entreprises cités au plus dans une ligne du récapitulatif


DAYS = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()
MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()

_MD_SPECIAL = re.compile(r"([_*`\[])")
_MD_LINK_SPECIAL = re.compile(r"([_*`\[\]])")


def escape_md(text: str, link: bool = False) -> str:
    """Échappe le Markdown (legacy) de Telegram ; `link=True` pour un texte de lien."""
    return (_MD_LINK_SPECIAL if link else _MD_SPECIAL).sub(r"\\\1", text or "")


def md_link(label: str, url: str) -> str:
    """Lien Markdown. Une parenthèse ou une espace dans l'adresse couperait le lien."""
    for char, code in ((" ", "%20"), ("(", "%28"), (")", "%29")):
        url = url.replace(char, code)
    return f"[{escape_md(label, link=True)}]({url})"


def setup_problem() -> str | None:
    """Pourquoi aucun message ne pourra partir (None : tout est prêt, ou Telegram ne répond
    pas pour l'instant). Vérifié avant de commencer : sinon, la nuit entière serait faite et
    payée pour rien, et recommencée le lendemain."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return "TELEGRAM_TOKEN ou TELEGRAM_CHAT_ID manquant dans le fichier .env"
    try:
        status = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getChat",
                               json={"chat_id": TELEGRAM_CHAT_ID}, timeout=10).status_code
    except requests.RequestException:
        return None
    if status in (401, 404):
        return "Telegram refuse TELEGRAM_TOKEN : vérifie-le dans le fichier .env"
    if status in (400, 403):
        return "Telegram ne connaît pas TELEGRAM_CHAT_ID : vérifie-le dans le fichier .env, et écris d'abord un message à ton bot"
    return None


def mask(text: str) -> str:
    """Retire le jeton Telegram d'un message d'erreur : l'URL de l'API le contient,
    et requests le recopie dans ses exceptions (donc dans les logs)."""
    return text.replace(TELEGRAM_TOKEN, "***") if TELEGRAM_TOKEN else text


def _send(message: str):
    """Envoie un message. Toutes les offres d'une nuit doivent partir, même en plusieurs
    dizaines de messages : attend quand Telegram le demande (429), réessaie après une
    panne passagère, et renvoie en texte brut un message dont la mise en forme est refusée."""
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }
    for attempt in range(1, SEND_ATTEMPTS + 1):
        try:
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code == 400 and "parse_mode" in payload:
                del payload["parse_mode"]
                resp = requests.post(url, json=payload, timeout=10)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            status = e.response.status_code if e.response is not None else None
            if attempt == SEND_ATTEMPTS or (status and status != 429 and status < 500):
                raise requests.RequestException(mask(str(e))) from None
            time.sleep(_retry_after(e.response) if status == 429 else 3 * attempt)


def _retry_after(resp) -> float:
    try:
        return min(60, float(resp.json()["parameters"]["retry_after"]) + 1)
    except (ValueError, KeyError, TypeError):
        return 10


def _chunks(message: str) -> list[str]:
    """Découpe un message trop long entre deux lignes ; une ligne à elle seule trop longue
    (des dizaines d'entreprises en panne), entre deux mots."""
    lines = []
    for line in message.split("\n"):
        while len(line) > MAX_MESSAGE_LENGTH:
            cut = line.rfind(" ", 1, MAX_MESSAGE_LENGTH)
            cut = cut if cut > 0 else MAX_MESSAGE_LENGTH
            lines.append(line[:cut])
            line = line[cut:].lstrip()
        lines.append(line)
    chunks, current = [], ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > MAX_MESSAGE_LENGTH:
            chunks.append(current)
            candidate = line
        current = candidate
    return [c for c in chunks + [current] if c.strip()]      # Telegram refuse un message vide


def send_telegram(message: str):
    """Envoie un message, en plusieurs fois s'il dépasse la limite de Telegram."""
    sent = []
    for i, chunk in enumerate(_chunks(message)):
        if i:
            time.sleep(1)          # Telegram : environ un message par seconde et par conversation
        sent.append(_send(chunk))
    return sent


def _names(names: list[str]) -> str:
    """Les MAX_NAMES premiers noms : au-delà, une liste n'est plus lue."""
    return ", ".join(names[:MAX_NAMES]) + (f" et {len(names) - MAX_NAMES} autre(s)" if len(names) > MAX_NAMES else "")


def format_usage(usage: dict | None) -> list[str]:
    """Modèle réellement utilisé (les alias de config.yaml changent de version tout
    seuls) et coût IA du run : rend visible tout changement de modèle ou de dépense."""
    if not usage or not (usage.get("models") or usage.get("spent") or usage.get("skipped")):
        return []
    lines = [f"🤖 {escape_md(', '.join(usage.get('models') or []) or 'aucun modèle')} · ${usage.get('spent', 0):.2f}"]
    parts = [f"{BUDGETS[name]} ${spent:.2f}" + ("" if cap is None else f" sur ${cap:.2f}")
             for name, (spent, cap) in (usage.get("budgets") or {}).items()
             if name != "review" or spent]
    if parts:
        lines.append("💰 " + " · ".join(parts))
    if usage.get("skipped"):
        lines.append("💸 Budget IA atteint, reporté à la prochaine nuit : " + escape_md(_names(usage["skipped"])))
    return lines


def format_digest(jobs: list, n_companies: int, problems: list[str], usage: dict | None = None,
                  sites: list = (), added: list[tuple[str, int, bool]] = (), expired: list[str] = (),
                  unreadable: int = 0, waiting: int = 0, restored: list[str] = ()) -> str:
    """Message du run quotidien : nouvelles offres, entreprises et sites d'emploi vérifiés,
    entreprises ajoutées par le bot (nom, offres, lue par l'IA ?) ou retirées, problèmes.
    `unreadable` : entreprises ajoutées par le bot et illisibles cette nuit (comptées,
    pas détaillées) ; `waiting` : entreprises payantes que l'IA relira un autre soir ;
    `restored` : fichiers perdus, remis en place depuis la sauvegarde."""
    site_labels = {s.label for s in sites}
    now = datetime.now()                     # sans strftime : en anglais sur un serveur sans langue installée
    date_str = f"{DAYS[now.weekday()].capitalize()} {now.day} {MONTHS[now.month - 1]} {now.year}"
    lines = [f"🧭 *Job Alert — {len(jobs)} nouvelle(s) offre(s)*", f"📅 {date_str}", ""]
    if jobs:
        for i, j in enumerate(jobs, start=1):
            title = j.title if len(j.title) <= 60 else j.title[:57] + "..."
            label = f"{title} — {j.company or j.source} — {j.location or '?'}"
            pct = f" · {round(j.score * 100)}%" if j.score < 1 else ""
            via = f" · via {j.source}" if j.source in site_labels else ""
            lines.append(f"{i}. {md_link(label, j.url)}{pct}{via}")
            if j.extra.get("review"):
                lines.append(f"   ↳ {escape_md(j.extra['review'])}")
    else:
        lines.append("Aucune nouvelle offre aujourd'hui.")
    lines += ["", f"🔎 {n_companies} entreprise(s) vérifiée(s)" + (f", dont {unreadable} illisible(s) cette nuit" if unreadable else "")]
    if waiting:
        lines.append(f"💤 {waiting} payante(s) pas relue(s) cette nuit (peu de nouvelles offres)")
    for s in sites:
        if not s.errors or s.total:
            detail = s.note if s.note and not s.total else f"{s.total} offre(s), {len(s.relevant)} pertinente(s)"
            lines.append(f"📬 {s.label} : {escape_md(detail)}")
    for by_ai, what in ((False, "gratuite(s)"), (True, "sans accès gratuit, lue(s) par l'IA")):
        group = sorted((a for a in added if a[2] == by_ai), key=lambda a: -a[1])
        hits = [f"{escape_md(name)} ({n})" for name, n, _ in group if n]
        if group:
            lines.append(f"🌱 {len(group)} entreprise(s) ajoutée(s), {what}" + (
                f", dont {len(hits)} avec une offre pour toi : {_names(hits)}" if hits else ""))
    if expired:
        lines.append("🍂 Retirée(s), payante(s) et sans offre pour toi depuis longtemps : " + escape_md(_names(expired)))
    if restored:
        lines.append("🛟 Fichier perdu ou abîmé, remis en place : " + escape_md(", ".join(restored)))
    if problems:
        lines.append("⚠️ À vérifier : " + escape_md("; ".join(problems)))
    lines += format_usage(usage)
    return "\n".join(lines)
