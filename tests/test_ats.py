import unittest
from unittest import mock

from collect import ats
from collect.ats import Board, FetchError
from collect.ats.registry import PROVIDERS
from tests.fakes import FakeHttp


class DetectUrl(unittest.TestCase):
    def d(self, url):
        b = ats.detect(url, FakeHttp())  # aucune requête réseau attendue
        return (b.ats, b.params) if b else None

    def test_known_patterns(self):
        self.assertEqual(self.d("https://boards.greenhouse.io/acme/jobs/1"), ("greenhouse", {"token": "acme"}))
        self.assertEqual(self.d("https://job-boards.greenhouse.io/acme"), ("greenhouse", {"token": "acme"}))
        self.assertEqual(self.d("https://boards.greenhouse.io/embed/job_board?for=acme"), ("greenhouse", {"token": "acme"}))
        self.assertEqual(self.d("https://jobs.lever.co/acme/abc-123"), ("lever", {"token": "acme", "eu": False}))
        self.assertEqual(self.d("https://jobs.eu.lever.co/acme"), ("lever", {"token": "acme", "eu": True}))
        self.assertEqual(self.d("https://jobs.ashbyhq.com/acme"), ("ashby", {"token": "acme"}))
        self.assertEqual(self.d("https://apply.workable.com/acme/"), ("workable", {"token": "acme"}))
        self.assertEqual(self.d("https://careers.smartrecruiters.com/Acme"), ("smartrecruiters", {"token": "Acme"}))
        self.assertEqual(self.d("https://acme.recruitee.com/o/eng"), ("recruitee", {"token": "acme"}))
        self.assertEqual(self.d("https://acme.bamboohr.com/careers"), ("bamboohr", {"token": "acme"}))
        self.assertEqual(self.d("https://acme.jobs.personio.de/"), ("personio", {"token": "acme", "tld": "de"}))
        self.assertEqual(self.d("https://acme.teamtailor.com/jobs"), ("teamtailor", {"token": "acme"}))

    def test_workday(self):
        self.assertEqual(
            self.d("https://acme.wd3.myworkdayjobs.com/en-US/Careers/details/x_R1"),
            ("workday", {"tenant": "acme", "wd": "wd3", "site": "Careers", "locale": "en-US"}))
        self.assertEqual(
            self.d("https://acme.wd1.myworkdayjobs.com/External"),
            ("workday", {"tenant": "acme", "wd": "wd1", "site": "External"}))

    def test_embedded_in_custom_domain(self):
        html = ('<html><iframe src="https://boards.greenhouse.io/embed/job_board?for=acme"></iframe>'
                '<a href="https://jobs.lever.co/other">x</a></html>')
        http = FakeHttp(text={"https://careers.acme.com": html})
        b = ats.detect("https://careers.acme.com", http)
        self.assertEqual((b.ats, b.params), ("greenhouse", {"token": "acme"}))

    def test_most_frequent_wins(self):
        html = "jobs.lever.co/a jobs.lever.co/a boards.greenhouse.io/b"
        b = ats.detect("https://x.com/c", FakeHttp(text={"https://x.com/c": html}))
        self.assertEqual(b.ats, "lever")

    def test_redirect_to_ats(self):
        http = FakeHttp(text={"https://x.com/c": ("https://acme.wd5.myworkdayjobs.com/Site", "<html/>")})
        self.assertEqual(ats.detect("https://x.com/c", http).ats, "workday")

    def test_jsonld_and_none(self):
        ld = '<script type="application/ld+json">{"@type":"JobPosting","title":"T"}</script>'
        http = FakeHttp(text={"https://x.com/a": ld, "https://x.com/b": "<html>rien</html>"})
        self.assertEqual(ats.detect("https://x.com/a", http).ats, "jsonld")
        self.assertIsNone(ats.detect("https://x.com/b", http))

    def test_follows_listing_link(self):
        landing = ('<a href="/about">About</a><a href="/careers/search">View all jobs</a>'
                   '<a href="https://other.com/jobs">x</a><a href="/careers/team.png">img</a>')
        listing = '<iframe src="https://boards.greenhouse.io/embed/job_board?for=acme"></iframe>'
        http = FakeHttp(text={"https://acme.com/careers": landing,
                              "https://acme.com/careers/search": listing})
        b = ats.detect("https://acme.com/careers", http)
        self.assertEqual((b.ats, b.params), ("greenhouse", {"token": "acme"}))
        self.assertNotIn("https://other.com/jobs", http.calls)

    def test_listing_links_ranking(self):
        from collect.ats.registry import listing_links
        html = ('<a href="/jobs/123456/">Engineer</a>'            # fiche d'offre : exclue
                '<a href="/jobs/7168043-account-executive">AE</a>'  # idem (Teamtailor)
                '<a href="/positions">Positions</a>'               # chemin évocateur
                '<a href="/x">Voir toutes les offres</a>'          # texte explicite → en tête
                '<a href="mailto:a@b.c">jobs</a><a href="#top">Jobs</a>')
        self.assertEqual(listing_links(html, "https://acme.com/careers"),
                         ["https://acme.com/x", "https://acme.com/positions"])

    def test_teamtailor_custom_domain(self):
        rss = ('<rss><channel><item><title>A</title><link>https://career.acme.com/jobs/1-a</link></item>'
               '<item><title>B</title><link>https://career.acme.com/jobs/2-b</link></item></channel></rss>')
        http = FakeHttp(text={
            "https://career.acme.com/": '<script src="https://assets-aws.teamtailor-cdn.com/a.js"></script>',
            "https://career.acme.com/jobs.rss": rss})
        b = ats.detect("https://career.acme.com/", http)
        self.assertEqual((b.ats, b.params), ("teamtailor", {"base": "https://career.acme.com"}))
        self.assertEqual([j.title for j in ats.fetch_jobs(b, http)], ["A", "B"])

    def test_single_jsonld_on_followed_page_ignored(self):
        one = '<script type="application/ld+json">{"@type":"JobPosting","title":"Solo"}</script>'
        http = FakeHttp(text={"https://acme.com/careers": '<a href="/jobs">View all jobs</a>',
                              "https://acme.com/jobs": one})
        self.assertIsNone(ats.detect("https://acme.com/careers", http))

    def test_headless_greenhouse_probe(self):
        gh = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
        jobs = {"jobs": [{"id": 7789554, "title": "Legal Counsel", "absolute_url": "u"}]}
        http = FakeHttp(json={gh: jobs},
                        text={"https://careers.acme.com/": '<a href="/positions/7789554/">Legal Counsel</a>'})
        b = ats.detect("https://careers.acme.com/", http, "Acme")
        self.assertEqual((b.ats, b.params), ("greenhouse", {"token": "acme"}))

    def test_probe_rejects_homonym(self):
        # même identifiant, mais aucune de ses offres sur la page → autre entreprise
        gh = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
        http = FakeHttp(json={gh: {"jobs": [{"id": 111111, "title": "Barista at the shop", "absolute_url": "u"}]}},
                        text={"https://acme.com/careers": "<p>Join us</p>"})
        self.assertIsNone(ats.detect("https://acme.com/careers", http, "Acme"))

    def test_token_candidates(self):
        from collect.ats.registry import token_candidates
        self.assertEqual(token_candidates("https://careers.airbnb.com/", "Airbnb"), ["airbnb"])
        self.assertEqual(token_candidates("https://www.example.com/jobs", "Scale AI"), ["example", "scaleai", "scale-ai", "scale"])

    def test_unreachable_page_raises(self):
        with self.assertRaises(FetchError):
            ats.detect("https://x.com/zz", FakeHttp())


class Fetch(unittest.TestCase):
    def fetch(self, ats_name, params, http):
        return ats.fetch_jobs(Board(ats_name, params), http, ["machine"])

    def test_greenhouse(self):
        http = FakeHttp(json={"https://boards-api.greenhouse.io/v1/boards/acme/jobs": {"jobs": [
            {"title": "Engineer", "absolute_url": "https://g/1", "location": {"name": "Ottawa, ON"},
             "updated_at": "2026-01-02T10:00:00-05:00", "content": "&lt;p&gt;Machine learning&lt;/p&gt;"}]}})
        [j] = self.fetch("greenhouse", {"token": "acme"}, http)
        self.assertEqual((j.title, j.url, j.location, j.posted), ("Engineer", "https://g/1", "Ottawa, ON", "2026-01-02"))
        self.assertIn("Machine learning", j.description)

    def test_lever(self):
        http = FakeHttp(json={"https://api.lever.co/v0/postings/acme": [
            {"text": "Analyst", "hostedUrl": "https://l/1", "createdAt": 1767225600000,
             "categories": {"location": "Ottawa", "allLocations": ["Ottawa", "Remote"]},
             "descriptionPlain": "desc", "workplaceType": "hybrid"}]})
        [j] = self.fetch("lever", {"token": "acme", "eu": False}, http)
        self.assertEqual((j.title, j.location, j.posted), ("Analyst", "Ottawa, Remote", "2026-01-01"))

    def test_ashby_skips_unlisted(self):
        http = FakeHttp(json={"https://api.ashbyhq.com/posting-api/job-board/acme": {"jobs": [
            {"title": "A", "jobUrl": "https://a/1", "location": "Ottawa", "isRemote": False,
             "publishedAt": "2026-02-03T00:00:00Z", "descriptionPlain": "x"},
            {"title": "Hidden", "jobUrl": "https://a/2", "isListed": False}]}})
        jobs = self.fetch("ashby", {"token": "acme"}, http)
        self.assertEqual([j.title for j in jobs], ["A"])

    def test_successfactors_json_reads_every_keyword(self):
        """Le total d'un mot-clé ne doit pas arrêter la lecture du suivant ; adresse et lieu
        arrivent avec du code HTML (CN, Nutrien, Bombardier)."""
        found = {"engineer": range(20), "data": range(20, 35)}

        def answer(method, url, json=None, headers=None):
            ids = list(found[json["keywords"]])
            part = ids[json["pageNumber"] * 10:(json["pageNumber"] + 1) * 10]
            return mock.Mock(json=lambda: {"totalJobs": len(ids), "jobSearchResult": [
                {"response": {"id": i, "unifiedStandardTitle": f"Job {i}", "unifiedUrlTitle": "R&amp;D",
                              "jobLocationShort": ["Montréal, QC, CAN<br/>"]}} for i in part]})
        http = FakeHttp()
        http._request = answer
        jobs = PROVIDERS["successfactors"]._json("https://jobs.acme.com", "", http, ["engineer", "data"])
        self.assertEqual([j.extra["id"] for j in jobs], [str(i) for i in range(35)])
        self.assertEqual((jobs[0].url, jobs[0].location),
                         ("https://jobs.acme.com/job/R&D/0-en_US", "Montréal, QC, CAN"))

    def test_hybrid_is_not_remote(self):
        """Un poste hybride à Vancouver n'est pas ouvert à toute la France, même si l'API le dit « remote »."""
        rows = [{"title": t, "jobUrl": f"https://a/{t}", "location": "Vancouver", "isRemote": True, "workplaceType": t}
                for t in ("Hybrid", "Remote", None)]
        http = FakeHttp(json={"https://api.ashbyhq.com/posting-api/job-board/acme": {"jobs": rows}})
        self.assertEqual([j.remote for j in self.fetch("ashby", {"token": "acme"}, http)], [False, True, True])
        item = "<item><title>{0}</title><link>https://acme.teamtailor.com/jobs/{0}</link><remoteStatus>{0}</remoteStatus></item>"
        http = FakeHttp(text={"https://acme.teamtailor.com/jobs.rss":
                              f"<rss><channel>{item.format('hybrid')}{item.format('fully')}</channel></rss>"})
        self.assertEqual([bool(j.remote) for j in self.fetch("teamtailor", {"token": "acme"}, http)], [False, True])

    def test_workable_pagination(self):
        url = "https://apply.workable.com/api/v3/accounts/acme/jobs"
        pages = {None: {"results": [{"title": "W1", "shortcode": "AAA", "location": {"city": "Ottawa", "country": "Canada"}}],
                        "nextPage": "p2"},
                 "p2": {"results": [{"title": "W2", "shortcode": "BBB", "location": {}}]}}
        http = FakeHttp(post={url: lambda body: pages[body.get("token")]})
        jobs = self.fetch("workable", {"token": "acme"}, http)
        self.assertEqual([(j.title, j.url) for j in jobs],
                         [("W1", "https://apply.workable.com/acme/j/AAA/"), ("W2", "https://apply.workable.com/acme/j/BBB/")])
        self.assertEqual(jobs[0].location, "Ottawa, Canada")

    def test_smartrecruiters_pagination(self):
        base = "https://api.smartrecruiters.com/v1/companies/acme/postings"
        items = [{"id": str(i), "name": f"J{i}", "location": {"city": "Ottawa", "country": "ca"}} for i in range(3)]
        http = FakeHttp(json={base: {"content": items, "totalFound": 3}})
        jobs = self.fetch("smartrecruiters", {"token": "acme"}, http)
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[0].url, "https://jobs.smartrecruiters.com/acme/0")
        self.assertEqual(jobs[0].location, "Ottawa, CA")

    def test_recruitee_bamboohr(self):
        http = FakeHttp(json={
            "https://acme.recruitee.com/api/offers/": {"offers": [
                {"title": "R", "careers_url": "https://acme.recruitee.com/o/r", "location": "Ottawa", "status": "published"},
                {"title": "Draft", "careers_url": "x", "status": "draft"}]},
            "https://acme.bamboohr.com/careers/list": {"result": [
                {"id": "7", "jobOpeningName": "B", "location": {"city": "Ottawa", "state": "ON"}}]}})
        self.assertEqual([j.title for j in self.fetch("recruitee", {"token": "acme"}, http)], ["R"])
        [b] = self.fetch("bamboohr", {"token": "acme"}, http)
        self.assertEqual((b.url, b.location), ("https://acme.bamboohr.com/careers/7", "Ottawa, ON"))

    def test_personio_teamtailor_xml(self):
        personio = ('<workzag-jobs><position><id>9</id><name>P</name><office>Ottawa</office>'
                    '<createdAt>2026-03-04T00:00:00+00:00</createdAt>'
                    '<jobDescriptions><jobDescription><value>&lt;b&gt;machine&lt;/b&gt;</value></jobDescription></jobDescriptions>'
                    '</position></workzag-jobs>')
        tt = ('<rss xmlns:tt="https://teamtailor.com/locations"><channel><item><title>T</title>'
              '<link>https://acme.teamtailor.com/jobs/1</link><description>d</description>'
              '<tt:locations><tt:location><tt:city>Ottawa</tt:city></tt:location></tt:locations>'
              '</item></channel></rss>')
        http = FakeHttp(text={"https://acme.jobs.personio.de/xml": personio,
                              "https://acme.teamtailor.com/jobs.rss": tt})
        [p] = self.fetch("personio", {"token": "acme", "tld": "de"}, http)
        self.assertEqual((p.title, p.url, p.location, p.posted), ("P", "https://acme.jobs.personio.de/job/9", "Ottawa", "2026-03-04"))
        self.assertIn("machine", p.description)
        [t] = self.fetch("teamtailor", {"token": "acme"}, http)
        self.assertEqual((t.title, t.location), ("T", "Ottawa"))

    def test_workday_per_keyword_dedup(self):
        api = "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Careers/jobs"
        def handler(body):
            post = {"id": "/job/Ottawa/Engineer_R1", "title": "Engineer", "locationsText": "Ottawa"}
            return {"total": 1, "jobPostings": [{"externalPath": post["id"], "title": post["title"],
                                                 "locationsText": post["locationsText"], "postedOn": "Posted Today"}]}
        http = FakeHttp(post={api: handler})
        jobs = ats.fetch_jobs(Board("workday", {"tenant": "acme", "wd": "wd3", "site": "Careers", "locale": "en-US"}),
                              http, ["machine", "analytics"])
        self.assertEqual(len(jobs), 1)   # même offre renvoyée par 2 mots-clés → dédupliquée
        self.assertEqual(jobs[0].url, "https://acme.wd3.myworkdayjobs.com/en-US/Careers/job/Ottawa/Engineer_R1")
        self.assertEqual(http.calls.count(api), 2)

    def test_workday_total_only_on_first_page(self):
        api = "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Careers/jobs"
        def handler(body):   # comportement réel : `total` = 45 en page 1, 0 ensuite
            o = body["offset"]
            n = max(0, min(20, 45 - o))
            return {"total": 45 if o == 0 else 0,
                    "jobPostings": [{"externalPath": f"/job/x/J{o + i}", "title": "t"} for i in range(n)]}
        http = FakeHttp(post={api: handler})
        jobs = ats.fetch_jobs(Board("workday", {"tenant": "acme", "wd": "wd3", "site": "Careers"}), http)
        self.assertEqual(len(jobs), 45)

    def test_successfactors_detect_and_parse(self):
        row = ('<tr class="data-row"><td class="colTitle"><span class="jobTitle hidden-phone">'
               '<a href="/job/Ottawa-Engineer-ON/604/" class="jobTitle-link">Senior Engineer &amp; Co</a></span></td>'
               '<td class="colDate"><span class="jobDate">Oct 9, 2026\n</span></td>'
               '<td class="colLocation"><span class="jobLocation">\n Ottawa, Ontario, Canada\n </span></td></tr>')
        page = '<html><a href="/search/">x</a><img src="https://rmkcdn.successfactors.com/a.gif"></html>'
        http = FakeHttp(text={
            "https://careers.acme.com/": page,
            "https://careers.acme.com/search/?q=&startrow=0": f"<table>{row}</table>",
            "https://careers.acme.com/search/?q=&startrow=1": "<table></table>"})
        b = ats.detect("https://careers.acme.com/", http)
        self.assertEqual((b.ats, b.params), ("successfactors", {"base": "https://careers.acme.com"}))
        [j] = ats.fetch_jobs(b, http)
        self.assertEqual((j.title, j.url, j.location, j.posted),
                         ("Senior Engineer & Co", "https://careers.acme.com/job/Ottawa-Engineer-ON/604/",
                          "Ottawa, Ontario, Canada", "2026-10-09"))

    def test_jsonld_graph_and_list(self):
        html = ('<script type="application/ld+json">{"@graph":[{"@type":"JobPosting","title":"Phys &amp; Co",'
                '"url":"https://x/1","datePosted":"2026-05-06","hiringOrganization":{"name":"Acme"},'
                '"jobLocation":{"address":{"addressLocality":"Ottawa","addressRegion":"ON","addressCountry":"CA"}}}]}</script>'
                '<script type="application/ld+json">{"@type":"ItemList","itemListElement":[{"item":{"@type":"JobPosting","title":"B"}}]}</script>'
                '<script type="application/ld+json">{broken</script>')
        http = FakeHttp(text={"https://x/careers": html})
        jobs = self.fetch("jsonld", {"url": "https://x/careers"}, http)
        self.assertEqual([j.title for j in jobs], ["Phys & Co", "B"])
        self.assertEqual((jobs[0].location, jobs[0].company), ("Ottawa, ON, CA", "Acme"))
        self.assertEqual(jobs[1].url, "https://x/careers")

    def test_errors_classified(self):
        http = FakeHttp(json={"https://boards-api.greenhouse.io/v1/boards/acme/jobs": FetchError("HTTP 503", True)})
        with self.assertRaises(FetchError) as cm:
            self.fetch("greenhouse", {"token": "acme"}, http)
        self.assertTrue(cm.exception.transient)
        with self.assertRaises(FetchError) as cm:
            self.fetch("greenhouse", {"token": "gone"}, http)
        self.assertFalse(cm.exception.transient)


if __name__ == "__main__":
    unittest.main()


class OracleOutage(unittest.TestCase):
    def test_outage_is_indeterminate_not_rejected(self):
        from collect.ats.registry import PROVIDERS
        b = Board("oraclecx", {"hosts": "acme.fa.oraclecloud.com", "sites": "CX_1"})
        http = FakeHttp(json={})
        api = ("https://acme.fa.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
               "?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs%3BsiteNumber%3DCX_1"
               "%2Climit%3D100%2Coffset%3D0%2CsortBy%3DPOSTING_DATES_DESC")
        http.json[api] = FetchError("réponse non-JSON", transient=False)
        self.assertIsNone(PROVIDERS["oraclecx"].verify(b, http))
        http.json[api] = FetchError("HTTP 404", transient=False, status=404)
        self.assertFalse(PROVIDERS["oraclecx"].verify(Board("oraclecx", {"hosts": "acme.fa.oraclecloud.com", "sites": "CX_1"}), http))
