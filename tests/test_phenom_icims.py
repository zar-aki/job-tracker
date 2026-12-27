"""Connecteurs Phenom et iCIMS (classique et Jibe), sur réponses simulées."""
import unittest

from collect import ats
from tests.fakes import FakeHttp

PHENOM_HOME = ('<html><link rel="preconnect" href="https://cdn.phenompeople.com"/>'
               '<script>phApp.ddo = {"siteConfig":{"refNum":"ACMEGLOBAL","locale":"en_ca"}};</script></html>')


def phenom_widgets(body):
    start, size = body["from"], body["size"]
    total = 130 if not body["keywords"] else 2
    n = max(0, min(size, total - start))
    jobs = [{"title": f"Machine Engineer {i}", "jobId": f"R{i}", "city": "Ottawa", "state": "Ontario",
             "country": "Canada", "postedDate": "2026-12-01T00:00:00.000+0000",
             "descriptionTeaser": "<p>CANDU</p>"} for i in range(start, start + n)]
    return {"refineSearch": {"totalHits": total, "data": {"jobs": jobs}}}


class Phenom(unittest.TestCase):
    def test_detect_and_paginate(self):
        http = FakeHttp(text={"https://jobs.acme.com": PHENOM_HOME},
                        post={"https://jobs.acme.com/widgets": phenom_widgets})
        b = ats.detect("https://jobs.acme.com", http)
        self.assertEqual(b.ats, "phenom")
        self.assertEqual(b.params, {"base": "https://jobs.acme.com", "refNum": "ACMEGLOBAL",
                                    "lang": "en", "country": "ca", "path": "/ca/en"})
        jobs = ats.fetch_jobs(b, http)
        self.assertEqual(len(jobs), 130)                      # 2 pages de 100
        self.assertEqual(jobs[0].url, "https://jobs.acme.com/ca/en/job/R0")
        self.assertEqual(jobs[0].location, "Ottawa, Ontario, Canada")
        self.assertEqual(jobs[0].posted, "2026-12-01")
        self.assertEqual(len(ats.fetch_jobs(b, http, ["software"])), 2)

    def test_refnum_read_from_search_page(self):
        search = '<script>phApp.ddo = {"refNum":"ACMEUS","locale":"en_us"}</script>'
        http = FakeHttp(text={"https://jobs.acme.com/us/en/search-results": search},
                        post={"https://jobs.acme.com/widgets": phenom_widgets})
        b = ats.Board("phenom", {"base": "https://jobs.acme.com", "lang": "en", "country": "us", "path": "/us/en"})
        self.assertEqual(len(ats.fetch_jobs(b, http)), 130)


ICIMS_PAGE = """
<div class="iCIMS_JobsTable">
 <div class="row">
  <a href="https://careers-acme.icims.com/jobs/1201/machine-engineer/job?in_iframe=1" class="iCIMS_Anchor"
     title="1201 - Machine Engineer"><h3>Machine Engineer</h3></a>
  <div class="col-xs-6 header left"><span class="sr-only field-label">Location</span>
   <span>CA-ON-Ottawa</span></div>
 </div>
 <div class="row">
  <a href="https://careers-acme.icims.com/jobs/1202/ingenieur-surete/job?in_iframe=1" class="iCIMS_Anchor"
     title="1202 - Ingénieur logiciel"><h3>Ingénieur logiciel</h3></a>
  <div><span class="sr-only field-label">Location</span> <span>FR-Paris</span></div>
 </div>
</div>"""


class IcimsClassic(unittest.TestCase):
    def test_detect_from_link_and_fetch(self):
        home = '<a href="https://careers-acme.icims.com/jobs/intro">Nos offres</a>'
        base = "https://careers-acme.icims.com/jobs/search?pr={}&in_iframe=1&schemaId=&o="
        http = FakeHttp(text={"https://acme.com/careers": home,
                              base.format(0): ICIMS_PAGE, base.format(1): ICIMS_PAGE})  # page 2 = doublons
        b = ats.detect("https://acme.com/careers", http)
        self.assertEqual((b.ats, b.params), ("icims", {"token": "careers-acme"}))
        jobs = ats.fetch_jobs(b, http)
        self.assertEqual([j.title for j in jobs], ["Machine Engineer", "Ingénieur logiciel"])
        self.assertEqual(jobs[0].url, "https://careers-acme.icims.com/jobs/1201/machine-engineer/job")
        self.assertEqual([j.location for j in jobs], ["CA-ON-Ottawa", "FR-Paris"])


class Jibe(unittest.TestCase):
    def test_detect_and_fetch(self):
        home = '<script src="https://assets.jibecdn.com/prod/acme/app.js"></script>'
        api = ("https://careers.acme.com/api/jobs?page={}&limit=100&sortBy=relevance"
               "&descending=false&internal=false")
        page = lambda p, n: {"totalCount": 150, "jobs": [
            {"data": {"title": f"Engineer {p}-{i}", "slug": f"{p}{i:03d}", "req_id": f"{p}{i:03d}",
                      "city": "Ottawa", "state": "ON", "country": "Canada",
                      "posted_date": "2026-11-30T10:00:00+0000"}} for i in range(n)]}
        http = FakeHttp(text={"https://careers.acme.com": home},
                        json={api.format(1): page(1, 100), api.format(2): page(2, 50)})
        b = ats.detect("https://careers.acme.com", http)
        self.assertEqual((b.ats, b.params), ("icims", {"jibe": "https://careers.acme.com"}))
        jobs = ats.fetch_jobs(b, http)
        self.assertEqual(len(jobs), 150)
        self.assertEqual(jobs[0].url, "https://careers.acme.com/jobs/1000")
        self.assertEqual(jobs[0].location, "Ottawa, ON, Canada")
        self.assertEqual(jobs[0].posted, "2026-11-30")


if __name__ == "__main__":
    unittest.main()
