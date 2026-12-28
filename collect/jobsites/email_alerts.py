"""Alertes e-mail LinkedIn et Indeed : lecture de la boîte (IMAP) et extraction des offres.

Tu crées tes alertes sur les deux sites (mots-clés, lieu, fréquence) ; ils
t'écrivent, le bot lit ces messages. Rien n'est demandé à LinkedIn ni à Indeed :
les adresses des offres sont reconstruites à partir de leur identifiant.

La boîte est ouverte en LECTURE SEULE (aucun message marqué lu, déplacé ou
supprimé) et seuls les messages des expéditeurs `collect.email_alerts.senders`
sont téléchargés. Pas d'état à conserver : on relit les `lookback_days` derniers
jours à chaque run, la déduplication (core/seen_jobs.py) écarte le déjà-vu.

Aucun des deux sites ne documente le format de ses alertes : l'extraction repose
sur les liens vers les offres (stables) et le texte qui les entoure, dans la
version HTML et la version texte, et garde pour chaque offre la plus complète.
Vérifier un message réel (« Télécharger l'original » dans Gmail) :

    python3 -m collect.jobsites.email_alerts alerte.eml"""
from __future__ import annotations

import base64
import binascii
import email
import email.policy
import hashlib
import imaplib
import json
import logging
import os
import re
import ssl
import zlib
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from typing import Iterable, Iterator, Optional
from urllib.parse import parse_qs, urlsplit

from dotenv import load_dotenv

from core import ROOT
from core.models import Job

from . import SITES, SiteResult, is_remote

load_dotenv(os.path.join(ROOT, ".env"))

IMAP_TIMEOUT = 30
MAX_MESSAGE_BYTES = 3_000_000
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_DOMAINS = {"linkedin": "linkedin.com", "indeed": "indeed.com"}


# ─── Liens vers les offres ────────────────────────────────────────────────────

def _on(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def job_link(site: str, href: str) -> Optional[tuple[str, str]]:
    """(identifiant, adresse propre) si `href` mène à une offre du site, sinon None.
    L'adresse est reconstruite : les liens des e-mails contiennent des jetons
    personnels (otpToken, midToken…) à ne pas recopier."""
    try:
        u = urlsplit(href.strip())
        host = (u.hostname or "").lower()
    except ValueError:
        return None
    if u.scheme not in ("http", "https"):
        return None
    if site == "linkedin":
        m = re.search(r"/jobs/view/(?:[^/?#]*?-)?(\d{6,})(?=[/?#]|$)", u.path)
        if m and _on(host, "linkedin.com"):
            return m.group(1), f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
        return None
    if not _on(host, "indeed.com"):
        return None
    if host == "cts.indeed.com":
        for target in _decode_cts(u.path):
            link = job_link(site, target) if "//cts.indeed.com" not in target else None
            if link:
                return link
        return None
    q = parse_qs(u.query)
    for key in ("jk", "vjk"):
        jk = (q.get(key) or [""])[0].lower()
        if re.fullmatch(r"[0-9a-f]{16}", jk):
            return jk, f"https://{host}/viewjob?jk={jk}"
    if u.path.startswith("/pagead/") and q.get("ad"):
        # annonce sponsorisée : pas d'identifiant d'offre, seul le lien d'origine y mène
        key = "ad-" + hashlib.sha1(q["ad"][0].encode()).hexdigest()[:16]
        return key, href.strip().replace("(", "%28").replace(")", "%29")
    return None


def _decode_cts(path: str) -> Iterator[str]:
    """Adresses contenues dans un lien de suivi Indeed (`cts.indeed.com/v3/…` :
    JSON compressé puis encodé en base64) — décodé sur place, sans le visiter."""
    for part in path.split("/"):
        if not part.startswith("H4sI"):      # en-tête gzip en base64
            continue
        try:
            raw = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
            text = zlib.decompressobj(31).decompress(raw, 65536).decode("utf-8", "replace")
        except (binascii.Error, zlib.error, ValueError):
            continue
        try:
            text = "\n".join(_strings(json.loads(text)))
        except ValueError:
            pass
        yield from re.findall(r"https?://[^\s\"'<>\\]+", text)


def _strings(node) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


# ─── Texte autour des liens ───────────────────────────────────────────────────

_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]")
# Lignes d'habillage d'une fiche : boutons, badges, notes, ancienneté…
_NOISE = re.compile(r"""^(?:
    (?:voir|view|see|consulter|afficher)\b.{0,60}
  | (?:postuler|candidatez)\b.{0,40} | apply(?:\ (?:now|with|on|to)\b.{0,40})?
  | candidature\ (?:simplifiée|facile|rapide) | (?:easy|easily|quick)\ apply
  | save(?:\ (?:this\ )?job)? | (?:enregistrer|sauvegarder)(?:\ .{0,20})?
  | new | nouveau | nouvelle(?:\ offre)? | promoted | promue? | sponsored | sponsorisée?
  | urgent | recrutement\ urgent | urgently\ hiring | hiring\ multiple\ candidates
  | .{0,40}(?:actively\ (?:recruiting|hiring)|recrute\ activement|recrutement\ actif).{0,20}
  | be\ an\ early\ applicant | soyez\ parmi\ les\ premi.{0,60}
  | \d+\+?\ (?:\w+\ )?(?:connections?|relations?|alumni|anciens?|applicants?|candidat\w*)\b.{0,60}
  | \d(?:[.,]\d)?\s*(?:★|⭐|/\s*5|étoiles?|stars?)?
  | employeur\ réactif | responsive\ employer | often\ replies.{0,40} | répond\ (?:souvent|généralement).{0,40}
  | just\ posted | (?:posted|publiée?|active)\ .{0,40}(?:ago|jours?|today|aujourd.hui|hier|yesterday)
  | il\ y\ a\ .{1,20} | \d+\+?\ (?:minutes?|hours?|days?|weeks?|months?)\ ago | today | aujourd.hui | hier | yesterday
  | [\W_]+
)\s*:?$""", re.I | re.X)
_SALARY = re.compile(r"[€$£]|\b(?:per|par|an?)\ (?:year|hour|month|an|mois|heure|jour|day)\b", re.I)
_PLACE = re.compile(r"\((?:\d{2,3}|2[AB])\)|,\s*[A-Z]{2}\b|\b\d{5}\b", )


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", _INVISIBLE.sub("", s)).strip()


def _placelike(s: str) -> bool:
    return bool(_PLACE.search(s) or is_remote(s))


def _fields(site: str, lines: list[str]) -> tuple[str, str, str]:
    """Lignes d'une fiche (habillage retiré) → (titre, entreprise, lieu)."""
    if not lines or len(lines[0]) > 200:
        return "", "", ""
    title, rest = lines[0], lines[1:]
    if not rest:
        return title, "", ""
    first = rest[0]
    # ligne suivante : un lieu, sauf si c'est un salaire ou une phrase (extrait d'annonce)
    after = rest[1] if len(rest) > 1 else ""
    if _SALARY.search(after) or len(after) > 90 or after.endswith((".", "…", "!")):
        after = ""
    if " · " in first:                                        # « Acme · Paris, France »
        company, location = first.split(" · ", 1)
    elif site == "indeed" and " - " in first and (_placelike(first.rsplit(" - ", 1)[1]) or not after):
        company, location = first.rsplit(" - ", 1)            # « Acme - Paris (75) »
    else:
        company, location = first, after
    return title, company.strip()[:120], location.strip()


class _Chunks(HTMLParser):
    """HTML → suite de (texte d'un bloc, lien qui l'entoure). L'ouverture d'un
    lien est signalée par un texte vide : un logo cliquable n'a pas de texte."""
    _BLOCKS = {"br", "p", "div", "td", "th", "tr", "table", "tbody", "li", "ul", "ol", "hr", "section",
               "article", "h1", "h2", "h3", "h4", "h5", "h6"}
    _HIDDEN = {"style", "script", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[tuple[str, Optional[str]]] = []
        self._buf: list[str] = []
        self._href: Optional[str] = None
        self._hidden = 0

    def _flush(self):
        text = _clean("".join(self._buf))
        self._buf = []
        if text:
            self.out.append((text, self._href))

    def handle_starttag(self, tag, attrs):
        if tag in self._HIDDEN:
            self._hidden += 1
        elif tag == "a":
            self._flush()
            self._href = dict(attrs).get("href") or None
            if self._href:
                self.out.append(("", self._href))
        elif tag in self._BLOCKS:
            self._flush()

    def handle_endtag(self, tag):
        if tag in self._HIDDEN:
            self._hidden = max(0, self._hidden - 1)
        elif tag == "a":
            self._flush()
            self._href = None
        elif tag in self._BLOCKS:
            self._flush()

    def handle_data(self, data):
        if not self._hidden:
            self._buf.append(data)

    def close(self):
        super().close()
        self._flush()


Cards = dict[str, tuple[str, list[str]]]      # identifiant → (adresse, lignes de la fiche)


def _cards_from_html(site: str, html_text: str) -> Cards:
    """Une fiche = du premier lien vers une offre jusqu'au premier lien vers une autre."""
    parser = _Chunks()
    parser.feed(html_text)
    parser.close()
    cards: Cards = {}
    current = None
    for text, href in parser.out:
        link = job_link(site, href) if href else None
        if link:
            current = link[0]
            cards.setdefault(current, (link[1], []))
        elif href and not re.search(r"/(?:company|cmp)/", href):
            if current and len(cards[current][1]) >= 3:
                current = None                 # fiche complète puis autre lien : pied de message
            continue                           # « Se désabonner », « Enregistrer »… : pas une donnée
        if current and text and not _NOISE.match(text) and text not in cards[current][1]:
            cards[current][1].append(text)
    return cards


def _cards_from_text(site: str, text: str) -> Cards:
    """Version texte : le lien vient APRÈS la fiche, dans le même paragraphe
    (titre / entreprise / lieu / « View job: https://… »)."""
    cards: Cards = {}
    para: list[str] = []
    previous: list[str] = []
    for raw in text.splitlines():
        line = _clean(raw)
        m = re.search(r"https?://\S+", line)
        link = job_link(site, m.group().rstrip(">)]")) if m else None
        if link:
            lines = [x for x in para if not _NOISE.match(x)] or [x for x in previous if not _NOISE.match(x)]
            cards.setdefault(link[0], (link[1], lines))
            para, previous = [], []
        elif m:
            para, previous = [], []            # lien d'en-tête (« gérer mes alertes »)
        elif not line or re.fullmatch(r"[-=_*•·\s]{3,}", line):
            if para:
                para, previous = [], para
        else:
            para.append(line)
    return cards


def _body(msg: EmailMessage, subtype: str) -> str:
    part = msg.get_body(preferencelist=(subtype,))
    if part is None:
        return ""
    try:
        return part.get_content()
    except (LookupError, ValueError):          # jeu de caractères inconnu ou mal déclaré
        return (part.get_payload(decode=True) or b"").decode("utf-8", "replace")


def parse_message(site: str, msg: EmailMessage) -> list[Job]:
    """Offres d'un message d'alerte. Les deux versions (HTML, texte) sont lues ;
    pour chaque offre, on garde la fiche la plus complète."""
    from_text, from_html = (_cards_from_text(site, _body(msg, "plain")), _cards_from_html(site, _body(msg, "html")))
    versions = (from_text, from_html) if site == "linkedin" else (from_html, from_text)
    try:
        received = parsedate_to_datetime(msg["Date"]).date().isoformat()
    except (TypeError, ValueError):
        received = None
    jobs = []
    for key in dict.fromkeys(k for cards in versions for k in cards):
        found = [(cards[key][0], _fields(site, cards[key][1])) for cards in versions if key in cards]
        url, (title, company, location) = max(found, key=lambda f: sum(map(bool, f[1])))   # à égalité : la 1re
        if title:
            jobs.append(Job(title=title, url=url, company=company, location=location, posted=received,
                            remote=is_remote(location), extra={"id": key}))
    return jobs


# ─── Boîte aux lettres ────────────────────────────────────────────────────────

def credentials() -> Optional[tuple[str, str]]:
    user, password = os.getenv("MAIL_USER"), os.getenv("MAIL_APP_PASSWORD")
    return (user, password) if user and password else None


def _senders(cfg: dict, sites: Iterable[str] = SITES) -> dict[str, list[str]]:
    """Expéditeurs lus, pour les seuls `sites` demandés."""
    return {site: [s.casefold() for s in ([v] if isinstance(v, str) else v or [])]
            for site, v in cfg["senders"].items() if site in SITES and site in sites}


def site_of_sender(address: str, senders: dict[str, list[str]]) -> Optional[str]:
    """Une entrée avec « @ » est une adresse exacte, sinon un domaine."""
    address = address.casefold()
    domain = address.rpartition("@")[2]
    for site, entries in senders.items():
        if any(address == e if "@" in e else _on(domain, e) for e in entries):
            return site
    return None


def _criteria(since: date, domains: list[str]) -> list[str]:
    """`SINCE 20-Dec-2026 OR FROM a OR FROM b FROM c` (IMAP : OR ne prend que deux termes)."""
    terms: list[str] = []
    for i, d in enumerate(domains):
        terms += (["OR"] if i < len(domains) - 1 else []) + ["FROM", '"%s"' % d.replace('"', "")]
    return ["SINCE", f"{since.day:02d}-{_MONTHS[since.month - 1]}-{since.year}"] + terms


def _fetch(im: imaplib.IMAP4, ids: list[bytes], what: str) -> dict[bytes, bytes]:
    if not ids:
        return {}
    typ, data = im.fetch(b",".join(ids).decode(), f"({what})")
    if typ != "OK":
        raise imaplib.IMAP4.error(f"FETCH refusé ({typ})")
    return {item[0].split()[0]: item[1] for item in data or [] if isinstance(item, tuple)}


def _parse(raw: bytes) -> EmailMessage:
    return email.message_from_bytes(raw, policy=email.policy.default)


def _sender(msg: EmailMessage) -> str:
    return parseaddr(str(msg["From"] or ""))[1].casefold()


def read_mailbox(cfg: dict, sites: Iterable[str] = SITES,
                 today: Optional[date] = None) -> tuple[list[tuple[str, EmailMessage]], set[str]]:
    """Messages d'alerte récents des `sites` [(site, message)], et les autres
    expéditeurs de ces sites rencontrés (aide au réglage de `senders`)."""
    user, password = credentials()
    host = cfg["imap_host"]
    if "gmail" in host:
        password = password.replace(" ", "")   # Google affiche le mot de passe par blocs de 4
    senders = _senders(cfg, sites)
    own = [_DOMAINS[s] for s in senders]
    domains = list(dict.fromkeys(own
                                 + [e.rpartition("@")[2] for entries in senders.values() for e in entries]))
    since = (today or date.today()) - timedelta(days=cfg["lookback_days"])
    with imaplib.IMAP4_SSL(host, cfg["imap_port"], ssl_context=ssl.create_default_context(),
                           timeout=IMAP_TIMEOUT) as im:
        im.login(user, password)
        typ, data = im.select('"%s"' % cfg["folder"].replace('"', ""), readonly=True)
        if typ != "OK":
            raise imaplib.IMAP4.error(f"dossier « {cfg['folder']} » introuvable")
        typ, data = im.search(None, *_criteria(since, domains))
        if typ != "OK":
            raise imaplib.IMAP4.error(f"SEARCH refusé ({typ})")
        ids = (data[0] or b"").split()
        kept, others = {}, set()
        for num, raw in _fetch(im, ids, "BODY.PEEK[HEADER.FIELDS (FROM)]").items():
            address = _sender(_parse(raw))
            site = site_of_sender(address, senders)
            if site:
                kept[num] = site
            elif any(_on(address.rpartition("@")[2], d) for d in own):
                others.add(address)
        recent = sorted(kept, key=int, reverse=True)[: cfg["max_messages"]]
        out = []
        for num in recent:                     # un par un : mémoire bornée
            raw = _fetch(im, [num], f"BODY.PEEK[]<0.{MAX_MESSAGE_BYTES}>").get(num)
            if raw:
                out.append((kept[num], _parse(raw)))
        return out, others


def collect(cfg: dict, sites: Iterable[str] = SITES) -> list[SiteResult]:
    """Offres des alertes reçues, une entrée par site demandé. `cfg` = section
    `collect.email_alerts` ; à n'appeler que si `credentials()` est renseigné."""
    sites = list(_senders(cfg, sites))
    try:
        messages, others = read_mailbox(cfg, sites)
    except (imaplib.IMAP4.error, OSError, UnicodeError) as e:
        reason = str(e.args[0].decode("utf-8", "replace") if e.args and isinstance(e.args[0], bytes) else e)
        logging.warning(f"Alertes e-mail illisibles : {reason}")
        return [SiteResult(s, error=f"boîte e-mail : {reason[:120]}") for s in sites]
    results = []
    for site in sites:
        mine = [m for s, m in messages if s == site]
        jobs: dict[str, Job] = {}
        for m in mine:                         # du plus récent au plus ancien
            for j in parse_message(site, m):
                jobs.setdefault(j.url, j)
        res = SiteResult(site, list(jobs.values()), trust_location=cfg["trust_location"])
        seen = sorted(a for a in others if _on(a.rpartition("@")[2], _DOMAINS[site]))
        if not mine:
            res.note = f"aucune alerte reçue depuis {cfg['lookback_days']} j"
            if seen:
                logging.info(f"{SITES[site]} : aucune alerte, mais des messages de {', '.join(seen)} — si l'un "
                             f"d'eux envoie tes alertes, ajoute-le à collect.email_alerts.senders.{site}")
        elif not jobs:
            res.error = f"{len(mine)} alerte(s) reçue(s), aucune offre lisible (format changé ?)"
        logging.info(f"{SITES[site]} : {len(mine)} alerte(s) e-mail, {len(jobs)} offre(s)")
        results.append(res)
    return results


def _main(paths: list[str]) -> int:
    from core.config import DEFAULTS
    senders = _senders(DEFAULTS["collect"]["email_alerts"])
    for path in paths:
        with open(path, "rb") as f:
            msg = _parse(f.read())
        address = _sender(msg)
        site = site_of_sender(address, senders)
        print(f"{path} — expéditeur {address or '?'}" + ("" if site else " (absent de `senders`)"))
        # message transféré ou expéditeur inconnu : site deviné d'après les liens
        found = {s: parse_message(s, msg) for s in ([site] if site else SITES)}
        for s, jobs in found.items():
            print(f"  {SITES[s]} : {len(jobs)} offre(s)")
            for j in jobs:
                print(f"    • {j.title} — {j.company or '?'} — {j.location or '?'}\n      {j.url}")
    return 0


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        sys.exit("Usage : python3 -m collect.jobsites.email_alerts alerte.eml [autre.eml…]")
    sys.exit(_main(sys.argv[1:]))
