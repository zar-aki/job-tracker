"""Description complète d'UNE offre, lue seulement pour celles qui passent déjà le tri
gratuit (mots-clés, exclusions, lieu) : les listes des ATS n'en donnent qu'un extrait,
ou rien. Échec = texte vide, l'offre n'est jamais perdue pour autant."""
from __future__ import annotations

import json
import logging
import re

from collect.ats.base import FetchError, strip_html
from collect.ats.jsonld import JsonLd
from core.models import Job
from match.matcher import norm

LIMIT = 60000            # texte entier : une condition rédhibitoire est souvent tout en bas
_WORKDAY = re.compile(r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)(/job/[^?#]+)")
# Description dans le JSON embarqué d'une page rendue en JavaScript (Phenom…)
_EMBEDDED = re.compile(r'"(?:jobDescription|description)"\s*:\s*("(?:[^"\\]|\\.){300,}")')
# Phenom (/us/en/job/ID…) : la fiche est chargée en JavaScript, la page servie peut être l'accueil
_PHENOM = re.compile(r"(https://[^/]+)/([a-z]{2})/([a-z]{2})/job/([^/?#]+)")
_REFNUM = re.compile(r'"refNum"\s*:\s*"([\w-]+)"')
_NOISE = re.compile(r"<(script|style|nav|header|footer|svg)\b.*?</\1>", re.I | re.S)


def _from_page(text: str, url: str, title: str) -> str:
    """Données structurées de la page ; à défaut son texte, seulement s'il cite le titre
    (sinon c'est une page d'accueil ou d'erreur, qui fausserait le jugement)."""
    for job in JsonLd().extract(text, url):
        if job.description:
            return strip_html(job.description, LIMIT)
    found = []
    for raw in _EMBEDDED.findall(text):
        try:
            found.append(strip_html(json.loads(raw), LIMIT))
        except ValueError:
            continue
    if found and norm(title) in norm(text):
        return max(found, key=len)
    visible = strip_html(_NOISE.sub(" ", text), 10 * LIMIT)
    return visible[:LIMIT] if norm(title) in norm(visible) else ""


def _phenom(match, text: str, http) -> str:
    ref = _REFNUM.search(text)
    if not ref:
        return ""
    base, country, lang, job_id = match.groups()
    data = http.post_json(f"{base}/widgets", {
        "ddoKey": "jobDetail", "jobId": job_id, "jobSeqNo": "", "refNum": ref.group(1), "lang": f"{lang}_{country}",
        "country": country, "deviceType": "desktop", "pageName": "job", "siteType": "external"})
    job = data["jobDetail"]["data"]["job"]
    return strip_html(" ".join(str(job.get(k) or "") for k in ("description", "jobQualifications")), LIMIT)


def description(job: Job, http) -> str:
    try:
        m = _WORKDAY.match(job.url)
        if m:
            tenant, wd, site, path = m.groups()
            data = http.get_json(f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{path}")
            return strip_html(data["jobPostingInfo"]["jobDescription"], LIMIT)
        final_url, text = http.get_text(job.url)
        m = _PHENOM.match(job.url)
        return (m and _phenom(m, text, http)) or _from_page(text, final_url, job.title)
    except (FetchError, KeyError, TypeError, ValueError) as e:
        logging.info(f"Description illisible ({job.url}) : {e}")
        return ""
