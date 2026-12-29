import json
import logging
import re
import shutil
import subprocess
from collections import namedtuple
from contextlib import contextmanager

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


# --- Suivi du run : budgets et modèles réellement utilisés -------------------------
# Deux budgets séparés, sans transfert de l'un à l'autre : récupérer les offres des
# entreprises suivies (lecture par l'IA, recherche de leur API, connecteur Indeed), et
# trouver de nouvelles entreprises. Un appel est débité du budget en cours (`purse`).
#
# config.yaml désigne les modèles par alias (haiku, sonnet) : le CLI les associe à la
# dernière version de chaque gamme, et le modèle de secours peut prendre le relais.
# Le modèle réel est donc relevé dans la réponse (modelUsage) et affiché.
COLLECT, DISCOVERY, REVIEW = "collect", "discovery", "review"
MIN_CALL_BUDGET_USD = 0.03      # en dessous, un appel n'a pas de quoi aboutir : reporté
# L'IA lit des pages écrites par des inconnus : elle n'a que le web. Sans `--tools`, elle
# garderait la lecture de fichiers et les commandes, dans un dossier qui contient .env, et
# sans `--strict-mcp-config` les connecteurs du compte. (Une question coûte aussi moins cher.)
WEB_ONLY = ["--strict-mcp-config", "--tools", "WebSearch", "WebFetch", "--allowedTools", "WebSearch", "WebFetch"]
# Jugement d'un texte déjà en main : aucun outil, ni fichier ni web.
NO_TOOLS = ["--strict-mcp-config", "--tools", ""]
CAP_REACHED = "plafond IA du run atteint (reporté au prochain run)"
TIMED_OUT = "IA : délai dépassé"
_run = {}


def start_run(collect_usd: float | None = None, discovery_usd: float | None = None,
              review_usd: float | None = None):
    """Début d'un run : remet les compteurs à zéro. Plafonds de dépense de chaque
    budget : None = pas de plafond, 0 = aucune dépense."""
    _run.update(caps={COLLECT: collect_usd, DISCOVERY: discovery_usd, REVIEW: review_usd},
                spent={COLLECT: 0.0, DISCOVERY: 0.0, REVIEW: 0.0},
                purse=COLLECT, models=[], skipped=[])


start_run()


@contextmanager
def purse(name: str):
    """Les appels faits dans ce bloc sont débités du budget `name`."""
    previous, _run["purse"] = _run["purse"], name
    try:
        yield
    finally:
        _run["purse"] = previous


def run_usage() -> dict:
    """{"spent": USD au total, "budgets": {nom: (dépensé, plafond)}, "models": [IDs exacts,
    le plus coûteux en premier], "skipped": [libellés]}."""
    return {"spent": sum(_run["spent"].values()), "models": list(_run["models"]), "skipped": list(dict.fromkeys(_run["skipped"])),
            "budgets": {name: (_run["spent"][name], cap) for name, cap in _run["caps"].items()}}


def left() -> float:
    """Reste du budget en cours (infini sans plafond)."""
    cap = _run["caps"][_run["purse"]]
    return float("inf") if cap is None else max(0.0, cap - _run["spent"][_run["purse"]])


def can_afford(budget_usd: float) -> bool:
    """Le reste couvre-t-il (à 20 % près) un appel de ce budget ? Lancé avec trop peu,
    il serait interrompu avant sa réponse : payé pour rien."""
    cap = _run["caps"][_run["purse"]]
    return left() >= max(MIN_CALL_BUDGET_USD, 0.8 * (budget_usd if cap is None else min(budget_usd, cap)))


def postpone(label: str):
    """Appel reporté au prochain run, signalé dans le récapitulatif."""
    _run["skipped"].append(label or "appel IA")


def _budget(budget_usd: float, label: str, whole: bool = False) -> float | None:
    if left() < MIN_CALL_BUDGET_USD or (whole and not can_afford(budget_usd)):
        postpone(label)
        return None
    return min(budget_usd, left())


def _command(prompt: str, ai_cfg: dict, budget: float, output: str, tools: list[str]) -> list[str]:
    cmd = [ai_cfg.get("claude_bin") or CLAUDE_BIN, "-p", prompt, "--output-format", output, *tools,
           "--model", ai_cfg["model"], "--max-budget-usd", f"{budget:.2f}"]
    if ai_cfg.get("fallback_model"):
        cmd += ["--fallback-model", ai_cfg["fallback_model"]]
    if ai_cfg.get("effort"):
        cmd += ["--effort", ai_cfg["effort"]]
    return cmd


def _charge_lost(budget: float):
    """Réponse jamais reçue (délai dépassé) : son coût réel est inconnu, mais l'appel a eu
    lieu. Compté au maximum, pour que le budget de la nuit ne puisse pas être dépassé."""
    _run["spent"][_run["purse"]] += budget


def _account(outer: dict) -> float:
    """Ajoute le coût et les modèles d'une réponse au suivi du run ; retourne le coût."""
    cost = float(outer.get("total_cost_usd") or 0.0)
    _run["spent"][_run["purse"]] += cost
    usage = outer.get("modelUsage") or {}
    for m in sorted(usage, key=lambda m: -(usage[m].get("costUSD") or 0)):
        if m not in _run["models"]:
            _run["models"].append(m)
    return cost


def _call(prompt: str, ai_cfg: dict, budget_usd: float, label: str, whole: bool = False,
          tools: list[str] = WEB_ONLY):
    """Lance `claude -p`. Retourne (texte de la réponse | None, coût, erreur | None, délai dépassé).
    `whole` : reporté si le reste du run ne couvre pas tout le budget de l'appel."""
    budget = _budget(budget_usd, label, whole)
    if budget is None:
        return None, 0.0, CAP_REACHED, False
    cmd = _command(prompt, ai_cfg, budget, "json", tools)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=ai_cfg["timeout_seconds"],
                                stdin=subprocess.DEVNULL)
        outer = json.loads(result.stdout)
    except subprocess.TimeoutExpired as e:
        logging.warning(f"claude -p : pas de réponse après {e.timeout:.0f} s ({label or 'appel IA'})")
        _charge_lost(budget)
        return None, 0.0, TIMED_OUT, True
    except Exception as e:
        logging.warning(f"claude -p failed: {e}")
        return None, 0.0, f"IA : {e.__class__.__name__}", False
    cost = _account(outer)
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


def ask_json(prompt: str, ai_cfg: dict, budget_usd: float, label: str = "",
             whole: bool = False) -> tuple[object, float, str | None]:
    """Appel brut : (JSON de la réponse ou None, coût USD, erreur|None)."""
    text, cost, err, _ = _call(prompt, ai_cfg, budget_usd, label, whole)
    if err:
        return None, cost, err
    return _extract_json(text or ""), cost, None


def judge_json(prompt: str, ai_cfg: dict, budget_usd: float, label: str = "") -> tuple[object, float, str | None]:
    """Comme `ask_json`, sans aucun outil : pour juger un texte fourni dans le prompt."""
    text, cost, err, _ = _call(prompt, ai_cfg, budget_usd, label, tools=NO_TOOLS)
    if err:
        return None, cost, err
    return _extract_json(text or ""), cost, None


# --- Appel d'un outil de connecteur (MCP) ------------------------------------------
# results : [(arguments, texte brut renvoyé par l'outil)] ; servers : état des
# connecteurs au démarrage {nom: "connected" | "needs-auth" | "failed"…}.
ToolRun = namedtuple("ToolRun", ["results", "servers", "cost_usd", "error"])


def call_tool(tools: list[str], calls: list[dict], ai_cfg: dict, budget_usd: float, label: str = "") -> ToolRun:
    """Fait exécuter par `claude -p` un appel d'outil par entrée de `calls`, et
    renvoie les réponses BRUTES de l'outil, relevées dans le flux d'événements.

    Le modèle ne sert qu'à déclencher les appels (un connecteur n'est accessible
    qu'à travers lui) : il ne recopie ni ne résume rien, donc aucune donnée ne peut
    être inventée. `tools` : noms possibles du même outil, selon la façon dont le
    connecteur a été ajouté ; c'est le seul outil que le bot autorise."""
    budget = _budget(budget_usd, label)
    if budget is None:
        return ToolRun([], {}, 0.0, CAP_REACHED)
    short = tools[0].rpartition("__")[2]
    prompt = (f"Appelle l'outil {short} ({' ou '.join(tools)}, celui qui existe) une fois par ligne ci-dessous, "
              "avec exactement ces arguments, tous les appels dans un seul message. Ne commente pas et ne résume "
              "pas les résultats ; quand tous les appels sont faits, réponds uniquement « ok ».\n"
              + "\n".join(json.dumps(c, ensure_ascii=False) for c in calls))
    # ToolSearch seul outil intégré : évite de charger la description de tous les
    # outils des autres connecteurs du compte (coût divisé par ~7 avec 150 outils).
    cmd = _command(prompt, ai_cfg, budget, "stream-json",
                   ["--verbose", "--tools", "ToolSearch", "--allowedTools", *tools])
    error = None
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=ai_cfg["timeout_seconds"],
                             stdin=subprocess.DEVNULL).stdout
    except subprocess.TimeoutExpired as e:      # les réponses déjà reçues sont gardées
        out, error = e.stdout or "", TIMED_OUT
        out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
        _charge_lost(budget)
    except OSError as e:
        logging.warning(f"claude -p failed: {e}")
        return ToolRun([], {}, 0.0, f"IA : {e.__class__.__name__}")

    pending, results, servers, cost, finished = {}, [], {}, 0.0, False
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type") if isinstance(ev, dict) else None
        if kind == "system" and ev.get("subtype") == "init":
            servers = {s.get("name"): s.get("status") for s in ev.get("mcp_servers") or []}
        elif kind in ("assistant", "user"):
            content = (ev.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_use" and block.get("name") in tools:
                    pending[block["id"]] = block.get("input") or {}
                elif block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                    args, text = pending.pop(block["tool_use_id"]), _tool_text(block.get("content"))
                    if block.get("is_error"):
                        error = error or f"{short} : {text[:120]}"
                    else:
                        results.append((args, text))
        elif kind == "result":
            finished, cost = True, _account(ev)
            if ev.get("is_error"):
                error = error or f"IA : {str(ev.get('result') or ev.get('subtype'))[:120]}"
    if not finished and not error:
        error = "IA : réponse interrompue"
    return ToolRun(results, servers, cost, error)


def _tool_text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")
