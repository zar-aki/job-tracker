"""Types et utilitaires communs aux connecteurs ATS (Applicant Tracking Systems)."""
from __future__ import annotations

import html
import re
import threading
import time
from dataclasses import dataclass, field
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
        domain = ".".join(urlsplit(url).netloc.lower().split(".")[-2:])
        with cls._gates_lock:
            return cls._gates.setdefault(domain, {"lock": threading.Lock(), "last": 0.0})

    def _send(self, method: str, url: str, timeout: Optional[float] = None, **kw) -> requests.Response:
        timeout = TIMEOUT if timeout is None else timeout
        gap = kw.pop("gap", None)
        gate = self._gate(url)
        with gate["lock"]:
            domain = ".".join(urlsplit(url).netloc.lower().split(".")[-2:])
            interval = SLOW_DOMAINS.get(domain, MIN_INTERVAL) if gap is None else gap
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
        return r.status_code, b"".join(chunks).decode(r.encoding or "utf-8", errors="replace")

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
                text = r.text
                # Pare-feu anti-robot qui répond 200/202 avec un défi : traité comme
                # un refus (403). On ne tente pas de le résoudre.
                if r.headers.get("x-amzn-waf-action") == "challenge" or (
                        len(text) < 5000 and "_Incapsula_Resource" in text):
                    raise FetchError("HTTP 403 (défi anti-robot)", transient=False, status=403)
                # Redirection par <meta http-equiv="refresh"> sur une page vide
                m = _META_REFRESH.search(text) if len(text) < 3000 else None
                if not m:
                    return r.url, text
                url = urljoin(r.url, m.group(1).strip("'\" "))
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
        return r.url, b"".join(chunks).decode(r.encoding or "utf-8", errors="replace")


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
