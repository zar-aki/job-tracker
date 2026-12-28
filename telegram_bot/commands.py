"""Commandes Telegram pour gérer la liste d'entreprises.

  /add <url> [nom]   ajoute une page carrières (détecte l'API, aperçu immédiat)
  /remove <n|nom>    retire une entreprise
  /list              liste numérotée avec l'état de chaque source
  /check <n|nom>     aperçu des offres pertinentes d'une entreprise, ou de linkedin / indeed
  /discover          propose de nouvelles entreprises (recherche web, payante)
  /help

Une URL collée seule (ou plusieurs, une par ligne) équivaut à /add.
Seul TELEGRAM_CHAT_ID est autorisé. Deux modes : `process_updates()` (appelé au
début du run quotidien) et `listen()` (long polling, processus dédié)."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import date

import requests

from core import claude_query
from core import company_store as store
from pipeline import service
from telegram_bot.notify import TELEGRAM_CHAT_ID, TELEGRAM_TOKEN, escape_md, mask, md_link, send_telegram

OFFSET_PATH = os.path.join(store.DATA_DIR, "telegram_offset.json")
URL_RE = re.compile(r"https?://\S+")
HELP = (
    "*Suivi d'entreprises*\n"
    "/add <url> [nom] — ajouter une page carrières\n"
    "/remove <n|nom> — retirer\n"
    "/list — entreprises suivies\n"
    "/check <n|nom> — voir les offres pertinentes maintenant (aussi : linkedin, indeed)\n"
    "/discover — proposer de nouvelles entreprises (recherche web par IA)\n"
    "Tu peux aussi coller directement une ou plusieurs URLs."
)
STATUS_ICON = {"ok": "✅", "error": "⚠️", "unsupported": "❓", None: "⏳"}


def _jobs_preview(jobs, limit=8) -> list[str]:
    lines = [f"• {md_link(j.title[:70], j.url)} — {escape_md(j.location or '?')}"
             for j in jobs[:limit]]
    if len(jobs) > limit:
        lines.append(f"… et {len(jobs) - limit} autre(s)")
    return lines


def cmd_add(args: str, cfg: dict, http) -> str:
    urls = URL_RE.findall(args)
    if not urls:
        return "Usage : /add <url de la page carrières> [nom]"
    name = URL_RE.sub("", args).strip() or None if len(urls) == 1 else None
    out = []
    for url in urls:
        url = url.rstrip(".,;)")
        refusal = service.jobsite_refusal(url)
        if refusal:
            out.append(f"🚫 {escape_md(refusal)}.")
            continue
        company, outcome, created = service.add_company(url, name, cfg, http)
        res = outcome.result
        head = f"*{escape_md(company['name'])}*"
        if not created:
            out.append(f"ℹ️ {head} est déjà suivie" + (
                " par le bot : elle est maintenant gardée définitivement." if outcome.kept else "."))
            continue
        if res.status == "error":
            out.append(f"⚠️ {head} ajoutée, mais la vérification a échoué : {escape_md(res.error or '')}. "
                       "Nouvel essai au prochain run.")
        elif res.status == "unsupported":
            why = "même par la recherche IA" if res.ai_locate else "et la recherche IA est désactivée"
            out.append(f"❓ {head} ajoutée, mais aucune API reconnue ({why}). "
                       "Astuce : /add avec l'adresse de la liste d'offres chez l'ATS (…myworkdayjobs.com/…).")
        else:
            how = service.api_label(outcome)
            out.append(f"✅ {head} ajoutée ({how}) — {len(res.jobs)} offre(s), "
                       f"{len(outcome.relevant)} pertinente(s).")
            out += _jobs_preview(outcome.relevant)
    return "\n".join(out)


def cmd_remove(args: str, cfg: dict, http) -> str:
    if not args.strip():
        return "Usage : /remove <numéro|nom|url>"
    c = service.remove_company(args)
    return f"🗑 {escape_md(c['name'])} retirée." if c else "Entreprise introuvable (voir /list)."


def cmd_list(args: str, cfg: dict, http) -> str:
    companies = store.load_companies(cfg)
    sites = [f"📬 {service.JOBSITES[s]} — {escape_md(' + '.join(channels) or service.jobsite_problem(s, cfg))}"
             for s, channels in service.jobsite_channels(cfg).items()]
    if not companies:
        return "\n".join(["Aucune entreprise suivie. Envoie une URL de page carrières."] + sites)
    lines, quiet = [f"*{len(companies)} entreprise(s) suivie(s)*"], 0
    for i, c in enumerate(companies, 1):
        s = c["stats"]
        if c["added_by"] == store.AUTO and not s["jobs_relevant"]:
            quiet += 1
            continue
        api = service.api_label(c["ats"]["type"] if c.get("ats") else None)
        detail = f"{api}, {s['jobs_relevant']} pertinente(s)" if s["last_status"] == "ok" \
            else (s["last_error"] or "pas encore vérifiée")
        trial = " 🌱" if c["added_by"] == store.AUTO else ""
        lines.append(f"{i}. {STATUS_ICON.get(s['last_status'], '⏳')} {escape_md(c['name'])}{trial} — {escape_md(detail)}")
    if any(c["added_by"] == store.AUTO for c in companies):
        lines.append("🌱 = ajoutée par le bot" + (
            f" ; {quiet} autre(s) surveillée(s), sans offre pour toi en ce moment" if quiet else ""))
    return "\n".join(lines + sites)


def _check_jobsite(site: str, cfg: dict) -> str:
    label = service.JOBSITES[site]
    problem = service.jobsite_problem(site, cfg)
    if problem:
        return f"{label} — {escape_md(problem)}"
    lines = []
    for s in service.check_jobsites(cfg, only=site):
        lines.append(f"*{label}* — {s.note if s.note and not s.total else f'{s.total} offre(s), {len(s.relevant)} pertinente(s)'}")
        lines += [f"⚠️ {escape_md(e)}" for e in s.errors] + _jobs_preview(s.relevant)
    return "\n".join(lines) or f"{label} : aucune réponse."


def cmd_check(args: str, cfg: dict, http) -> str:
    if args.strip().casefold() in service.JOBSITES:
        return _check_jobsite(args.strip().casefold(), cfg)
    c = store.find(store.load_companies(cfg), args) if args.strip() else None
    if not c:
        return "Usage : /check <numéro|nom> (voir /list), /check linkedin ou /check indeed"
    outcome = service.evaluate(c, cfg, http)
    service.save_search(c, outcome)          # recherche d'accès payée : ne pas la repayer cette nuit
    res = outcome.result
    if res.status != "ok":
        return f"⚠️ {escape_md(c['name'])} : {escape_md(res.error or res.status)}"
    return "\n".join([f"*{escape_md(c['name'])}* — {len(res.jobs)} offre(s), {len(outcome.relevant)} pertinente(s)"]
                     + _jobs_preview(outcome.relevant))


def cmd_discover(args: str, cfg: dict, http) -> str:
    suggestions, cost, error = service.discover(cfg, http)
    if error:
        return f"⚠️ Découverte impossible : {escape_md(error)}"
    if not suggestions:
        return f"Aucune nouvelle entreprise trouvée (coût ${cost:.2f})."
    lines = [f"*{len(suggestions)} entreprise(s) proposée(s)* (coût ${cost:.2f}) — ajoute celles qui t'intéressent :"]
    for i, sg in enumerate(suggestions, 1):
        why = f"\n   _{escape_md(sg.reason)}_" if sg.reason else ""
        if not sg.careers_url:
            lines.append(f"{i}. {escape_md(sg.name)} — page carrières introuvable{why}")
            continue
        how = f"API {sg.api}" if sg.api else ("inaccessible" if sg.error else "API non reconnue")
        lines.append(f"{i}. {escape_md(sg.name)} — {escape_md(how)}{why}\n   `/add {sg.careers_url} {sg.name}`")
    return "\n".join(lines)


COMMANDS = {"add": cmd_add, "remove": cmd_remove, "list": cmd_list, "check": cmd_check,
            "discover": cmd_discover}


def handle_message(text: str, cfg: dict, http) -> str | None:
    """Texte reçu → réponse (None = rien à répondre)."""
    text = (text or "").strip()
    if not text:
        return None
    if not text.startswith("/"):
        if not URL_RE.search(text):
            return HELP
        cmd, args = "add", text
    else:
        cmd, args = (re.split(r"\s+", text[1:], maxsplit=1) + [""])[:2]
        cmd = cmd.split("@")[0].lower()
    if cmd in ("start", "help"):
        return HELP
    handler = COMMANDS.get(cmd)
    if not handler:
        return "Commande inconnue.\n" + HELP
    try:
        return handler(args.strip(), cfg, http)
    except Exception as e:  # une commande ne doit jamais tuer l'écoute
        logging.exception("commande Telegram en échec")
        return f"⚠️ Erreur : {escape_md(str(e))}"


def _api(method: str, **params):
    try:
        r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}", json=params, timeout=70)
        r.raise_for_status()
    except requests.RequestException as e:
        raise requests.RequestException(mask(str(e))) from None   # jeton hors des logs
    return r.json()["result"]


def _load_offset() -> int:
    try:
        with open(OFFSET_PATH) as f:
            return json.load(f)["offset"]
    except (OSError, ValueError, KeyError):
        return 0


def _save_offset(offset: int):
    os.makedirs(store.DATA_DIR, exist_ok=True)
    with open(OFFSET_PATH, "w") as f:
        json.dump({"offset": offset}, f)


def process_updates(cfg: dict, http, timeout: int = 0) -> int:
    """Traite les messages en attente (timeout>0 : long polling). Retourne leur nombre."""
    offset = _load_offset()
    updates = _api("getUpdates", offset=offset, timeout=timeout, allowed_updates=["message"])
    for u in updates:
        offset = u["update_id"] + 1
        _save_offset(offset)   # avant traitement : un message n'est jamais rejoué
        msg = u.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(TELEGRAM_CHAT_ID):
            continue
        reply = handle_message(msg.get("text", ""), cfg, http)
        if reply:
            send_telegram(reply)
    return len(updates)


def listen(cfg: dict, http):
    logging.info("Écoute Telegram démarrée (Ctrl+C pour arrêter)")
    day = None
    while True:
        if day != date.today():        # le plafond de dépense IA vaut par jour d'écoute
            day = date.today()
            claude_query.start_run(cfg["pipeline"]["budget_collect_usd"], cfg["pipeline"]["budget_discovery_usd"])
        try:
            process_updates(cfg, http, timeout=50)
        except requests.RequestException as e:
            logging.warning(f"Telegram indisponible : {mask(str(e))}")
            time.sleep(10)
