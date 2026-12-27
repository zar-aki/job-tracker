"""Connecteurs ajoutés pour le banc d'essai, sur réponses simulées."""
import unittest

from collect import ats
from collect.ats.htmllist import extract as html_jobs
from collect.ats.identity import same_name
from collect.ats.sitemap import title_from_url
from tests.fakes import FakeHttp


class SmallAts(unittest.TestCase):
    def test_hibob(self):
        http = FakeHttp(json={"https://acme.careers.hibob.com/api/job-ad": {"jobAdDetails": [
            {"id": "u1", "title": "Machine Engineer", "site": "Ottawa", "country": "Canada"},
            {"id": "u2", "title": "Robotics Lead", "site": "Remote", "country": "Canada"}]}})
        b = ats.detect("https://acme.careers.hibob.com/", http)
        self.assertEqual((b.ats, b.params), ("hibob", {"token": "acme"}))
        jobs = ats.fetch_jobs(b, http)
        self.assertEqual([j.location for j in jobs], ["Ottawa, Canada", "Remote, Canada"])
        self.assertTrue(jobs[1].remote)
        self.assertEqual(jobs[0].url, "https://acme.careers.hibob.com/jobs/u1")

    def test_kula(self):
        api = "https://careers.kula.ai/api/internal/ats_job_posts?accountName=acme&page={}&type=ats_job_post.index&items=99"
        job = lambda i: {"id": i, "title": f"Engineer {i}", "launch_at": "2026-12-01T00:00:00Z",
                         "ats_job": {"offices": [{"location": "Vancouver, BC, Canada"}]}}
        http = FakeHttp(json={api.format(1): {"data": [job(1)], "meta": {"pages": 2}},
                              api.format(2): {"data": [job(2)], "meta": {"pages": 2}}})
        b = ats.detect("https://careers.kula.ai/acme?jobs=true", http)
        jobs = ats.fetch_jobs(b, http)
        self.assertEqual([j.title for j in jobs], ["Engineer 1", "Engineer 2"])
        self.assertEqual(jobs[0].location, "Vancouver, BC, Canada")
        self.assertEqual(jobs[0].posted, "2026-12-01")

    def test_njoyn(self):
        page = ("<tbody><tr HasMultipleLocations='0'><td><a href='xweb.asp?NTKN=c&amp;clid=21001&amp;Page=JobDetails"
                "&amp;Jobid=J1-1&amp;lang=1'>J1-1</a></td><td>Solution Architect</td><td>Architecture</td>"
                "<td>Montréal</td><td name='CountryCell'>Canada</td></tr></tbody>")
        http = FakeHttp(text={"https://clients.njoyn.com/corp/xweb/xweb.asp?CLID=21001&page=joblisting": page})
        b = ats.Board("njoyn", {"host": "clients", "clid": "21001"})
        [job] = ats.fetch_jobs(b, http)
        self.assertEqual((job.title, job.location), ("Solution Architect", "Montréal, Canada"))
        self.assertIn("Jobid=J1-1", job.url)


class Ibm(unittest.TestCase):
    def test_pages(self):
        def api(body):
            n = 0 if body["from"] >= 150 else min(100, 150 - body["from"])
            return {"hits": {"total": {"value": 150}, "hits": [
                {"_id": str(i), "_source": {"title": f"Consultant {i}", "url": f"https://careers.ibm.com/careers/JobDetail?jobId={i}",
                                            "field_keyword_19": "Paris, FR"}} for i in range(body["from"], body["from"] + n)]}}
        http = FakeHttp(post={"https://www-api.ibm.com/search/api/v2": api})
        b = ats.detect("https://www.ibm.com/careers", http)
        jobs = ats.fetch_jobs(b, http)
        self.assertEqual(len(jobs), 150)
        self.assertEqual(jobs[3].extra["id"], "3")


class HtmlList(unittest.TestCase):
    PAGE = "".join(f'<a href="/en/jobs/machine-engineer-{i}.html"><h4>Ops</h4><h3 class="job-card__title">'
                   f'Machine Engineer {i}</h3></a>' for i in range(6)) + '<a href="/en/news/x.html">News</a>'

    def test_extract(self):
        prefix, jobs = html_jobs(self.PAGE, "https://careers.acme.com/en/jobs.html")
        self.assertEqual(prefix, "/en/jobs")
        self.assertEqual(len(jobs), 6)
        self.assertEqual(jobs[0].title, "Machine Engineer 0")

    def test_needs_job_titles_and_count(self):
        menu = "".join(f'<a href="/en/jobs/{c}-areas">{c}</a>' for c in ("finance", "marketing", "sales", "legal", "people"))
        self.assertEqual(html_jobs(menu, "https://acme.com/")[1], [])
        self.assertEqual(html_jobs(self.PAGE[:300], "https://acme.com/")[1], [])


class SiblingCareers(unittest.TestCase):
    def test_blocked_site_uses_careers_subdomain(self):
        from collect.ats import FetchError
        gh = "https://boards-api.greenhouse.io/v1/boards/acmejobs/jobs"
        http = FakeHttp(text={"https://www.acme.com/careers": FetchError("HTTP 403", transient=False, status=403),
                              "https://careers.acme.com/": '<a href="https://boards.greenhouse.io/acmejobs">Jobs</a>'},
                        json={gh: {"jobs": [{"title": "Welder", "absolute_url": "https://x/1", "location": {"name": "Paris"}}]}})
        b = ats.detect("https://www.acme.com/careers", http, "Acme")
        self.assertEqual((b.ats, b.params["token"]), ("greenhouse", "acmejobs"))
        self.assertNotIn("https://jobs.acme.com/", [c for c in http.calls if "greenhouse" in c])


class NewConnectors(unittest.TestCase):
    def test_cornerstone_guest_token(self):
        import json as js
        home = ('<script>csod.context={"corp":"acme","cultureID":2,"cultureName":"en-GB",'
                '"endpoints":{"cloud":"https://uk.api.csod.com/","api":"/"},"token":"T0K"};</script>')
        seen = {}

        def search(body):
            seen.update(js.loads(body))
            return {"data": {"totalCount": 1, "requisitions": [{"requisitionId": 7, "displayJobTitle": "Technicien réseau",
                    "postingEffectiveDate": "24/12/2026", "locations": [{"city": "GRAY", "country": "FR"}]}]}}
        http = FakeHttp(text={"https://acme.csod.com/ux/ats/careersite/10/home?c=acme": home},
                        post={"https://uk.api.csod.com/rec-job-search/external/jobs": search})
        b = ats.detect("https://acme.csod.com/ux/ats/careersite/10/home", http)
        self.assertEqual((b.ats, b.params), ("cornerstone", {"corp": "acme", "site": "10"}))
        [job] = ats.fetch_jobs(b, http)
        self.assertEqual((job.title, job.location, job.posted), ("Technicien réseau", "GRAY, FR", "2026-12-24"))
        self.assertEqual(seen["careerSiteId"], 10)

    def test_rippling_widget(self):
        page = '<div id="rr-job-board" data-job-board-id="acme-en"></div><script src="https://static-assets.ripplingcdn.com/ats/embeds/job-board.v1.js"></script>'
        http = FakeHttp(text={"https://acme.com/careers": page},
                        json={"https://api.rippling.com/platform/api/ats/v1/board/acme-en/jobs": [
                            {"uuid": "u1", "name": "Nurse Practitioner", "url": "https://ats.rippling.com/acme-en/jobs/u1",
                             "workLocation": {"label": "Montreal"}}]})
        b = ats.detect("https://acme.com/careers", http)
        self.assertEqual((b.ats, b.params["token"]), ("rippling", "acme-en"))
        self.assertEqual(ats.fetch_jobs(b, http)[0].location, "Montreal")

    def test_breezy(self):
        http = FakeHttp(json={"https://acme-ltd.breezy.hr/json": [
            {"id": "a1", "friendly_id": "a1-welder", "name": "Welder", "url": "https://acme-ltd.breezy.hr/p/a1-welder",
             "published_date": "2026-12-01T16:45:16Z", "location": {"name": "Markham, ON", "is_remote": False}}]})
        b = ats.detect("https://acme-ltd.breezy.hr/", http)
        [job] = ats.fetch_jobs(b, http)
        self.assertEqual((b.ats, job.title, job.location, job.posted), ("breezy", "Welder", "Markham, ON", "2026-12-01"))

    def test_jobvite_table(self):
        page = ('<table class="jv-job-list"><tr><td class="jv-job-list-name"><a href="/acme/job/oA1">Machine Engineer</a></td>'
                '<td class="jv-job-list-location"> Remote<span>,</span> United States </td></tr></table>')
        http = FakeHttp(text={"https://jobs.jobvite.com/acme/jobs": page, "https://jobs.jobvite.com/acme/jobs?p=1": page})
        [job] = ats.fetch_jobs(ats.Board("jobvite", {"token": "acme"}), http)
        self.assertEqual((job.title, job.location, job.url), ("Machine Engineer", "Remote, United States",
                                                             "https://jobs.jobvite.com/acme/job/oA1"))

    def test_htmllist_numeric_ids_and_pages(self):
        page = lambda n: "".join(f'<a href="/offer/view/{n}{i:02d}">Conseiller Commercial H/F {n}{i}</a>' for i in range(6)) + \
            '<a href="/offer/page/2">2</a>'
        http = FakeHttp(text={"https://recrutement.acme.fr/offer": page(1), "https://recrutement.acme.fr/offer/page/2": page(2),
                              "https://recrutement.acme.fr/offer/page/3": page(2)})
        jobs = ats.fetch_jobs(ats.Board("htmllist", {"url": "https://recrutement.acme.fr/offer"}), http)
        self.assertEqual(len(jobs), 12)


class Locations(unittest.TestCase):
    def test_talentsoft_card(self):
        page = ('<div class="ts-offer-card"><h3><a class="ts-offer-card__title-link" href="/offre-de-emploi/emploi-soudeur-h-f_42.aspx">'
                'Soudeur H/F</a></h3><div class="ts-offer-card-content offerContent"><ul class="ts-offer-card-content__list ">'
                '<li>Réf. : 2026-42</li><li>CDI</li><li>Gard (30)</li><li>Chusclan</li><li>26/12/2026</li></ul></div></div>')
        http = FakeHttp(text={"https://emploi.acme.fr/offre-de-emploi/liste-toutes-offres.aspx?page=1": page,
                              "https://emploi.acme.fr/offre-de-emploi/liste-toutes-offres.aspx?page=2": ""})
        [job] = ats.fetch_jobs(ats.Board("talentsoft", {"base": "https://emploi.acme.fr"}), http)
        self.assertEqual(job.location, "Chusclan, Gard (30)")

    def test_htmllist_place(self):
        page = "".join(f'<a href="/en/jobs/machine-engineer-{i}.html"><h3 class="title">Machine Engineer {i}</h3>'
                       f'<span class="job-card__city">Lyon</span><span class="job-card__country">France</span></a>' for i in range(5))
        self.assertEqual(html_jobs(page, "https://acme.com/en/jobs.html")[1][0].location, "Lyon, France")


class Helpers(unittest.TestCase):
    def test_title_from_url(self):
        self.assertEqual(title_from_url("/jobs/senior-engineer-12345"), "Senior Engineer")
        self.assertEqual(title_from_url("/en/jobs/food-safety-director-19345-en-us.html"), "Food Safety Director")

    def test_same_name_country_suffix(self):
        self.assertTrue(same_name("DoorDash USA", "DoorDash"))
        self.assertFalse(same_name("Bank of America", "Bank"))

    def test_meta_refresh_and_waf(self):
        from collect.ats.base import _META_REFRESH
        m = _META_REFRESH.search('<META HTTP-EQUIV="Refresh" CONTENT="0; URL=https://acme.com/careers/">')
        self.assertEqual(m.group(1), "https://acme.com/careers/")


if __name__ == "__main__":
    unittest.main()
