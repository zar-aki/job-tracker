"""Registre des connecteurs ATS + détection automatique de l'API d'une page carrières."""
from __future__ import annotations

import functools
import html
import logging
import re
import unicodedata
from collections import Counter
from urllib.parse import urlsplit
from typing import Optional

from .base import Board, FetchError, Http, Job, absolute, registrable

PROVIDERS: dict = {}
# Connecteurs génériques : jamais reconnus par motif d'URL, testés en dernier.
GENERIC = {"jsonld", "embedded", "sitemap", "learned", "htmllist"}


def register(cls):
    """Décorateur : enregistre un connecteur (une instance par classe). Une réponse d'une
    forme imprévue (format d'API changé) devient une FetchError structurelle : elle
    relance la détection au lieu d'interrompre la nuit."""
    fetch = cls.__dict__.get("fetch")
    if fetch:
        @functools.wraps(fetch)
        def guarded(self, *args, **kwargs):
            try:
                return fetch(self, *args, **kwargs)
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
                logging.debug(f"{cls.name} : réponse inattendue", exc_info=True)
                raise FetchError(f"format inattendu ({e.__class__.__name__})", transient=False) from e
        cls.fetch = guarded
    PROVIDERS[cls.name] = cls()
    return cls


class Provider:
    """Interface d'un connecteur.

    - `url_patterns` : regex (avec groupes nommés) reconnaissant une URL de ce
      fournisseur ; s'applique aussi, via `from_text`, aux liens/iframes/scripts
      trouvés dans le HTML d'une page carrières sur domaine personnalisé.
    - `board_from_match(m)` : construit les `params` à partir d'un match.
    - `fetch(board, http, queries)` : retourne la liste complète des offres.
    """
    name = ""
    label = ""
    url_patterns: list[re.Pattern] = []
    # Domaines/tokens qui matchent mais ne sont pas des entreprises
    ignored_tokens: set[str] = {"embed", "api", "www", "static", "assets", "cdn"}

    def board_from_match(self, m: re.Match) -> Optional[dict]:
        return {k: v for k, v in m.groupdict().items() if v}

    def from_url(self, url: str) -> Optional[Board]:
        for pat in self.url_patterns:
            m = pat.search(url)
            if m:
                params = self.board_from_match(m)
                if params and not self._ignored(params):
                    return Board(self.name, params)
        return None

    def from_text(self, text: str) -> list[Board]:
        boards = []
        for pat in self.url_patterns:
            for m in pat.finditer(text):
                params = self.board_from_match(m)
                if params and not self._ignored(params):
                    boards.append(Board(self.name, params))
        return boards

    def from_page(self, text: str, url: str) -> Optional[Board]:
        """Reconnaissance par le contenu de la page quand l'URL ne dit rien
        (ex. SuccessFactors sur domaine personnalisé). Défaut : non."""
        return None

    needs_verify = False   # True : la détection appelle verify(board, http) avant de retenir

    def verify(self, board: Board, http: Http) -> bool:
        return True

    def _ignored(self, params: dict) -> bool:
        return any(str(v).casefold() in self.ignored_tokens for v in params.values())

    def fetch(self, board: Board, http: Http, queries: Optional[list[str]] = None) -> list[Job]:
        raise NotImplementedError


def _load_providers():
    # Import tardif : chaque module s'enregistre via @register.
    from . import (  # noqa: F401
        ashby, bamboohr, greenhouse, jsonld, lever, personio, recruitee,
        avature, bigtech, cornerstone, dotjobs, eightfold, embedded, gem, htmllist, icims, smallats, learned, oraclecx, phenom, radancy, sitemap, smartrecruiters, successfactors, talentsoft, teamtailor, workable, workday,
    )


# Liens « voir les offres » depuis une page carrières d'accueil.
_LINK_RE = re.compile(r'<a\b[^>]*?href\s*=\s*["\']([^"\'#][^"\']*)["\'][^>]*>(.*?)</a>', re.I | re.S)
_LIST_HREF = re.compile(
    r"search|positions|openings|opportunit|vacanc|open-roles|/roles|/jobs|job-search|all-jobs|"
    r"listing|offres|emplois|postes|annonces|recrutement|career-search|join-us/jobs", re.I)
_LIST_TEXT = re.compile(
    r"view (all )?(jobs|openings|positions|roles|opportunities)|search (all )?(jobs|roles|openings)|"
    r"open (positions|roles)|see (all )?(jobs|openings|roles|open)|browse (jobs|roles)|all jobs|"
    r"job openings|current openings|find (a |your )?job|explore (jobs|roles|opportunities)|"
    r"voir (toutes )?les offres|toutes (nos|les) offres|nos offres|rechercher (une|des) offres?|"
    r"offres d.emploi|postuler|consulter les offres", re.I)
_SKIP = re.compile(r"\.(png|jpe?g|gif|svg|webp|pdf|css|js|ico|mp4)(\?|$)|^(mailto|tel|javascript):", re.I)
# Fiche d'offre individuelle : /positions/7789554/, /jobs/7168043-account-executive, ?gh_jid=…
_DETAIL = re.compile(r"/\d{5,}(-[\w%-]*)?/?$|[?&](gh_jid|jid|job_?id)=", re.I)
MAX_FOLLOW = 3


def listing_links(text: str, base_url: str, limit: int = MAX_FOLLOW) -> list[str]:
    """Liens probables vers la liste des offres, du plus au moins probable :
    texte du lien explicite (« View all jobs », « Voir les offres ») > chemin
    évocateur (/careers/search, /positions). Même site uniquement, pas de
    fiche d'offre individuelle ni de fichier."""
    base = urlsplit(base_url)
    scored: dict[str, int] = {}
    for href, inner in _LINK_RE.findall(text):
        href = html.unescape(href.strip())
        if _SKIP.search(href):
            continue
        full = absolute(base_url, href).split("#")[0]
        u = urlsplit(full)
        if u.scheme not in ("http", "https") or registrable(u.netloc) != registrable(base.netloc):
            continue
        if full.rstrip("/") == base_url.split("#")[0].rstrip("/") or _DETAIL.search(full):
            continue
        label = re.sub(r"<[^>]+>|\s+", " ", inner)
        score = 2 * bool(_LIST_TEXT.search(label)) + bool(_LIST_HREF.search(u.path + "?" + u.query))
        # sous-domaine dédié du même site (careers.fluor.com depuis www.fluor.com)
        if u.netloc.lower() != base.netloc.lower() and re.match(r"(careers?|jobs|emplois?|carrieres)\.", u.netloc, re.I):
            score += 1
        if score:
            scored[full] = max(score, scored.get(full, 0))
    return sorted(scored, key=lambda k: -scored[k])[:limit]


def _candidates_in_page(text: str, url: str, specific: list) -> list[Board]:
    """ATS identifiés explicitement dans une page, du plus au moins sûr :
    URL de la page, liens / iframes / scripts (le plus fréquent d'abord),
    puis contenu propre à un ATS (from_page)."""
    out: list[Board] = []
    for p in specific:
        b = p.from_url(url)
        if b:
            out.append(b)
    counts: Counter = Counter()
    boards: dict = {}
    for p in specific:
        for b in p.from_text(text):
            key = (b.ats, tuple(sorted(b.params.items())))
            counts[key] += 1
            boards[key] = b
    out += [boards[k] for k, _ in counts.most_common()]
    for p in specific:
        b = p.from_page(text, url)
        if b:
            out.append(b)
    return out


def _first_valid(text: str, url: str, specific: list, http: Http, unsure: Optional[list] = None) -> Optional[Board]:
    """Premier candidat retenu ; un candidat deviné qui ne répond pas
    (vérification) laisse la place au suivant."""
    for b in _candidates_in_page(text, url, specific):
        if _checked(b, http, unsure):
            return b
        if not PROVIDERS[b.ats].needs_verify:
            return b
    return None


def _checked(b: Optional[Board], http: Http, unsure: Optional[list] = None) -> Optional[Board]:
    """Board à vérifier (Eightfold : hôte et domaine ; Workday…) : retenu s'il
    répond. Vérification indéterminée (None : limite de débit) → mis de côté
    dans `unsure`, repris en dernier recours si rien d'autre n'est trouvé."""
    if not b or not PROVIDERS[b.ats].needs_verify:
        return b
    ok = PROVIDERS[b.ats].verify(b, http)
    if ok is None and unsure is not None and b not in unsure:
        unsure.append(b)
    return b if ok else None


def _generic_in_page(text: str, url: str, min_jsonld: int) -> Optional[Board]:
    """Offres sans ATS identifié : JSON-LD JobPosting, puis JSON embarqué."""
    if len(PROVIDERS["jsonld"].extract(text, url)) >= min_jsonld:
        return Board("jsonld", {"url": url})
    if PROVIDERS["embedded"].extract(text, url):
        return Board("embedded", {"url": url})
    return None


# ATS « headless » : le site affiche les offres d'un ATS sans jamais en citer le
# domaine (Stripe, Airbnb → Greenhouse). On essaie le nom de l'entreprise comme
# identifiant, et on ne retient la réponse que si ses offres sont sur la page.
# Ordre : du plus répandu au moins répandu ; Workable en dernier (limite de débit stricte).
PROBE = {
    "greenhouse": lambda t: {"token": t},
    "lever": lambda t: {"token": t, "eu": False},
    "ashby": lambda t: {"token": t},
    "smartrecruiters": lambda t: {"token": t},
    "recruitee": lambda t: {"token": t},
    "teamtailor": lambda t: {"token": t},
    "personio": lambda t: {"token": t, "tld": "de"},
    "bamboohr": lambda t: {"token": t},
    "lever_eu": lambda t: {"token": t, "eu": True},
    "workable": lambda t: {"token": t},
    "rippling": lambda t: {"token": t},
}

# Identifiants « à suffixe » fréquents quand le nom nu était déjà pris
# (andurilindustries, doordashusa, ubisoft2…) : seulement sur les deux ATS
# où l'usage est courant, et seulement pour le premier identifiant candidat.
# Sous-domaines carrières usuels, essayés en dernier recours
SIBLING_SUBDOMAINS = ("jobs", "careers", "emplois", "recrutement", "talent", "join")

PROBE_SUFFIXES = {
    "greenhouse": ("industries", "usa", "inc", "hq", "careers"),
    "smartrecruiters": ("2", "1", "group"),
}


def token_candidates(url: str, name: Optional[str] = None) -> list[str]:
    """Identifiants plausibles chez un ATS : libellé du domaine, nom de
    l'entreprise collé / avec tirets / avec « and », premier mot."""
    host = urlsplit(url).netloc.lower().split(":")[0]
    labels = [l for l in host.split(".")[:-1] if l not in
              ("www", "careers", "career", "jobs", "job", "emplois", "recrutement", "join", "work", "apply",
               "corporate", "corp", "about", "group")]
    cands = labels[-1:] if labels else []
    # domaine partagé d'un ATS (nvidia.wd5.myworkdayjobs.com) : le client est le 1er libellé
    if re.search(r"\.(myworkdayjobs|myworkdaysite|eightfold|icims|taleo|successfactors|oraclecloud|"
                 r"avature|phenompeople|jobvite|bamboohr|recruitee|teamtailor|personio|breezy|hibob)\.", host):
        cands = [host.split(".")[0]]
    # careersatdoordash.com, jobsatacme.com, workatacme.com, joinacme.com → doordash, acme
    if cands:
        bare = re.sub(r"^(?:careers?at|jobsat|workat|lifeat|joinus|join|careers?|jobs)(?=[a-z0-9]{4,})", "", cands[0])
        bare = re.sub(r"(?<=[a-z0-9]{4})(?:careers?|jobs)$", "", bare)
        if bare != cands[0]:
            cands.insert(0, bare)
    if name:
        s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold()
        words = re.sub(r"[^a-z0-9&]+", " ", s).split()
        plain = [w for w in words if w != "&"]
        if plain:
            cands += ["".join(plain), "-".join(plain)]
            if "&" in words:
                cands.append("".join("and" if w == "&" else w for w in words))
            if len(plain) > 1 and len(plain[0]) >= 4:
                cands.append(plain[0])
    out = []
    for c in cands:
        c = c.strip("-")
        if len(c) >= 2 and c not in out:
            out.append(c)
    return out[:5]


def _confirmed(jobs: list[Job], pages: list[str]) -> bool:
    """Preuve que ces offres sont celles de la page : un identifiant d'offre
    présent (≥ 5 chiffres ou UUID), ou au moins deux titres exacts."""
    if not jobs:
        return False
    blob = "\n".join(pages)
    low = html.unescape(blob).casefold()
    for j in jobs:
        jid = str(j.extra.get("id") or "")
        if len(jid) >= 5 and re.search(rf"(?<![\w-]){re.escape(jid)}(?![\w-])", blob):
            return True
    # titre = texte entier d'un élément (pas « software engineers » dans une phrase)
    titles = {j.title.strip().casefold() for j in jobs if len(j.title.strip()) >= 12}
    return sum(1 for t in titles if re.search(r">\s*" + re.escape(t) + r"\s*<", low)) >= 2


def _stale(jobs: list[Job], days: int = 365) -> bool:
    """Tableau abandonné : la plus récente offre datée a plus d'un an
    (vieux comptes LVMH 2016, Saint-Gobain 2018 chez SmartRecruiters)."""
    import datetime
    dates = []
    for j in jobs:
        try:
            dates.append(datetime.date.fromisoformat(str(j.posted or "")[:10]))
        except ValueError:
            continue
    return bool(dates) and max(dates) < datetime.date.today() - datetime.timedelta(days=days)


_TEST_TITLE = re.compile(
    r"\b(?:mock|dummy|do not apply|ne pas postuler|test (?:job|post|posting|requisition|delete)|offre (?:de )?test)\b", re.I)


def is_test_board(jobs: list[Job]) -> bool:
    """Tableau d'essai de l'entreprise, fait surtout de fausses offres (Coveo :
    « Mock Dev Sitecore 2 test EN »). « Test Engineer » reste une vraie offre."""
    return bool(jobs) and 2 * sum(bool(_TEST_TITLE.search(j.title)) for j in jobs) > len(jobs)


def _dead(jobs: list[Job]) -> bool:
    return _stale(jobs) or is_test_board(jobs)


def _probe(url: str, name: Optional[str], pages: list[str], http: Http) -> Optional[Board]:
    """Essaie le nom de l'entreprise chez chaque ATS. Accepté si les offres
    sont sur les pages lues ; sinon si l'employeur du tableau est bien cette
    entreprise (domaine des offres, site web publié ou nom identique)."""
    from .identity import belongs
    for token in token_candidates(url, name):
        for key, params in PROBE.items():
            ats_name = key.split("_")[0]
            board = Board(ats_name, params(token))
            try:
                jobs = PROVIDERS[ats_name].fetch(board, http)
            except FetchError:
                continue
            if not jobs or _dead(jobs):
                continue
            if (pages and _confirmed(jobs, pages)) or belongs(board, jobs, http, name, url):
                return board
    b = _probe_workday(url, name, pages, http)
    if b:
        return b
    # Eightfold : {nom}.eightfold.ai, domaine du site (ou {nom}.com)
    host = urlsplit(url).netloc.lower()
    for token in token_candidates(url, name)[:2]:
        domains = [d for d in (registrable(host), f"{token}.com") if "myworkday" not in d and "eightfold" not in d]
        board = Board("eightfold", {"hosts": f"{token}.eightfold.ai", "domains": ",".join(dict.fromkeys(domains))})
        try:
            jobs = PROVIDERS["eightfold"].fetch(board, http, max_jobs=20)   # échantillon
        except FetchError:
            jobs = []
        # l'espace {nom}.eightfold.ai est attribué par Eightfold et l'API filtre
        # par domaine : des offres pour {nom}.com suffisent comme preuve
        if jobs and not _dead(jobs):
            return board
    first = token_candidates(url, name)[:1]
    for token in first:
        for ats_name, suffixes in PROBE_SUFFIXES.items():
            for suffix in suffixes:
                board = Board(ats_name, PROBE[ats_name](token + suffix))
                try:
                    jobs = PROVIDERS[ats_name].fetch(board, http)
                except FetchError:
                    continue
                # variante : un homonyme (« tesla1 », 1 offre) n'a pas la taille d'un grand groupe
                if jobs and not _dead(jobs) and ((pages and _confirmed(jobs, pages))
                             or (len(jobs) >= 10 and belongs(board, jobs, http, name, url))):
                    return board
    return None


def _probe_workday(url: str, name: Optional[str], pages: list[str], http: Http) -> Optional[Board]:
    """Workday sans lien visible (site maison, ou page carrières qui refuse les robots) :
    nom de l'entreprise essayé comme tenant sur les serveurs Workday courants,
    via leur robots.txt public. Retenu si les offres sont citées sur les pages lues
    ou si la raison sociale des offres est bien cette entreprise."""
    from . import workday as wd
    tokens = [t for t in token_candidates(url, name) if "-" not in t][:2]
    for token in tokens:
        board = wd.probe_sites(token, http)
        if not board:
            continue
        try:
            jobs = wd.sample(board, http)
        except FetchError:
            continue
        if not jobs:
            continue
        if (pages and _confirmed(jobs, pages)) or wd.owned_by(wd.employer(board, http, jobs), token, name, url):
            return board
    return None


def _sibling_careers(url: str, http: Http, specific: list, unsure: list) -> Optional[Board]:
    """Sous-domaine carrières officiel du même site (jobs.vinci.com quand
    www.vinci.com refuse les robots) : autre site public de l'entreprise,
    souvent hébergé par son ATS. Seul un ATS explicitement identifié est
    retenu ; un sous-domaine qui refuse aussi n'est pas réessayé. Le premier
    qui renvoie des offres l'emporte (jobs.capgemini.com est vide,
    careers.capgemini.com non)."""
    host = urlsplit(url).netloc.lower().split(":")[0]
    site = registrable(host)
    found: list[Board] = []
    for sub in SIBLING_SUBDOMAINS:
        cand = f"https://{sub}.{site}/"
        if urlsplit(cand).netloc == host:
            continue
        try:
            final, text = http.get_text(cand)
        except FetchError:
            continue
        b = _first_valid(text, final, specific, http, unsure)
        if not b:
            for link in listing_links(text, final, 2):
                try:
                    lf, lt = http.get_text(link)
                except FetchError:
                    continue
                b = _first_valid(lt, lf, specific, http, unsure)
                if b:
                    break
        if b and b not in found:
            try:
                if PROVIDERS[b.ats].fetch(b, http):
                    return b
            except FetchError:
                pass
            found.append(b)
    return found[0] if found else None


def find_by_name(name: str, http: Http) -> Optional[Board]:
    """API d'une entreprise dont on ne connaît que le nom (vue dans une alerte
    LinkedIn ou Indeed) : sondes par nom, sans page carrières ni IA."""
    _load_providers()
    return _probe("", name, [], http)


# Adresse publique du tableau d'offres, pour les ATS que la sonde par nom reconnaît.
_PUBLIC = {
    "greenhouse": "https://boards.greenhouse.io/{token}",
    "lever": "https://jobs.lever.co/{token}",
    "ashby": "https://jobs.ashbyhq.com/{token}",
    "smartrecruiters": "https://careers.smartrecruiters.com/{token}",
    "recruitee": "https://{token}.recruitee.com",
    "teamtailor": "https://{token}.teamtailor.com",
    "personio": "https://{token}.jobs.personio.{tld}",
    "bamboohr": "https://{token}.bamboohr.com/careers",
    "workable": "https://apply.workable.com/{token}",
    "rippling": "https://ats.rippling.com/{token}/jobs",
    "workday": "https://{tenant}.{wd}.myworkdayjobs.com/{site}",
    "eightfold": "https://{hosts}/careers",
}


def public_url(board: Board) -> str:
    """Adresse à enregistrer pour une entreprise trouvée par son nom ; `from_url` la reconnaît."""
    url = _PUBLIC[board.ats].format(**board.params)
    return url.replace("jobs.lever.co", "jobs.eu.lever.co") if board.params.get("eu") else url


def alternative(url: str, name: Optional[str], failed: Board, http: Http) -> Optional[Board]:
    """Autre source publique quand l'ATS détecté refuse le relevé (défi
    anti-robot, 403/429) : sonde par nom (NVIDIA : Workday limité → Eightfold).
    Le site refusant n'est pas réinterrogé."""
    _load_providers()
    b = _probe(url, name, [], http)
    return b if b and b.ats != failed.ats else None


def detect(url: str, http: Http, name: Optional[str] = None) -> Optional[Board]:
    """Identifie la source d'offres d'une page carrières : la QUALITÉ d'abord
    (collect/quality.py), le coût ensuite.

    Palier A — API officielle d'un ATS :
      1. motif d'URL connu (boards.greenhouse.io/x, x.wd3.myworkdayjobs.com/…), sans réseau ;
      2. page téléchargée : URL finale, liens / iframes / scripts d'un ATS connu, signatures ;
      3. jusqu'à 3 liens « voir les offres » du même site, même analyse ;
      4. sous-domaine carrières officiel (jobs., careers.…) ;
      5. sondes par nom de l'entreprise (une dizaine d'ATS, tenant Workday, Eightfold).
    Palier B — JSON du site : JSON-LD JobPosting, puis JSON embarqué (Next.js…).
    Palier C — sitemap du site (toutes les fiches), puis liste HTML (1res pages).
    Page qui refuse les robots : seuls 4 et 5 sont tentés (le site n'est pas réinterrogé).
    Retourne None si rien n'est reconnu. Une source B ou C médiocre déclenche
    ensuite la recherche d'une meilleure source (pipeline/service.evaluate)."""
    _load_providers()
    specific = [p for p in PROVIDERS.values() if p.name not in GENERIC]

    unsure: list[Board] = []
    for p in specific:
        b = p.from_url(url)
        if b and _checked(b, http, unsure):
            return b

    try:
        final_url, text = http.get_text(url)
    except FetchError as e:
        # Adresse périmée (404/410) : on repart de l'accueil du site, dont les
        # liens « carrières » mènent souvent à la nouvelle page.
        if e.status in (404, 410):
            root = "{0.scheme}://{0.netloc}/".format(urlsplit(url))
            if root.rstrip("/") != url.rstrip("/"):
                return detect(root, http, name)
        # Site qui refuse les robots (401/403/418/429) : on ne le contourne pas,
        # mais l'ATS de l'entreprise publie peut-être une API publique.
        if e.status in (401, 403, 418, 429):
            b = _sibling_careers(url, http, specific, unsure) or _probe(url, name, [], http)
            if b:
                return b
        if unsure:
            return unsure[0]
        raise
    b = _first_valid(text, final_url, specific, http, unsure)
    if b:
        return b

    pages = [(final_url, text)]
    for link in listing_links(text, final_url):
        try:
            link_final, link_text = http.get_text(link)
        except FetchError:
            continue
        b = _first_valid(link_text, link_final, specific, http, unsure)
        if b:
            return b
        pages.append((link_final, link_text))

    if unsure:      # ATS cité par le site mais limité à l'instant : preuve plus forte que la suite
        return unsure[0]

    # Palier A (API officielle) avant les génériques ; à qualité égale, le moins
    # coûteux d'abord : sous-domaine carrières officiel (≤ 6 requêtes, source sûre),
    # puis sondes par nom (10 à 60 requêtes vers des API tierces).
    b = _sibling_careers(final_url, http, specific, unsure) or \
        _probe(final_url, name, [t for _, t in pages], http)
    if b:
        return b

    # Palier B (JSON du site), puis C (sitemap : toutes les fiches ; liste HTML : 1res pages)

    for i, (page_url, page_text) in enumerate(pages):
        # page suivie : une seule offre JSON-LD = fiche d'offre, pas une liste
        b = _generic_in_page(page_text, page_url, min_jsonld=1 if i == 0 else 2)
        if b:
            return b

    from .sitemap import find_job_urls
    hosts, tried = [final_url], {urlsplit(final_url).netloc}
    for page_url, _ in pages[1:]:       # sous-domaine carrières suivi
        if urlsplit(page_url).netloc not in tried:
            tried.add(urlsplit(page_url).netloc)
            hosts.append(page_url)
    for page_url in hosts:
        if find_job_urls(page_url, http):
            return Board("sitemap", {"url": page_url})

    from .htmllist import extract as html_jobs
    for page_url, page_text in pages:
        prefix, jobs = html_jobs(page_text, page_url)
        if jobs:
            return Board("htmllist", {"url": page_url, "prefix": prefix})
    return None


def fetch_jobs(board: Board, http: Http, queries: Optional[list[str]] = None) -> list[Job]:
    _load_providers()
    p = PROVIDERS.get(board.ats)
    if not p:
        raise FetchError(f"connecteur inconnu: {board.ats}", transient=False)
    return p.fetch(board, http, queries)


def from_url(url: str) -> Optional[Board]:
    """ATS reconnu au seul motif de l'adresse (sans réseau ni vérification)."""
    _load_providers()
    for p in PROVIDERS.values():
        if p.name not in GENERIC:
            b = p.from_url(url)
            if b:
                return b
    return None


def label(ats: str) -> str:
    _load_providers()
    p = PROVIDERS.get(ats)
    return p.label if p else ats


def supported() -> list[str]:
    _load_providers()
    return [p.label for p in PROVIDERS.values()]
