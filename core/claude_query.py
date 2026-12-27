import json
import logging
import re
import shutil
import subprocess
from collections import namedtuple

# Chemin résolu une fois (le PATH de cron peut ne pas contenir nvm) ; `ai.claude_bin` le remplace.
CLAUDE_BIN = shutil.which("claude") or "claude"

# careers_url : URL carrières réellement consultée avec succès (sources entreprise, sinon None).
# careers_url_status : verdict du modèle sur l'URL EN CACHE qu'on lui a fournie
#   ("ok" valide / "dead" 404-redirection-vide / None si aucune fournie ou non rapporté).
# jobs : liste d'offres {title, company, location, url, score}.
# cost_usd : coût réel de l'appel (enveloppe claude -p). error : échec ou is_error.
# timed_out : l'appel a dépassé le timeout (erreur transitoire — ne pénalise pas l'URL).
QueryResult = namedtuple(
    "QueryResult",
    ["careers_url", "careers_url_status", "jobs", "cost_usd", "error", "timed_out"],
)


def _extract_json(text: str):
    """Parse un objet ou un tableau JSON, en tolérant la prose ou les clôtures
    markdown autour. Retourne None si rien d'exploitable."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"[\[{].*[\]}]", text, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


# --- Suivi du run : plafond de dépense et modèles réellement utilisés -------------
# config.yaml désigne les modèles par alias (haiku, sonnet) : le CLI les associe à la
# dernière version de chaque gamme, et le modèle de secours peut prendre le relais.
# Le modèle réel est donc relevé dans la réponse (modelUsage) et affiché.
MIN_CALL_BUDGET_USD = 0.03      # en dessous, un appel n'a pas de quoi aboutir : reporté
_run = {"cap": None, "spent": 0.0, "models": [], "skipped": []}


def start_run(cap_usd: float | None):
    """Début d'un run : remet les compteurs à zéro ; `cap_usd` plafonne la dépense
    totale (None ou 0 = pas de plafond)."""
    _run.update(cap=cap_usd or None, spent=0.0, models=[], skipped=[])


def run_usage() -> dict:
    """{"spent": USD, "models": [IDs exacts, le plus coûteux en premier], "skipped": [libellés]}."""
    return {"spent": _run["spent"], "models": list(_run["models"]), "skipped": list(_run["skipped"])}


def _budget(budget_usd: float, label: str) -> float | None:
    if _run["cap"] is None:
        return budget_usd
    left = _run["cap"] - _run["spent"]
    if left < MIN_CALL_BUDGET_USD:
        _run["skipped"].append(label or "appel IA")
        return None
    return min(budget_usd, left)


def _call(prompt: str, ai_cfg: dict, budget_usd: float, label: str):
    """Lance `claude -p`. Retourne (texte de la réponse | None, coût, erreur | None, délai dépassé)."""
    budget = _budget(budget_usd, label)
    if budget is None:
        return None, 0.0, "plafond IA du run atteint (reporté au prochain run)", False
    cmd = [ai_cfg.get("claude_bin") or CLAUDE_BIN, "-p", prompt, "--output-format", "json",
           "--allowedTools", "WebSearch", "WebFetch", "--model", ai_cfg["model"],
           "--max-budget-usd", f"{budget:.2f}"]
    if ai_cfg.get("fallback_model"):
        cmd += ["--fallback-model", ai_cfg["fallback_model"]]
    if ai_cfg.get("effort"):
        cmd += ["--effort", ai_cfg["effort"]]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=ai_cfg["timeout_seconds"])
        outer = json.loads(result.stdout)
    except subprocess.TimeoutExpired as e:
        logging.warning(f"claude -p timed out: {e}")
        return None, 0.0, "IA : délai dépassé", True
    except Exception as e:
        logging.warning(f"claude -p failed: {e}")
        return None, 0.0, f"IA : {e.__class__.__name__}", False
    cost = float(outer.get("total_cost_usd") or 0.0)
    _run["spent"] += cost
    usage = outer.get("modelUsage") or {}
    for m in sorted(usage, key=lambda m: -(usage[m].get("costUSD") or 0)):
        if m not in _run["models"]:
            _run["models"].append(m)
    if outer.get("is_error"):
        logging.warning(f"claude -p reported an error: {outer.get('result')!r}")
        return outer.get("result") if isinstance(outer.get("result"), str) else None, cost, \
            f"IA : {str(outer.get('result'))[:120]}", False
    return outer.get("result") or "", cost, None, False


def ask(prompt: str, ai_cfg: dict, budget_usd: float, label: str = "") -> QueryResult:
    """Réponse attendue : un tableau d'objets (offres, suggestions), ou un objet
    {"careers_url": ..., "jobs": [...]}."""
    text, cost, err, timed_out = _call(prompt, ai_cfg, budget_usd, label)
    data = _extract_json(text) if text else None
    if isinstance(data, dict):
        jobs, status = data.get("jobs"), data.get("careers_url_status")
        return QueryResult(data.get("careers_url") or None, status if status in ("ok", "dead") else None,
                           jobs if isinstance(jobs, list) else [], cost, bool(err), timed_out)
    if isinstance(data, list):
        return QueryResult(None, None, data, cost, bool(err), timed_out)
    return QueryResult(None, None, [], cost, bool(err), timed_out)


def ask_json(prompt: str, ai_cfg: dict, budget_usd: float, label: str = "") -> tuple[object, float, str | None]:
    """Appel brut : (JSON de la réponse ou None, coût USD, erreur|None)."""
    text, cost, err, _ = _call(prompt, ai_cfg, budget_usd, label)
    if err:
        return None, cost, err
    return _extract_json(text or ""), cost, None
