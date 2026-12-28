"""Types et utilitaires communs aux connecteurs ATS (Applicant Tracking Systems)."""
from __future__ import annotations

import codecs
import html
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlsplit

import requests

from core.models import Job  # noqa: F401  (réexporté : ats.Job)

USER_AGENT = "Mozilla/5.0 (compatible; JobTrackerBot/1.0)"
# Valeurs par défaut ; config.yaml (`collect.network`) les remplace via collect.configure().
TIMEOUT = 40
RETRIES = 1
RETRIES_429 = 2          # essais supplémentaires sur « trop de requêtes »
# Domaines partagés par des milliers de clients et protégés par un limiteur
# (Cloudflare) : intervalle plus long entre deux appels, tous clients confondus.
SLOW_DOMAINS = {"myworkdayjobs.com": 2.0, "myworkdaysite.com": 2.0}
MAX_RETRY_AFTER = 20     # au-delà, on abandonne pour ce run (ex. Workable : 25 min)
MIN_INTERVAL = 0.3       # secondes entre deux requêtes vers un même domaine


class FetchError(Exception):
    """Échec de récupération. `transient=True` : timeout / 429 / 5xx / réseau
    (à réessayer plus tard, ne remet pas en cause la détection).
    `transient=False` : 404 / réponse inattendue (structurel → re-détecter)."""

    def __init__(self, message: str, transient: bool = True, status: Optional[int] = None):
        super().__init__(message)
        self.transient = transient
        self.status = status           # code HTTP si l'échec vient d'une réponse


# Suffixes en deux parties : « .co.uk », « .gouv.fr », et les provinces au Canada (« .qc.ca »).
_SUFFIX = {"co", "com", "net", "org", "edu", "gov", "gouv", "gob", "ac", "asso"}
_SUFFIX_CA = {"gc", "ab", "bc", "mb", "nb", "nl", "ns", "nt", "nu", "on", "pe", "qc", "sk", "yk"}


def registrable(url_or_host: str) -> str:
    """Site d'une adresse, sans ses sous-domaines : « jobs.acme.co.uk » → « acme.co.uk ».
    "" si l'adresse est mal formée."""
    try:
        host = urlsplit(url_or_host).netloc if "//" in url_or_host else url_or_host
    except ValueError:
        return ""
    parts = host.lower().split(":")[0].split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and (
            parts[-2] in _SUFFIX or parts[-1] == "ca" and parts[-2] in _SUFFIX_CA):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def absolute(base: str, href: str) -> str:
    """Adresse complète d'un lien de page ; "" s'il est mal formé (« http://[… »)."""
    try:
        full = urljoin(base, href)
        urlsplit(full)
        return full
    except ValueError:
        return ""


_CHARSET = re.compile(rb"(?:charset|encoding)\s*=\s*[\"']?\s*([\w-]+)", re.I)


def decode(r: requests.Response, content: bytes) -> str:
    """Texte d'une page. Quand l'en-tête ne dit pas le jeu de caractères, `requests`
    suppose l'ISO-8859-1 (« IngÃ©nieur ») : on prend celui qu'annonce la page, sinon
    l'UTF-8. Un caractère coupé en fin de lecture plafonnée est toléré."""
    if "charset" in (r.headers.get("Content-Type") or "").lower():
        declared = r.encoding
    else:
        m = _CHARSET.search(content[:2048])
        declared = m.group(1).decode() if m else None
    if not declared:
        try:
            return codecs.getincrementaldecoder("utf-8")().decode(content)
        except UnicodeDecodeError:
            declared = "cp1252"
    try:
        return content.decode(declared, errors="replace")
    except LookupError:                  # jeu de caractères inconnu
        return content.decode("utf-8", errors="replace")


@dataclass
class Board:
    """Identifie une page carrières servie par un ATS : `ats` = nom du
    fournisseur, `params` = ce dont son connecteur a besoin (token, tenant…)."""
    ats: str
    params: dict

    def to_dict(self) -> dict:
        return {"type": self.ats, "params": self.params}

    @staticmethod
    def from_dict(d: dict) -> "Board":
        return Board(d["type"], dict(d.get("params") or {}))


class Http:
    """Mince couche sur requests : erreurs normalisées en FetchError.
    Les tests la remplacent par un faux objet de même interface."""

    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", USER_AGENT)

    # Un ATS sert tous ses clients depuis le même domaine (*.myworkdayjobs.com…) :
    # sans frein, plusieurs entreprises contrôlées en parallèle déclenchent un 429.
    # Verrou + intervalle minimal par domaine, partagés entre toutes les instances.
    _gates: dict = {}
    _gates_lock = threading.Lock()

    @classmethod
    def _gate(cls, url: str):
        domain = registrable(url)
        with cls._gates_lock:
            return cls._gates.setdefault(domain, {"lock": threading.Lock(), "last": 0.0})

    def _send(self, method: str, url: str, timeout: Optional[float] = None, **kw) -> requests.Response:
        timeout = TIMEOUT if timeout is None else timeout
        gap = kw.pop("gap", None)
        gate = self._gate(url)
        with gate["lock"]:
            interval = SLOW_DOMAINS.get(registrable(url), MIN_INTERVAL) if gap is None else gap
            wait = interval - (time.monotonic() - gate["last"])
            if wait > 0:
                time.sleep(wait)
            try:
                return self.session.request(method, url, timeout=timeout, **kw)
            finally:
                gate["last"] = time.monotonic()

    def _request(self, method: str, url: str, retries: Optional[int] = None, **kw) -> requests.Response:
        retries = RETRIES if retries is None else retries
        errors = throttled = 0
        while True:
            try:
                r = self._send(method, url, **kw)
            except requests.RequestException as e:
                errors += 1
                if errors <= retries:
                    continue
                raise FetchError(f"réseau: {e.__class__.__name__}", transient=True)
            if r.status_code == 429 and r.headers.get("cf-mitigated") == "challenge":
                # vérification anti-robot : on ne la contourne pas et on ne
                # martèle pas (réessayer prolonge le blocage) ; prochain run.
                break
            if r.status_code == 429 and throttled < RETRIES_429:
                throttled += 1
                try:
                    delay = float(r.headers.get("Retry-After", 3 * throttled))
                except ValueError:
                    delay = 3 * throttled
                if delay <= MAX_RETRY_AFTER:
                    time.sleep(delay)
                    continue
            elif r.status_code >= 500 and errors < retries:
                errors += 1
                continue
            break
        if r.status_code in (404, 410):
            raise FetchError(f"HTTP {r.status_code}", transient=False, status=r.status_code)
        if r.status_code == 429 or r.status_code >= 500:
            raise FetchError(f"HTTP {r.status_code}", transient=True, status=r.status_code)
        if r.status_code >= 400:
            raise FetchError(f"HTTP {r.status_code}", transient=False, status=r.status_code)
        return r

    def peek(self, url: str, gap: float = 0.5, max_bytes: int = 65536) -> tuple[int, str]:
        """Petite lecture d'essai (robots.txt) : (statut, début du texte), sans
        nouvel essai ni exception sur un statut HTTP. `gap` remplace l'intervalle
        du domaine : une sonde légère n'a pas besoin du frein des API lentes."""
        try:
            r = self._send("GET", url, timeout=min(TIMEOUT, 15), stream=True, gap=gap)
        except requests.RequestException as e:
            raise FetchError(f"réseau: {e.__class__.__name__}", transient=True)
        try:
            chunks, size = [], 0
            for chunk in r.iter_content(16384):
                chunks.append(chunk)
                size += len(chunk)
                if size >= max_bytes:
                    break
        except requests.RequestException:
            pass
        finally:
            r.close()
        return r.status_code, decode(r, b"".join(chunks))

    def get_json(self, url: str, params: Optional[dict] = None):
        r = self._request("GET", url, params=params, headers={"Accept": "application/json"})
        try:
            return r.json()
        except ValueError:
            raise FetchError("réponse non-JSON", transient=False)

    def post_json(self, url: str, body: dict):
        r = self._request("POST", url, json=body, headers={"Accept": "application/json"})
        try:
            return r.json()
        except ValueError:
            raise FetchError("réponse non-JSON", transient=False)

    def request_json(self, method: str, url: str, body: Optional[str] = None,
                     headers: Optional[dict] = None):
        """Requête brute (recette apprise) : corps texte tel quel, en-têtes donnés."""
        kw = {"headers": dict(headers or {})}
        kw["headers"].setdefault("Accept", "application/json")
        if body is not None:
            kw["data"] = body.encode()
        r = self._request(method, url, **kw)
        try:
            return r.json()
        except ValueError:
            raise FetchError("réponse non-JSON", transient=False)

    def get_text(self, url: str, max_bytes: Optional[int] = None,
                 deadline: float = 30.0) -> tuple[str, str]:
        """Retourne (url finale après redirections, corps texte). Avec
        `max_bytes`, lecture en flux tronquée à cette taille ou à `deadline`
        secondes (gros sitemaps)."""
        if max_bytes is None:
            for _ in range(3):
                r = self._request("GET", url)
                text = decode(r, r.content)
                # Pare-feu anti-robot qui répond 200/202 avec un défi : traité comme
                # un refus (403). On ne tente pas de le résoudre.
                if r.headers.get("x-amzn-waf-action") == "challenge" or (
                        len(text) < 5000 and "_Incapsula_Resource" in text):
                    raise FetchError("HTTP 403 (défi anti-robot)", transient=False, status=403)
                # Redirection par <meta http-equiv="refresh"> sur une page vide
                m = _META_REFRESH.search(text) if len(text) < 3000 else None
                if not m:
                    return r.url, text
                url = absolute(r.url, m.group(1).strip("'\" "))
                if not url:
                    return r.url, text
            return r.url, text
        # lecture plafonnée = contenu accessoire (sitemap) : délai court, sans nouvel essai
        r = self._request("GET", url, stream=True, timeout=min(TIMEOUT, deadline), retries=0)
        start, chunks, size = time.monotonic(), [], 0
        try:
            for chunk in r.iter_content(65536):
                chunks.append(chunk)
                size += len(chunk)
                if size >= max_bytes or time.monotonic() - start > deadline:
                    break
        except requests.RequestException:
            pass
        finally:
            r.close()
        return r.url, decode(r, b"".join(chunks))


class Partial(list):
    """Offres d'une liste trop longue pour être lue en entier : il en reste sur le site."""


SEARCH_PAGES = 5         # pages lues par mot-clé quand la liste complète est trop longue


def read_query(jobs: dict, page, query: str, max_pages: int, size: int = 0) -> bool:
    """Ajoute à `jobs` (clé : identifiant ou adresse) les offres d'un mot-clé, page après page :
    `page(mot_clé, n)` donne celles de la page n (0, 1…). S'arrête sur une page vide, déjà lue
    pour ce mot-clé, ou de moins de `size` offres. Une page déjà vue avec un autre mot-clé
    n'arrête rien : la suivante peut apporter du nouveau. Vrai si la fin a été atteinte."""
    seen: set = set()
    for n in range(max_pages):
        try:
            rows = page(query, n)
        except FetchError as e:
            if n and e.status in (404, 410):         # page au-delà de la dernière
                return True
            raise
        found = {j.extra.get("id") or j.url: j for j in rows}
        if not found.keys() - seen:
            return True
        seen |= found.keys()
        for key, job in found.items():
            jobs.setdefault(key, job)
        if len(rows) < size:
            return True
    return False


def read_queries(page, queries: Optional[list[str]], max_pages: int, size: int = 0) -> list[Job]:
    """Cherche chaque mot-clé (sans mot-clé : la liste entière)."""
    jobs: dict[str, Job] = {}
    ended = [read_query(jobs, page, q, max_pages, size) for q in queries or [""]]
    return list(jobs.values()) if all(ended) else Partial(jobs.values())


def read_pages(page, queries: Optional[list[str]], max_pages: int) -> list[Job]:
    """Lit la liste complète. Au-delà de `max_pages`, il manquerait les offres les plus
    anciennes : chaque mot-clé est alors cherché sur le site, pour ne manquer que celles
    qui n'y répondent pas."""
    jobs: dict[str, Job] = {}
    if read_query(jobs, page, "", max_pages):
        return list(jobs.values())
    for query in queries or []:
        read_query(jobs, page, query, SEARCH_PAGES)
    return Partial(jobs.values())


_META_REFRESH = re.compile(r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]*content=["\']?\d+\s*;\s*url=([^"\'>]+)', re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_html(s: str | None, limit: int = 3000) -> str:
    """HTML → texte brut compact (pour la recherche de mots-clés)."""
    if not s:
        return ""
    text = _TAG_RE.sub(" ", html.unescape(s))
    return _WS_RE.sub(" ", html.unescape(text)).strip()[:limit]


def join_location(*parts) -> str:
    seen, out = set(), []
    for p in parts:
        p = (p or "").strip() if isinstance(p, str) else ""
        if p and p.casefold() not in seen:
            seen.add(p.casefold())
            out.append(p)
    return ", ".join(out)
