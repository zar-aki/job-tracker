"""Sites d'emploi : alertes e-mail LinkedIn / Indeed, connecteur Indeed, déduplication.

Les messages d'alerte sont SYNTHÉTIQUES (aucun des deux sites ne documente leur
format) ; la réponse du connecteur Indeed reprend le format réel relevé le 27/12/2026."""
import base64
import csv
import gzip
import imaplib
import json
import os
import subprocess
import tempfile
import unittest
from datetime import date
from email.message import EmailMessage
from unittest import mock

from collect.jobsites import SiteResult, email_alerts, indeed_connector, site_of
from core import claude_query, seen_jobs
from core.config import ConfigError, build
from core.models import Job
from core.seen_jobs import SeenJobs
from match import filter_jobs
from pipeline import service
from telegram_bot import commands
from telegram_bot.notify import format_digest

PROFILE = {"profile": {"keywords": ["data engineer"], "exclude_keywords": ["stage"]},
           "location": {"countries": ["France"], "cities": ["Paris", "Lyon"], "remote_ok": True}}


def config(linkedin=True, indeed=True, connector=False):
    return build({**PROFILE, "collect": {"jobsites": {"linkedin": linkedin, "indeed": indeed},
                                         "indeed_connector": {"enabled": connector}}})


CFG = config()
TOKENS = "?trackingId=abc%3D%3D&refId=x&midToken=AQE&otpToken=SECRET"
MAIL_ENV = {"MAIL_USER": "moi@example.com", "MAIL_APP_PASSWORD": "abcd efgh"}


def li(n):
    return f"https://www.linkedin.com/comm/jobs/view/{n}/{TOKENS}"


def cts(target):
    data = base64.urlsafe_b64encode(gzip.compress(json.dumps({"u": {"url": target}}).encode())).decode().rstrip("=")
    return f"https://cts.indeed.com/v3/{data}/signature"


def mail(sender, text=None, html=None, day="Sat, 26 Dec 2026 08:00:00 +0000"):
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = sender, "alerte", day
    m.set_content(text or "version texte vide")
    if html:
        m.add_alternative(html, subtype="html")
    return email_alerts._parse(m.as_bytes())


LINKEDIN_TEXT = f"""Votre alerte Emploi pour data engineer à Paris
2 nouveaux emplois correspondent à vos préférences.

Data Engineer (H/F)
Acme Énergie
Paris, Île-de-France, France
Voir le poste : {li(4012345678)}

---------------------------------------------------------

Senior Data Engineer
Globex
Boulogne-Billancourt, Île-de-France, France (À distance)
Cette entreprise recrute activement
Voir le poste : {li(4012345679)}

---------------------------------------------------------

Voir tous les emplois : https://www.linkedin.com/comm/jobs/search?keywords=data%20engineer&otpToken=SECRET
Se désabonner : https://www.linkedin.com/comm/psettings/email-unsubscribe?x=1
"""

LINKEDIN_HTML = f"""<html><head><style>.a{{color:red}}</style><title>x</title></head><body>
<p>Votre alerte Emploi</p>
<table><tr><td><a href="{li(4012345678)}"><img alt="Acme Énergie" src="l.png"></a></td>
<td><a href="{li(4012345678)}"><b>Data</b> Engineer (H/F)</a><p>Acme Énergie&nbsp;·&nbsp;Paris, Île-de-France, France</p>
<p>Recrutement actif</p><a href="{li(4012345678)}">Voir le poste</a></td></tr>
<tr><td><a href="{li(4012345680)}"><div>Analytics Engineer</div><div>Initech</div><div>Lyon, France</div></a></td></tr></table>
<a href="https://www.linkedin.com/comm/jobs/search?x=1">Voir tous les emplois</a><p>© LinkedIn Ireland</p>
<a href="https://www.linkedin.com/comm/unsub">Se désabonner</a></body></html>"""

INDEED_HTML = f"""<body><p>3 nouvelles offres data engineer à Paris</p>
<table><tr><td><a href="{cts('https://fr.indeed.com/rc/clk/dl?jk=0123456789abcdef&from=ja&alid=perso')}">Data Engineer H/F</a>
<div>Octo-Test</div><div>3,9 ★</div><div>Paris 2e (75)</div><div>50 000 € par an</div><div>Il y a 2 jours</div></td></tr>
<tr><td><a href="https://fr.indeed.com/viewjob?jk=fedcba9876543210&tk=perso">Data Engineer Senior</a>
<div>Hooli - Télétravail</div><div>Vous concevez des pipelines de données.</div></td></tr>
<tr><td><a href="https://fr.indeed.com/pagead/clk/dl?mo=r&ad=-6NYlb(fk)N0&tk=1">Data Engineer Cloud</a>
<div>Umbrella - France</div><div>Puteaux (92)</div></td></tr></table>
<a href="{cts('https://fr.indeed.com/alert/unsubscribe?id=1')}">Se désabonner</a><p>Indeed Ireland Operations</p></body>"""

INDEED_REPLY = json.dumps({"result": """**Job Title:** Data Engineer (H/F)
            **Job Id:** JOBSEARCH_1
            **Company:** Octo-Test
            **Location:** Paris 2e (75)
            **Posted on:** December 20, 2026
            **Job Type:** Permanent
            **Compensation:** N/A
            **View Job URL:** https://to.indeed.com/aaaa1111
            \n\n**Job Title:** CDI –Data Engineer – H/F
            **Job Id:** JOBSEARCH_2
            **Company:** Vieux Groupe
            **Location:** Télétravail
            **Posted on:** July 30, 2026
            **Job Type:** N/A
            **Compensation:** N/A
            **View Job URL:** https://to.indeed.com/aaaa2222
            """})


def triples(jobs):
    return [(j.title, j.company, j.location, j.url) for j in jobs]


class Links(unittest.TestCase):
    def test_linkedin(self):
        clean = ("4012345678", "https://www.linkedin.com/jobs/view/4012345678/")
        self.assertEqual(email_alerts.job_link("linkedin", li(4012345678)), clean)       # jetons retirés
        self.assertEqual(email_alerts.job_link("linkedin", "https://fr.linkedin.com/jobs/view/data-engineer-h-f-at-acme-4012345678?x=1"), clean)
        for other in ("https://www.linkedin.com/comm/jobs/search?currentJobId=4012345678",
                      "https://linkedin.com.evil.example/jobs/view/4012345678/", "mailto:x@linkedin.com", "http://[",
                      "https://evil.example/www.linkedin.com/jobs/view/4012345678/"):
            self.assertIsNone(email_alerts.job_link("linkedin", other), other)

    def test_indeed(self):
        clean = ("0123456789abcdef", "https://fr.indeed.com/viewjob?jk=0123456789abcdef")
        direct = "https://fr.indeed.com/rc/clk/dl?jk=0123456789abcdef&alid=perso"
        self.assertEqual(email_alerts.job_link("indeed", direct), clean)
        self.assertEqual(email_alerts.job_link("indeed", cts(direct)), clean)            # suivi décodé sur place
        for other in (cts("https://fr.indeed.com/alert/unsubscribe"), "https://cts.indeed.com/v3/H4sIcorrompu",
                      cts("https://evil.example/?jk=0123456789abcdef"), "https://fr.indeed.com/jobs?q=data",
                      cts(cts(direct)), "https://notindeed.com/viewjob?jk=0123456789abcdef"):
            self.assertIsNone(email_alerts.job_link("indeed", other), other)

    def test_site_of(self):
        self.assertEqual(site_of("https://www.linkedin.com/company/acme/jobs"), "linkedin")
        self.assertEqual(site_of("https://lnkd.in/abc"), "linkedin")
        self.assertEqual(site_of("https://fr.indeed.com/cmp/Acme/jobs"), "indeed")
        for page in ("https://careers.linkedin.com/", "https://acme.com/linkedin.com", "https://notindeed.com/x", "x"):
            self.assertIsNone(site_of(page), page)


class ParseAlerts(unittest.TestCase):
    ACME = ("Data Engineer (H/F)", "Acme Énergie", "Paris, Île-de-France, France", "https://www.linkedin.com/jobs/view/4012345678/")

    def test_linkedin_text(self):
        jobs = email_alerts.parse_message("linkedin", mail("jobalerts-noreply@linkedin.com", LINKEDIN_TEXT))
        self.assertEqual(triples(jobs), [
            self.ACME,
            ("Senior Data Engineer", "Globex", "Boulogne-Billancourt, Île-de-France, France (À distance)",
             "https://www.linkedin.com/jobs/view/4012345679/")])
        self.assertEqual([j.remote for j in jobs], [None, True])
        self.assertEqual(jobs[0].posted, "2026-12-26")

    def test_linkedin_html_and_merge(self):
        only_html = email_alerts.parse_message("linkedin", mail("x@linkedin.com", None, LINKEDIN_HTML))
        self.assertEqual(triples(only_html), [
            self.ACME, ("Analytics Engineer", "Initech", "Lyon, France", "https://www.linkedin.com/jobs/view/4012345680/")])
        both = email_alerts.parse_message("linkedin", mail("x@linkedin.com", LINKEDIN_TEXT, LINKEDIN_HTML))
        self.assertEqual([j.extra["id"] for j in both], ["4012345678", "4012345679", "4012345680"])

    def test_indeed_html(self):
        jobs = email_alerts.parse_message("indeed", mail("alert@indeed.com", None, INDEED_HTML))
        self.assertEqual(triples(jobs)[:2], [
            ("Data Engineer H/F", "Octo-Test", "Paris 2e (75)", "https://fr.indeed.com/viewjob?jk=0123456789abcdef"),
            ("Data Engineer Senior", "Hooli", "Télétravail", "https://fr.indeed.com/viewjob?jk=fedcba9876543210")])
        self.assertEqual(triples(jobs)[2][:3], ("Data Engineer Cloud", "Umbrella - France", "Puteaux (92)"))
        self.assertNotIn("(", jobs[2].url)                   # parenthèses : casseraient le lien Markdown
        self.assertEqual(len(jobs), 3)

    def test_no_personal_token_kept(self):
        jobs = email_alerts.parse_message("linkedin", mail("x@linkedin.com", LINKEDIN_TEXT, LINKEDIN_HTML))
        self.assertNotIn("SECRET", repr(jobs))

    def test_unrelated_message(self):
        self.assertEqual(email_alerts.parse_message("linkedin", mail("x@linkedin.com", "Bonjour\nhttps://www.linkedin.com/feed")), [])


class FakeImap:
    """Boîte simulée : {numéro: message brut}."""
    messages: dict = {}
    log: list = []
    login_error = None

    def __init__(self, host, port, ssl_context=None, timeout=None):
        assert ssl_context.verify_mode, "certificat du serveur non vérifié"
        self.log.append(("connect", host))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def login(self, user, password):
        self.log.append(("login", password))
        if self.login_error:
            raise imaplib.IMAP4.error(self.login_error)

    def select(self, folder, readonly=False):
        self.log.append(("select", folder, readonly))
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        self.log.append(("search", " ".join(criteria)))
        return "OK", [b" ".join(self.messages)]

    def fetch(self, ids, what):
        self.log.append(("fetch", ids, what))
        return "OK", [x for i in ids.encode().split(b",") for x in ((i + b" (BODY[] {9}", self.messages[i]), b")")]


class Mailbox(unittest.TestCase):
    def setUp(self):
        FakeImap.log, FakeImap.login_error = [], None
        FakeImap.messages = {
            b"1": mail("LinkedIn <jobalerts-noreply@linkedin.com>", LINKEDIN_TEXT).as_bytes(),
            b"2": mail("Paul via LinkedIn <messages-noreply@linkedin.com>", LINKEDIN_TEXT).as_bytes(),
            b"3": mail("Indeed <donotreply@jobalert.indeed.com>", None, INDEED_HTML).as_bytes(),
        }
        for p in (mock.patch("imaplib.IMAP4_SSL", FakeImap), mock.patch.dict(os.environ, MAIL_ENV)):
            p.start()
            self.addCleanup(p.stop)
        self.cfg = CFG["collect"]["email_alerts"]

    def test_collect(self):
        res = {r.site: r for r in email_alerts.collect(self.cfg)}
        self.assertEqual((len(res["linkedin"].jobs), len(res["indeed"].jobs)), (2, 3))
        self.assertIn(("login", "abcdefgh"), FakeImap.log)                 # espaces du mot de passe Google
        self.assertIn(("select", '"INBOX"', True), FakeImap.log)           # lecture seule
        bodies = [e[1] for e in FakeImap.log if e[0] == "fetch" and "HEADER" not in e[2]]
        self.assertEqual(sorted(bodies), ["1", "3"])                       # message privé n°2 jamais téléchargé
        self.assertTrue(all("PEEK" in e[2] for e in FakeImap.log if e[0] == "fetch"))

    def test_criteria(self):
        self.assertEqual(" ".join(email_alerts._criteria(date(2026, 12, 5), ["a.com", "b.com", "c.com"])),
                         'SINCE 05-Dec-2026 OR FROM "a.com" OR FROM "b.com" FROM "c.com"')

    def test_failures_are_reported(self):
        FakeImap.login_error = b"[AUTHENTICATIONFAILED] Invalid credentials"
        res = email_alerts.collect(self.cfg)
        self.assertEqual([r.site for r in res], ["linkedin", "indeed"])
        self.assertIn("Invalid credentials", res[0].error)

    def test_empty_and_unreadable(self):
        FakeImap.messages = {b"1": mail("jobalerts-noreply@linkedin.com", "format inconnu").as_bytes()}
        li_res, in_res = email_alerts.collect(self.cfg)
        self.assertIn("aucune offre lisible", li_res.error)
        self.assertIsNone(in_res.error)
        self.assertIn("aucune alerte", in_res.note)

    def test_each_site_is_optional(self):
        def run(**kw):
            FakeImap.log = []
            sites = [o.site for o in service.check_jobsites(config(**kw))]
            asked = next((e[1] for e in FakeImap.log if e[0] == "search"), "")
            bodies = sorted(e[1] for e in FakeImap.log if e[0] == "fetch" and "HEADER" not in e[2])
            return sites, "linkedin.com" in asked, "indeed.com" in asked, bodies
        self.assertEqual(run(linkedin=True, indeed=True), (["linkedin", "indeed"], True, True, ["1", "3"]))
        self.assertEqual(run(linkedin=True, indeed=False), (["linkedin"], True, False, ["1"]))
        self.assertEqual(run(linkedin=False, indeed=True), (["indeed"], False, True, ["3"]))
        self.assertEqual(run(linkedin=False, indeed=False), ([], False, False, []))
        self.assertEqual(FakeImap.log, [])                                 # tout désactivé : boîte jamais ouverte
        self.assertEqual(service.check_jobsites(build(PROFILE)), [])       # défaut : désactivé

    def test_enabled_without_credentials_is_reported(self):
        with mock.patch.dict(os.environ, {"MAIL_APP_PASSWORD": ""}):
            linkedin, indeed = service.check_jobsites(CFG)
            self.assertIn("MAIL_USER", linkedin.errors[0])
            self.assertNotIn("connector", linkedin.errors[0])
            self.assertIn("indeed_connector", indeed.errors[0])
            self.assertIsNone(service.jobsite_problem("indeed", config(connector=True)))   # connecteur seul : suffisant
        self.assertEqual(FakeImap.log, [])


class IndeedConnector(unittest.TestCase):
    def test_parse(self):
        a, b = indeed_connector.parse(INDEED_REPLY)
        self.assertEqual((a.title, a.company, a.location, a.posted, a.url),
                         ("Data Engineer (H/F)", "Octo-Test", "Paris 2e (75)", "2026-12-20", "https://to.indeed.com/aaaa1111"))
        self.assertEqual((a.extra, b.extra, b.remote), ({"type": "Permanent"}, {}, True))
        self.assertEqual(indeed_connector.parse('{"result":"No job results found. Please try expanding your search criteria."}'), [])
        self.assertIsNone(indeed_connector.parse("<html>maintenance</html>"))

    def test_searches(self):
        calls, err = indeed_connector.searches(CFG)
        self.assertIsNone(err)
        self.assertEqual([(c["location"], c["country_code"]) for c in calls], [("Paris", "FR"), ("Lyon", "FR"), ("remote", "FR")])

    def test_searches_rotate_over_days(self):
        cfg = build({**PROFILE, "profile": {"keywords": ["a", "b", "c"]}, "collect": {"indeed_connector": {"max_searches": 4}}})
        seen = set()
        for d in range(3):
            calls, _ = indeed_connector.searches(cfg, date(2026, 1, 1 + d))
            self.assertEqual(len(calls), 4)
            seen |= {(c["search"], c["location"]) for c in calls}
        self.assertEqual(len(seen), 9)

    def test_countries_are_never_guessed(self):
        two = build({**PROFILE, "location": {"countries": ["France", "Canada"], "cities": ["Paris"]}})
        self.assertIn("pays par lieu", indeed_connector.searches(two)[1])
        two["collect"]["indeed_connector"]["locations"] = [{"where": "Paris", "country": "FR"}, {"where": "Toronto, ON", "country": "Canada"}]
        self.assertEqual(indeed_connector.places(two), ([("Paris", "FR"), ("Toronto, ON", "CA")], None))
        two["collect"]["indeed_connector"]["locations"] = ["Paris"]
        self.assertIn("Paris", indeed_connector.places(two)[1])

    def _collect(self, run):
        with mock.patch("core.claude_query.call_tool", return_value=run), \
                mock.patch("collect.jobsites.indeed_connector.date") as today:
            today.today.return_value, today.fromisoformat = date(2026, 12, 27), date.fromisoformat
            return indeed_connector.collect(CFG)

    def test_collect_drops_old_and_repeated(self):
        paris, lyon = indeed_connector.searches(CFG)[0][:2]
        again = INDEED_REPLY.replace("aaaa1111", "zzzz9999")              # même offre, autre lien
        res = self._collect(claude_query.ToolRun([(paris, INDEED_REPLY), (lyon, again)], {}, 0.002, None))
        self.assertEqual([j.url for j in res.jobs], ["https://to.indeed.com/aaaa1111"])
        self.assertEqual((res.error, res.cost_usd), (None, 0.002))

    def test_collect_ignores_unrequested_search(self):
        other = {"search": "autre", "location": "Paris", "country_code": "FR"}
        self.assertEqual(self._collect(claude_query.ToolRun([(other, INDEED_REPLY)], {}, 0, None)).jobs, [])

    def test_collect_errors(self):
        run = claude_query.ToolRun
        self.assertIn("claude mcp login", self._collect(run([], {"indeed": "needs-auth"}, 0, None)).error)
        self.assertIn("aucune recherche", self._collect(run([], {"claude.ai Indeed": "connected"}, 0, None)).error)
        self.assertEqual(self._collect(run([], {}, 0, "IA : délai dépassé")).error, "IA : délai dépassé")
        paris = indeed_connector.searches(CFG)[0][0]
        self.assertIn("illisible", self._collect(run([(paris, "???")], {}, 0, None)).error)


class CallTool(unittest.TestCase):
    """Lecture du flux `claude -p --output-format stream-json`."""
    TOOL = "mcp__indeed__search_jobs"
    ARGS = {"search": "x", "location": "Paris", "country_code": "FR"}

    def tearDown(self):
        claude_query.start_run()

    def stream(self, *events):
        return "\n".join(["Warning: bruit"] + [json.dumps(e) for e in events])

    def use(self, name, i="1"):
        return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": self.ARGS}]}}

    def result(self, text, i="1", **kw):
        return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": [{"type": "text", "text": text}], **kw}]}}

    INIT = {"type": "system", "subtype": "init", "mcp_servers": [{"name": "indeed", "status": "connected"}]}
    END = {"type": "result", "is_error": False, "result": "ok", "total_cost_usd": 0.002, "modelUsage": {"m-1": {"costUSD": 0.002}}}

    def call(self, **run):
        with mock.patch("subprocess.run", **run) as p:
            return claude_query.call_tool([self.TOOL], [self.ARGS], CFG["ai"], 0.1, "Indeed"), p

    def test_raw_results_and_cost(self):
        out = self.stream(self.INIT, self.use("ToolSearch", "0"), self.result("bruit", "0"), self.use(self.TOOL),
                          self.result("réponse brute"), self.END)
        res, run = self.call(return_value=mock.Mock(stdout=out))
        self.assertEqual(res, ([(self.ARGS, "réponse brute")], {"indeed": "connected"}, 0.002, None))
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--tools") + 1], "ToolSearch")     # ni Bash ni accès aux fichiers
        self.assertEqual(claude_query.run_usage()["spent"], 0.002)

    def test_tool_error_and_truncated_stream(self):
        res, _ = self.call(return_value=mock.Mock(stdout=self.stream(self.INIT, self.use(self.TOOL), self.result("quota", is_error=True), self.END)))
        self.assertEqual((res.results, res.error), ([], "search_jobs : quota"))
        res, _ = self.call(return_value=mock.Mock(stdout=self.stream(self.INIT)))
        self.assertIn("interrompue", res.error)

    def test_timeout_keeps_partial_results(self):
        partial = self.stream(self.INIT, self.use(self.TOOL), self.result("r")).encode()
        res, _ = self.call(side_effect=subprocess.TimeoutExpired("claude", 5, output=partial))
        self.assertEqual((len(res.results), res.error), (1, "IA : délai dépassé"))

    def test_run_budget_applies(self):
        claude_query.start_run(0.01)
        res, run = self.call(return_value=None)
        run.assert_not_called()
        self.assertIn("plafond", res.error)


class Dedupe(unittest.TestCase):
    TODAY = date(2026, 12, 27)

    def row(self, **kw):
        return {"date_found": "2026-12-20", "source": "Acme", "title": "Data Engineer (H/F)", "company": "Acme SAS",
                "location": "Paris, France", "url": "https://acme.com/1", **kw}

    def seen(self, *rows):
        return SeenJobs(rows or [self.row()], self.TODAY)

    def test_same_offer_from_jobsite(self):
        job = lambda title="Data Engineer", company="ACME", location="Paris 2e (75)": Job(title, "https://to.indeed.com/z", company, location)
        self.assertTrue(self.seen().known(job()))
        self.assertTrue(self.seen().known(job(title="Data Engineer - F/H", company="Acme France", location="")))
        self.assertFalse(self.seen().known(job(location="Lyon (69)")))
        self.assertFalse(self.seen().known(job(company="Globex")))
        self.assertFalse(self.seen().known(job(company="")))
        self.assertFalse(self.seen().known(job(title="Senior Data Engineer")))

    def career(self, n, **kw):
        return Job(**{"title": "Data Engineer", "url": f"https://acme.com/{n}", "company": "Acme",
                      "location": "Paris, France", "source": "Acme", **kw})

    def test_career_page_offer_whose_link_changed(self):
        online = {"https://acme.com/2"}                          # l'ancien lien (1) a disparu
        self.assertTrue(self.seen().known(self.career(2), online))
        self.assertFalse(self.seen().known(self.career(2, location="Lyon"), online))
        self.assertFalse(self.seen().known(self.career(2, title="Data Analyst"), online))

    def test_two_positions_online_together_are_distinct(self):
        self.assertFalse(self.seen().known(self.career(2), {"https://acme.com/1", "https://acme.com/2"}))

    def test_one_vanished_link_accounts_for_one_new_link(self):
        seen, online = self.seen(), {"https://acme.com/2", "https://acme.com/3"}
        self.assertEqual([seen.known(self.career(n), online) for n in (2, 3)], [True, False])
        self.assertEqual([r["url"] for r in seen.rows], ["https://acme.com/2"])

    def test_seen_on_a_jobsite_first(self):
        row = self.row(source="LinkedIn", url="https://linkedin.com/9")
        seen, online = self.seen(row), {"https://acme.com/1", "https://acme.com/2"}
        self.assertEqual([seen.known(self.career(n), online) for n in (1, 2)], [True, False])      # deux postes, un seul déjà vu
        self.assertTrue(seen.known(Job("Data Engineer", "https://linkedin.com/9b", "Acme", "Paris")))

    def test_identical_offer_after_an_absence_is_a_new_position(self):
        def known(gone, days=7, **kw):
            seen = SeenJobs([self.row(last_online="2026-12-10", gone_since=gone, **kw)], self.TODAY, days)
            return seen.known(self.career(2), {"https://acme.com/2"})
        self.assertTrue(known(""))                               # en ligne à la lecture précédente : lien changé
        self.assertTrue(known("2026-12-21"))                     # 6 jours
        self.assertFalse(known("2026-12-20"))                    # 7 jours
        self.assertTrue(known("2026-12-20", days=10))
        self.assertTrue(known("2026-12-11", days=None))
        self.assertTrue(known("", date_found="2026-03-01"))      # en ligne depuis des mois : lien changé
        seen = SeenJobs([self.row(last_online="2026-12-10", gone_since="2026-12-11")], self.TODAY)
        self.assertTrue(seen.known(Job("Data Engineer", "https://linkedin.com/9", "Acme", "Paris")))     # alerte en retard

    def test_track(self):
        seen = self.seen(self.row(), self.row(url="https://acme.com/2", gone_since="2026-12-20"),
                         self.row(url="https://acme.com/3"), self.row(url="https://globex.com/1", source="Globex", company="Globex"),
                         self.row(url="https://linkedin.com/1", source="LinkedIn"), self.row(url="https://acme.com/4", gone_since="2026-12-01"))
        seen.track("Acme", {"https://acme.com/1"}, False)        # liste partielle : aucun retrait prouvé
        self.assertEqual([r.get("gone_since", "") for r in seen.rows], ["", "2026-12-20", "", "", "", "2026-12-01"])
        seen.track("Acme", {"https://acme.com/1", "https://acme.com/2"}, True)
        self.assertEqual([(r.get("last_online", ""), r.get("gone_since", "")) for r in seen.rows],
                         [("2026-12-27", ""), ("2026-12-27", ""), ("", "2026-12-27"), ("", ""), ("", ""), ("", "2026-12-01")])

    def test_subsidiary_named_by_only_one_reading(self):
        old = self.row(source="Kering", company="Kering")
        gucci = self.career(2, source="Kering", company="Gucci")
        self.assertTrue(self.seen(old).known(gucci, {gucci.url}))
        self.assertFalse(self.seen(self.row(source="Kering", company="Balenciaga")).known(gucci, {gucci.url}))

    def test_moved_links_and_new_offers_are_saved(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(seen_jobs, "CSV_PATH", os.path.join(d, "seen.csv")):
            with open(seen_jobs.CSV_PATH, "w") as f:             # colonne ajoutée par l'utilisateur : gardée
                f.write("date_found,source,title,company,location,url,note\n"
                        f"{date.today()},Acme,Data Engineer,Acme,\"Paris, France\",https://acme.com/1,postulé\n")
            seen = seen_jobs.load_seen()
            self.assertTrue(seen.known(self.career(2), {"https://acme.com/2"}))
            seen.add(self.career(5, title="Data Analyst"))
            seen.save()
            with open(seen_jobs.CSV_PATH, newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([(r["url"], r["note"]) for r in rows], [("https://acme.com/2", "postulé"), ("https://acme.com/5", "")])
            seen = seen_jobs.load_seen()                         # nuit suivante : un vrai second poste
            self.assertFalse(seen.known(self.career(3), {"https://acme.com/2", "https://acme.com/3"}))

    def test_republished_after_a_while(self):
        self.assertTrue(self.seen(self.row(date_found="2026-10-28")).known(self.career(2), {"https://acme.com/2"}))
        old = self.seen(self.row(date_found="2026-09-01"))       # jamais revue depuis plus de 60 jours
        self.assertFalse(old.known(Job("Data Engineer", "u", "Acme", "Paris")))
        self.assertFalse(old.known(self.career(2), {"https://acme.com/2"}))
        self.assertTrue(old.known(Job("x", "https://acme.com/1")))                             # même adresse : toujours


class Orchestration(unittest.TestCase):
    def test_channels_merged_and_filtered(self):
        cfg = config(connector=True)
        by_mail = [SiteResult("linkedin", [Job("Data Engineer", "l1", "Acme", "Puteaux, France"), Job("Stage Data Engineer", "l2", "Acme", "Paris")]),
                   SiteResult("indeed", note="aucune alerte reçue depuis 7 j")]
        by_api = SiteResult("indeed", [Job("Cloud Data Engineer", "i1", "Globex", "Lyon (69)")], error="1 réponse(s) illisible(s)", cost_usd=0.01)
        with mock.patch.dict(os.environ, MAIL_ENV), \
                mock.patch("collect.jobsites.email_alerts.collect",
                           side_effect=lambda c, sites: [r for r in by_mail if r.site in sites]), \
                mock.patch("collect.jobsites.indeed_connector.collect", return_value=by_api) as api:
            linkedin, indeed = service.check_jobsites(cfg)
            self.assertEqual([j.url for j in linkedin.relevant], ["l1"])            # zone de l'alerte acceptée, exclusion appliquée
            self.assertEqual((indeed.total, indeed.relevant[0].source, indeed.cost_usd), (1, "Indeed", 0.01))
            self.assertEqual([o.site for o in service.check_jobsites(cfg, only="linkedin")], ["linkedin"])
            self.assertEqual(api.call_count, 1)
            service.check_jobsites(cfg, allow_ai=False)
            self.assertEqual(api.call_count, 1)                                     # --no-ai : pas de connecteur
            service.check_jobsites(config(indeed=False, connector=True))
            self.assertEqual(api.call_count, 1)                                     # Indeed désactivé : idem
        msg = format_digest(linkedin.relevant + indeed.relevant, 2, [], None, [linkedin, indeed])
        self.assertIn("· via LinkedIn", msg)
        self.assertIn("📬 Indeed : 1 offre(s), 1 pertinente(s)", msg)

    def test_trust_location(self):
        job = Job("Data Engineer", "u", location="Puteaux (92)")
        self.assertEqual(filter_jobs([job], CFG), [])
        self.assertEqual(filter_jobs([job], CFG, trust_location=True), [job])

    def test_jobsite_pages_are_never_fetched(self):
        http = mock.Mock()
        reply = commands.handle_message("https://www.linkedin.com/company/acme/jobs/", CFG, http)
        self.assertIn("alertes e-mail", reply)
        res = service.evaluate({"name": "Acme", "url": "https://fr.indeed.com/cmp/Acme/jobs"}, CFG, http).result
        self.assertEqual(res.status, "unsupported")
        self.assertEqual(http.mock_calls, [])

    def test_check_command(self):
        with mock.patch.dict(os.environ, {"MAIL_USER": "", "MAIL_APP_PASSWORD": ""}):
            self.assertIn("rien à lire", commands.handle_message("/check LinkedIn", CFG, None))
            self.assertIn("désactivé", commands.handle_message("/check indeed", config(indeed=False), None))

    def test_config_checked(self):
        with self.assertRaises(ConfigError):
            build({"collect": {"email_alerts": {"foldr": "x"}}})
        with self.assertRaises(ConfigError):
            build({"collect": {"jobsites": {"linkedin": "oui"}}})
        cfg = build({"collect": {"email_alerts": {"senders": {"indeed": ["indeed.com"]}}}})
        self.assertEqual(cfg["collect"]["email_alerts"]["senders"]["indeed"], ["indeed.com"])
        self.assertIn("jobalerts-noreply@linkedin.com", cfg["collect"]["email_alerts"]["senders"]["linkedin"])


if __name__ == "__main__":
    unittest.main()
