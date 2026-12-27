"""Apprentissage d'une « recette » d'API par observation d'un navigateur.

Pour une page carrières dont aucun connecteur ne reconnaît l'ATS (Oracle,
Eightfold, Phenom, SuccessFactors JavaScript…), on l'ouvre UNE FOIS dans
Chromium sans interface (`learn/capture.js`) et on enregistre les réponses JSON
que la page charge elle-même. On y cherche la liste d'offres, puis on en tire
une recette rejouable SANS navigateur :

    {method, url, body, headers, list_path, champs titre/lieu/lien/id/date,
     modèle d'URL de fiche, pagination}

La recette n'est retenue que si on parvient à la rejouer avec `requests` et
qu'elle redonne les mêmes offres. Elle est ensuite mémorisée comme un ATS
(`ats: {"type": "learned", "params": recette}`) : les runs quotidiens ne
lancent plus de navigateur. Si elle casse (404, format changé), la détection
est refaite, et avec elle l'apprentissage.

Le navigateur ne sert qu'à lire des pages publiques : un site qui refuse les
robots (403) est écarté avant d'arriver ici."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from functools import lru_cache
from typing import Optional
from urllib.parse import urljoin, urlsplit

from .base import Board, FetchError, Job, strip_html
from .embedded import _loc_text
from .registry import Provider, register

CAPTURE_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "learn", "capture.js")
CAPTURE_TIMEOUT = 45          # secondes de chargement de page
MIN_JOBS = 3
MAX_PAGES = 25
MAX_JOBS = 1000
BIG_PAGE = 100                # taille de page tentée quand aucun paramètre de pagination n'existe

TITLE_KEYS = ["title", "jobtitle", "job_title", "postingtitle", "positiontitle", "requisitiontitle",
              "externaltitle", "jobname", "name", "text"]
URL_KEYS = ["url", "absolute_url", "absoluteurl", "joburl", "job_url", "applyurl", "apply_url", "hostedurl",
            "canonicalurl", "canonicalpositionurl", "detailurl", "jobdetailurl", "link", "href",
            "externalpath", "externalurl", "positionurl", "jobpostingurl"]
ID_KEYS = ["id", "jobid", "job_id", "requisitionid", "reqid", "jobreqid", "requisitionnumber",
           "displayjobid", "jobnumber", "shortcode", "uuid", "positionid", "postingid", "ats_job_id"]
LOC_KEYS = ["location", "locations", "primarylocation", "locationname", "location_name", "city",
            "joblocation", "locationstext", "cityState", "worklocation", "office", "offices",
            "formattedlocation", "standardizedlocation", "primarylocationcountry"]
DATE_KEYS = ["posteddate", "postingdate", "dateposted", "postedon", "posted_at", "publishedat",
             "published_at", "createdat", "created_at", "postingstartdate", "t_create", "updated_at",
             "releaseddate", "date"]
DESC_KEYS = ["description", "descriptionplain", "shortdescription", "shortdescriptionstr",
             "summary", "teaser", "jobsummary", "externaldescription"]
JOB_HINT_KEYS = set(LOC_KEYS + DATE_KEYS + ["department", "departments", "category", "categories", "team",
                    "jobfamily", "employmenttype", "workplacetype", "requisitionid", "reqid", "jobreqid",
                    "externalpath", "applyurl", "joburl", "remote", "isremote", "businessunit",
                    "country", "jobtype", "contracttype", "seniority", "workertype"])
TITLE_LIKE = re.compile(r"title", re.I)
HINT_LIKE = re.compile(r"date|posted|location|city|country|department|categor|requisition|region|"
                       r"workplace|employment|schedule|filter|facility|office", re.I)
LIST_HINT = re.compile(r"job|position|posting|opening|vacanc|requisition|listing|offre|career|result|hit", re.I)
PAGING_RE = re.compile(
    r"(?P<pre>(?<![\w])[\"']?(?P<key>offset|start|startrow|startindex|from|skip|page|pagenumber|pageno|"
    r"pageindex|currentpage)[\"']?\s*[:=]\s*\"?)(?P<num>\d{1,6})(?!\d)", re.I)
SIZE_RE = re.compile(
    r"(?P<pre>(?<![\w])[\"']?(?P<key>limit|size|pagesize|page_size|per_page|perpage|rows|num|"
    r"hitsperpage|resultsperpage|maxresults|count)[\"']?\s*[:=]\s*\"?)(?P<num>\d{1,4})(?!\d)", re.I)
# Titres d'offres : au moins une partie doit contenir un mot de métier, sinon
# la liste est autre chose (cookies, articles, lancements, publications…).
JOB_WORDS = re.compile(
    r"\b(engineer|engineering|developer|manager|director|analyst|specialist|technician|technologist|"
    r"intern|internship|co-?op|apprentice|scientist|designer|architect|consultant|coordinator|"
    r"administrator|assistant|associate|officer|lead|head|chief|vp|president|representative|"
    r"executive|advisor|adviser|accountant|controller|auditor|counsel|lawyer|attorney|paralegal|"
    r"operator|mechanic|electrician|welder|machinist|inspector|planner|buyer|supervisor|foreman|"
    r"nurse|pharmacist|physician|therapist|recruiter|principal|senior|junior|sr|jr|"
    r"programmer|researcher|editor|writer|producer|agent|clerk|driver|cashier|"
    r"ingénieur|ingenieur|technicien|technicienne|chef|responsable|stagiaire|stage|alternance|"
    r"alternant|chargé|chargée|directeur|directrice|gestionnaire|conseiller|conseillère|"
    r"développeur|développeuse|opérateur|opératrice|commercial|commerciale|comptable|juriste|"
    r"acheteur|acheteuse|superviseur|contremaître|électricien|mécanicien|soudeur|infirmier|"
    r"infirmière|professionnel|professionnelle|agent|agente|conseillère|analyste|"
    r"spécialiste|coordonnateur|coordonnatrice|adjoint|adjointe|étudiant|étudiante|jointeur|monteur|"
    r"cdi|cdd|h/f|f/h|m/f|w/m)(?:e?s|\(e?s\))?\b", re.I)
MIN_JOB_WORD_SHARE = 0.4
# Domaines tiers qui ne servent jamais des offres (consentement, suivi, outils).
NOT_JOBS_HOST = re.compile(
    r"cookielaw|cookiepro|onetrust|cookiebot|didomi|trustarc|usercentrics|bugherd|hotjar|"
    r"google-analytics|googletagmanager|doubleclick|facebook|linkedin\.com|twitter|youtube|"
    r"vimeo|wistia|intercom|zendesk|hubspot|marketo|segment\.|sentry|newrelic|optimizely|"
    r"contentsquare|qualtrics|drift|cdn\.shopify|oracleinfinity|digitalassistant", re.I)

_LIST_URL = re.compile(r"search|jobs|positions|openings|opportunit|vacanc|offres|emplois|results", re.I)


# ---------------------------------------------------------------- navigateur

@lru_cache(maxsize=1)
def available() -> bool:
    """Node + Playwright installés ?"""
    node = shutil.which("node")
    if not node or not os.path.exists(CAPTURE_JS):
        return False
    r = subprocess.run([node, "-e", "require('playwright')"], capture_output=True,
                       cwd=os.path.dirname(CAPTURE_JS))
    return r.returncode == 0


def capture(url: str) -> dict:
    """Charge la page dans Chromium et renvoie {final_url, links, responses[]}."""
    try:
        r = subprocess.run([shutil.which("node"), CAPTURE_JS, url, str(CAPTURE_TIMEOUT)],
                           capture_output=True, text=True, timeout=CAPTURE_TIMEOUT + 40)
        return json.loads(r.stdout or "{}")
    except (subprocess.TimeoutExpired, ValueError) as e:
        return {"url": url, "error": f"capture: {e.__class__.__name__}", "links": [], "responses": []}


# ------------------------------------------------------------------ analyse

def _lower_map(d: dict) -> dict:
    return {k.lower(): k for k in d}


def _pick(lmap: dict, candidates: list[str], like: Optional[re.Pattern] = None) -> Optional[str]:
    for c in candidates:
        if c.lower() in lmap:
            return lmap[c.lower()]
    if like:   # nom proche : « unifiedStandardTitle », « jobPostingTitle »…
        for lk in sorted(lmap, key=len):
            if like.search(lk) and "url" not in lk and "id" != lk[-2:]:
                return lmap[lk]
    return None


def _unwrap(d):
    """Offre emballée dans un objet à clé unique ({"response": {...}}) → l'objet."""
    if isinstance(d, dict) and len(d) == 1:
        (k, v), = d.items()
        if isinstance(v, dict):
            return v
    return d


def _is_job(d) -> bool:
    d = _unwrap(d)
    if not isinstance(d, dict):
        return False
    lmap = _lower_map(d)
    tk = _pick(lmap, TITLE_KEYS, TITLE_LIKE)
    title = d.get(tk) if tk else None
    hint = bool(JOB_HINT_KEYS & lmap.keys()) or any(HINT_LIKE.search(k) for k in lmap)
    return isinstance(title, str) and 3 <= len(title) <= 200 and hint


def _arrays(node, path=()):
    if isinstance(node, list):
        dicts = [x for x in node if isinstance(x, dict)]
        if len(dicts) >= MIN_JOBS:
            yield path, node
        for i, x in enumerate(node[:50]):
            yield from _arrays(x, path + (i,))
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _arrays(v, path + (k,))


def _title_key(items: list[dict]) -> Optional[str]:
    """Champ titre : nom connu d'abord ; parmi les noms « …title… », celui dont
    les valeurs ressemblent à des titres (avec espaces), pas à des slugs."""
    lmap = {}
    for it in items[:20]:
        for lk, k in _lower_map(it).items():
            lmap.setdefault(lk, k)
    exact = _pick(lmap, TITLE_KEYS)
    likes = [k for lk, k in lmap.items() if TITLE_LIKE.search(lk) and "url" not in lk and lk[-2:] != "id"]
    best, best_score = exact, -1.0
    for k in ([exact] if exact else []) + likes:
        vals = [it.get(k) for it in items[:20]]
        vals = [v for v in vals if isinstance(v, str) and v.strip()]
        if not vals:
            continue
        score = sum(" " in v.strip() for v in vals) / len(vals) + (0.01 if k == exact else 0)
        if score > best_score:
            best, best_score = k, score
    return best


def job_word_share(items: list) -> float:
    """Part des titres qui contiennent un mot de métier."""
    items = [_unwrap(it) for it in items[:40] if isinstance(it, dict)]
    tk = _title_key(items)
    titles = [it[tk] for it in items if tk and isinstance(it.get(tk), str)]
    if not titles:
        return 0.0
    return sum(bool(JOB_WORDS.search(t.replace("-", " ").replace("_", " "))) for t in titles) / len(titles)


def find_lists(body) -> list[tuple[float, tuple, list]]:
    """Tableaux d'offres d'une réponse JSON, du plus au moins probable."""
    out = []
    for path, arr in _arrays(body):
        dicts = [x for x in arr if isinstance(x, dict)]
        jobs = [x for x in dicts if _is_job(x)]
        if len(jobs) < MIN_JOBS or len(jobs) < 0.6 * len(dicts):
            continue
        sample = _lower_map(_unwrap(jobs[0]))
        if job_word_share(jobs) < MIN_JOB_WORD_SHARE:
            continue
        score = len(jobs)
        score *= 2 if LIST_HINT.search("/".join(map(str, path))) else 1
        score *= 1.5 if (_pick(sample, URL_KEYS) or _pick(sample, ID_KEYS)) else 1
        out.append((score, path, jobs))
    return sorted(out, key=lambda t: -t[0])


def _walk(body, path):
    for p in path:
        body = body[p]
    return body


def _scalars(it: dict) -> dict:
    return {k: str(v) for k, v in it.items()
            if isinstance(v, (str, int)) and not isinstance(v, bool) and 3 <= len(str(v)) <= 150}


def _url_template(items: list[dict], links: list[str]) -> Optional[str]:
    """Modèle d'URL de fiche déduit des liens de la page : un lien qui contient
    des valeurs d'une offre (identifiant, titre-URL…) devient un modèle,
    ex. …/job/{urlTitle}/{id}-fr_FR. Retenu s'il vaut pour ≥ 2 offres."""
    if not links:
        return None
    votes: dict[str, int] = {}
    for it in items[:15]:
        fields = sorted(_scalars(it).items(), key=lambda kv: -len(kv[1]))
        for link in links:
            tpl, used = link, 0
            for k, v in fields:
                rx = re.compile(rf"(?<![\w%]){re.escape(v)}(?![\w%])")
                if rx.search(tpl):
                    tpl, used = rx.sub("{" + k + "}", tpl, count=1), used + 1
            # au moins un champ « identifiant » (chiffres) pour éviter les faux amis
            if used and re.search(r"\{[^}]+\}", tpl) and any(
                    v.isdigit() and "{" + k + "}" in tpl for k, v in fields):
                votes[tpl] = votes.get(tpl, 0) + 1
                break
    if not votes:
        return None
    tpl, n = max(votes.items(), key=lambda kv: kv[1])
    return tpl if n >= min(2, len(items)) else None


def _fill(tpl: str, it: dict) -> Optional[str]:
    out = tpl
    for k in re.findall(r"\{([^}]+)\}", tpl):
        if it.get(k) in (None, ""):
            return None
        out = out.replace("{" + k + "}", str(it[k]))
    return out


def build_recipe(resp: dict, path: tuple, items: list[dict], page_url: str, links: list[str]) -> dict:
    unwrap = next(iter(items[0])) if _unwrap(items[0]) is not items[0] else None
    items = [_unwrap(it) for it in items]
    lmap = {}
    for it in items[:20]:                 # clés présentes dans les offres
        for lk, k in _lower_map(it).items():
            lmap.setdefault(lk, k)
    id_key = _pick(lmap, ID_KEYS)
    url_key = _pick(lmap, URL_KEYS)
    recipe = {
        "method": resp["method"],
        "url": resp["url"],
        "body": resp.get("post_data"),
        "headers": resp.get("headers") or {},
        "list_path": list(path),
        "unwrap": unwrap,
        "fields": {
            "title": _title_key(items), "url": url_key, "id": id_key,
            "location": _pick(lmap, LOC_KEYS), "date": _pick(lmap, DATE_KEYS),
            "description": _pick(lmap, DESC_KEYS),
        },
        "url_template": None if url_key else _url_template(items, links),
        "page_url": page_url,
        "paging": None,
    }
    return recipe


def extract(body, recipe: dict) -> list[Job]:
    try:
        items = _walk(body, recipe["list_path"])
    except (KeyError, IndexError, TypeError):
        return []
    if not isinstance(items, list):
        return []
    f, jobs = recipe["fields"], []
    for it in items:
        if recipe.get("unwrap") and isinstance(it, dict):
            it = it.get(recipe["unwrap"], it)
        if not isinstance(it, dict) or not f.get("title"):
            continue
        title = it.get(f["title"])
        if not isinstance(title, str) or not title.strip():
            continue
        jid = it.get(f["id"]) if f.get("id") else None
        url = it.get(f["url"]) if f.get("url") else None
        if isinstance(url, dict):
            url = url.get("href") or url.get("url")
        if isinstance(url, str) and url.strip():
            url = urljoin(recipe["page_url"], url.strip())
        elif recipe.get("url_template") and _fill(recipe["url_template"], it):
            url = _fill(recipe["url_template"], it)
        elif jid is not None:
            url = f"{recipe['page_url'].split('#')[0]}#job-{jid}"
        else:
            continue
        date = it.get(f["date"]) if f.get("date") else None
        desc = it.get(f["description"]) if f.get("description") else None
        jobs.append(Job(
            title=strip_html(title), url=url,
            location=_loc_text(it.get(f["location"])) if f.get("location") else "",
            posted=date[:10] if isinstance(date, str) else None,
            description=strip_html(desc) if isinstance(desc, str) else "",
            extra={"id": str(jid)} if jid is not None else {}))
    return jobs


# ------------------------------------------------------------------- rejeu

def _call(recipe: dict, http, url: str, body: Optional[str]):
    return http.request_json(recipe["method"], url, body, recipe.get("headers"))


def _subst(text: Optional[str], rx: re.Pattern, value: int) -> Optional[str]:
    if text is None:
        return None
    return rx.sub(lambda m: m.group("pre") + str(value), text, count=1)


def _find(rx: re.Pattern, recipe: dict):
    for where in ("url", "body"):
        m = rx.search(recipe.get(where) or "")
        if m:
            return where, m.group("key").lower(), int(m.group("num"))
    return None


def detect_paging(recipe: dict, http, first: list[Job]) -> Optional[dict]:
    """Paramètre de pagination dans l'URL ou le corps (offset, start, page…).
    À défaut, tente d'agrandir la taille de page (limit, size…)."""
    found = _find(PAGING_RE, recipe)
    if found:
        where, key, start = found
        kind = "page" if "page" in key else "offset"
        return {"where": where, "kind": kind, "start": start}
    size = _find(SIZE_RE, recipe)
    if size and size[2] < BIG_PAGE:
        where, key, n = size
        trial = dict(recipe)
        trial[where] = _subst(recipe[where], SIZE_RE, BIG_PAGE)
        try:
            more = extract(_call(trial, http, trial["url"], trial["body"]), recipe)
        except FetchError:
            return None
        if len(more) > len(first):
            paging = {"where": where, "kind": "size", "start": BIG_PAGE}
            # Pagination absente de la requête d'origine : on essaie d'insérer
            # un offset à côté du paramètre de taille (même séparateur), et on
            # ne le garde que si la page suivante apporte de nouvelles offres.
            if len(more) >= BIG_PAGE:
                trial2 = dict(trial)
                trial2[where] = _with_offset(trial[where], BIG_PAGE)
                try:
                    nxt = extract(_call(trial2, http, trial2["url"], trial2["body"]), recipe)
                except FetchError:
                    nxt = []
                if {j.url for j in nxt} - {j.url for j in more}:
                    paging["kind"] = "size+offset"
            return paging
    return None


def _with_offset(text: str, offset: int) -> str:
    """Ajoute `offset` juste après le paramètre de taille, avec le même
    séparateur : `,limit=100` → `,limit=100,offset=100` ; `&rows=100` →
    `&rows=100&offset=100` ; `"size": 100` → `"size": 100, "offset": 100`."""
    m = SIZE_RE.search(text)
    if not m:
        return text
    end = m.end()
    pre = m.group("pre")
    if ":" in pre:                       # JSON
        quote = '"' if pre.lstrip().startswith('"') else ""
        ins = f', {quote}offset{quote}: {offset}'
    else:
        sep = text[m.start() - 1] if m.start() > 0 and text[m.start() - 1] in ",;&?" else "&"
        sep = "&" if sep == "?" else sep
        ins = f"{sep}offset={offset}"
    return text[:end] + ins + text[end:]


def replay(recipe: dict, http) -> list[Job]:
    """Exécute la recette, pagination comprise, sans navigateur."""
    pg = recipe.get("paging")
    if pg and pg["kind"] in ("size", "size+offset"):
        base = dict(recipe)
        base[pg["where"]] = _subst(recipe[pg["where"]], SIZE_RE, pg["start"])
        jobs = extract(_call(base, http, base["url"], base["body"]), recipe)
        if pg["kind"] == "size":
            return jobs
        seen = {j.url for j in jobs}
        for i in range(1, MAX_PAGES):
            r = dict(base)
            r[pg["where"]] = _with_offset(base[pg["where"]], i * pg["start"])
            try:
                page = extract(_call(r, http, r["url"], r["body"]), recipe)
            except FetchError:
                break
            new = [j for j in page if j.url not in seen]
            if not new:
                break
            seen.update(j.url for j in new)
            jobs += new
            if len(jobs) >= MAX_JOBS:
                break
        return jobs
    first = extract(_call(recipe, http, recipe["url"], recipe["body"]), recipe)
    if not pg or not first:
        return first
    jobs, seen = list(first), {j.url for j in first}
    step = len(first)
    for i in range(1, MAX_PAGES):
        value = pg["start"] + (i if pg["kind"] == "page" else i * step)
        r = dict(recipe)
        r[pg["where"]] = _subst(recipe[pg["where"]], PAGING_RE, value)
        try:
            page = extract(_call(r, http, r["url"], r["body"]), recipe)
        except FetchError:
            break
        new = [j for j in page if j.url not in seen]
        if not new:
            break
        seen.update(j.url for j in new)
        jobs += new
        if len(jobs) >= MAX_JOBS:
            break
    return jobs


# -------------------------------------------------------------- orchestration

def verified(captured: list, replayed: list[Job], recipe: dict) -> bool:
    """Le rejeu sans navigateur redonne-t-il bien des offres ? Mêmes titres ou
    mêmes identifiants que la capture ; à défaut (langue ou ordre dépendant
    de la session), des titres qui ressemblent eux-mêmes à des offres."""
    if len(replayed) < MIN_JOBS:
        return False
    f = recipe["fields"]
    caps = [_unwrap(it) for it in captured]
    titles = {strip_html(str(it.get(f["title"]))) for it in caps}
    ids = {str(it.get(f["id"])) for it in caps} if f.get("id") else set()
    need = min(3, len(replayed))
    if sum(j.title in titles for j in replayed) >= need:
        return True
    if ids and sum(j.extra.get("id") in ids for j in replayed) >= need:
        return True
    share = sum(bool(JOB_WORDS.search(j.title)) for j in replayed[:40]) / min(40, len(replayed))
    return share >= 0.5


def _listing_candidates(cap: dict, limit: int = 2) -> list[str]:
    base = urlsplit(cap.get("final_url") or cap.get("url") or "")
    site = ".".join(base.netloc.split(".")[-2:])
    out = []
    for link in cap.get("links") or []:
        u = urlsplit(link)
        if u.scheme not in ("http", "https") or not u.netloc.endswith(site):
            continue
        if link.split("#")[0].rstrip("/") == (cap.get("final_url") or "").split("#")[0].rstrip("/"):
            continue
        if _LIST_URL.search(u.path) and not re.search(r"/\d{5,}|[?&](gh_jid|jobid)=", link, re.I):
            clean = link.split("#")[0]
            if clean not in out:
                out.append(clean)
    # pages de recherche d'abord, puis sans paramètres, puis les plus courtes
    out.sort(key=lambda l: (not re.search(r"search|/jobs|positions|offres", urlsplit(l).path, re.I),
                            urlsplit(l).query != "", len(l)))
    return out[:limit]


_KNOWN_API = [
    (re.compile(r"(?:boards-)?api\.greenhouse\.io/v1/boards/([\w-]+)"), "greenhouse", "token"),
    (re.compile(r"api(?:\.eu)?\.lever\.co/v0/postings/([\w-]+)"), "lever", "token"),
    (re.compile(r"api\.ashbyhq\.com/posting-api/job-board/([\w.-]+)"), "ashby", "token"),
]


def known_provider(resps: list[dict]) -> Optional[Board]:
    """La page interroge un ATS qu'on sait déjà lire : pas besoin de recette."""
    from .registry import GENERIC, PROVIDERS
    for resp in resps:
        u = resp["url"]
        for rx, ats, key in _KNOWN_API:
            m = rx.search(u)
            if m:
                params = {key: m.group(1)}
                if ats == "lever":
                    params["eu"] = ".eu." in u
                return Board(ats, params)
        for name, prov in PROVIDERS.items():
            if name in GENERIC:
                continue
            board = prov.from_url(u)
            if board:
                return board
    return None


def learn(url: str, http, log: Optional[list] = None) -> Optional[dict]:
    """Apprend une recette pour `url` ; None si aucune liste d'offres rejouable.
    Renvoie {"known": board} quand la page appelle un ATS déjà géré.
    `log` (liste) reçoit le déroulé, pour expliquer ce qui s'est passé."""
    log = log if log is not None else []
    if not available():
        log.append("navigateur indisponible (node + playwright requis)")
        return None
    queue, tried = [url], set()
    while queue and len(tried) < 3:
        page = queue.pop(0)
        if page in tried:
            continue
        tried.add(page)
        cap = capture(page)
        resps = cap.get("responses") or []
        log.append(f"page {page} : {len(resps)} réponse(s) JSON capturée(s)"
                   + (f" ({cap['error']})" if cap.get("error") else ""))
        known = known_provider(resps)
        if known:
            log.append(f"  la page appelle une API déjà connue : {known.ats} {known.params}")
            return {"known": known.to_dict()}
        cands = []
        for resp in resps:
            if NOT_JOBS_HOST.search(urlsplit(resp["url"]).netloc):
                continue
            for score, path, items in find_lists(resp["body"])[:2]:
                cands.append((score, resp, path, items))
        cands.sort(key=lambda c: -c[0])
        for score, resp, path, items in cands[:4]:
            recipe = build_recipe(resp, path, items, cap.get("final_url") or page, cap.get("links") or [])
            where = f"{resp['method']} {resp['url'][:90]} → {'/'.join(map(str, path))}"
            try:
                first = extract(_call(recipe, http, recipe["url"], recipe["body"]), recipe)
            except FetchError as e:
                log.append(f"  candidat {where} : {len(items)} offres vues, rejeu impossible ({e})")
                continue
            if not verified(items, first, recipe):
                log.append(f"  candidat {where} : rejeu différent ({len(first)} offres)")
                continue
            recipe["paging"] = detect_paging(recipe, http, first)
            log.append(f"  ✅ recette retenue : {where} — {len(first)} offres/page, "
                       f"pagination {recipe['paging'] or 'aucune'}, "
                       f"lien de fiche {'champ ' + recipe['fields']['url'] if recipe['fields']['url'] else (recipe['url_template'] or 'aucun (ancre #job-id)')}")
            return recipe
        nxt = [l for l in _listing_candidates(cap) if l not in tried]
        if nxt:
            log.append(f"  pas de recette sur cette page ; essai des liens {nxt}")
        queue += nxt
    return None


@register
class Learned(Provider):
    name, label = "learned", "Recette apprise (navigateur)"
    url_patterns: list = []

    def fetch(self, board: Board, http, queries=None):
        return replay(board.params, http)
