"""Envoi des messages Telegram et mise en forme du récapitulatif quotidien."""
import os
import re
from datetime import datetime

import requests
from dotenv import load_dotenv

from core import ROOT

load_dotenv(os.path.join(ROOT, ".env"))

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

MAX_MESSAGE_LENGTH = 4096


_MD_SPECIAL = re.compile(r"([_*`\[])")
_MD_LINK_SPECIAL = re.compile(r"([_*`\[\]])")


def escape_md(text: str, link: bool = False) -> str:
    """Échappe le Markdown (legacy) de Telegram ; `link=True` pour un texte de lien."""
    return (_MD_LINK_SPECIAL if link else _MD_SPECIAL).sub(r"\\\1", text or "")


def mask(text: str) -> str:
    """Retire le jeton Telegram d'un message d'erreur : l'URL de l'API le contient,
    et requests le recopie dans ses exceptions (donc dans les logs)."""
    return text.replace(TELEGRAM_TOKEN, "***") if TELEGRAM_TOKEN else text


def _send(message: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=10)
        resp.raise_for_status()
    except requests.RequestException as e:
        raise requests.RequestException(mask(str(e))) from None
    return resp.json()


def send_telegram(message: str):
    """Send a message to Telegram, splitting into chunks if it exceeds the 4096 char limit."""
    if len(message) <= MAX_MESSAGE_LENGTH:
        return [_send(message)]

    lines = message.split("\n")
    chunks = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > MAX_MESSAGE_LENGTH:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)

    return [_send(chunk) for chunk in chunks]


def format_usage(usage: dict | None) -> list[str]:
    """Modèle réellement utilisé (les alias de config.yaml changent de version tout
    seuls) et coût IA du run : rend visible tout changement de modèle ou de dépense."""
    if not usage or not (usage.get("models") or usage.get("spent") or usage.get("skipped")):
        return []
    lines = [f"🤖 {escape_md(', '.join(usage.get('models') or []) or 'aucun modèle')} · ${usage.get('spent', 0):.2f}"]
    if usage.get("skipped"):
        lines.append("💸 Plafond IA du run atteint, reporté : " + escape_md(", ".join(usage["skipped"])))
    return lines


def format_digest(jobs: list, n_companies: int, problems: list[str], usage: dict | None = None,
                  sites: list = (), added: list[tuple[str, str, int]] = (), expired: list[str] = ()) -> str:
    """Message du run quotidien : nouvelles offres, entreprises et sites d'emploi vérifiés,
    entreprises ajoutées à l'essai (nom, source, offres) ou retirées, problèmes."""
    site_labels = {s.label for s in sites}
    date_str = datetime.now().strftime("%A %d %B %Y").capitalize()
    lines = [f"🧭 *Job Alert — {len(jobs)} nouvelle(s) offre(s)*", f"📅 {date_str}", ""]
    if jobs:
        for i, j in enumerate(jobs, start=1):
            title = j.title if len(j.title) <= 60 else j.title[:57] + "..."
            label = f"{title} — {j.company or j.source} — {j.location or '?'}"
            pct = f" · {round(j.score * 100)}%" if j.score < 1 else ""
            via = f" · via {j.source}" if j.source in site_labels else ""
            lines.append(f"{i}. [{escape_md(label, link=True)}]({j.url}){pct}{via}")
    else:
        lines.append("Aucune nouvelle offre aujourd'hui.")
    lines += ["", f"🔎 {n_companies} entreprise(s) vérifiée(s)"]
    for s in sites:
        if not s.errors or s.total:
            detail = s.note if s.note and not s.total else f"{s.total} offre(s), {len(s.relevant)} pertinente(s)"
            lines.append(f"📬 {s.label} : {escape_md(detail)}")
    if added:
        lines.append(f"🌱 {len(added)} entreprise(s) ajoutée(s) à l'essai (/remove <nom> pour la retirer) :")
        lines += [f"• {escape_md(name)} — {escape_md(source)}, {n} offre(s) pertinente(s)" for name, source, n in added]
    if expired:
        lines.append("🍂 Retirée(s), aucune offre pour toi pendant l'essai : " + escape_md(", ".join(expired)))
    if problems:
        lines.append("⚠️ À vérifier : " + escape_md("; ".join(problems)))
    lines += format_usage(usage)
    return "\n".join(lines)
