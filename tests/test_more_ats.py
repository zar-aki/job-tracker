"""Connecteurs ajoutés pour le banc d'essai, sur réponses simulées."""
import unittest
from unittest import mock

from collect import ats
from collect.ats import Job
from collect.ats.base import Partial, read_pages, read_query
from collect.ats.htmllist import extract as html_jobs
from collect.ats.identity import same_name
from collect.ats.radancy import parse_results
from collect.ats.sitemap import title_from_url
from collect.ats.successfactors import _city
from collect.tracker import CheckResult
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
        self.assertFalse(isinstance(ats.fetch_jobs(b, http), Partial))
        http.text = {u: t + "Page 1 of 60" for u, t in http.text.items()}       # pages suivantes refusées aux robots
        self.assertIsInstance(ats.fetch_jobs(b, http), Partial)

    def test_rippling_offer_with_several_places(self):
        rows = [{"uuid": "1", "name": "Dev", "url": "https://r/1", "workLocation": {"label": w}} for w in ("Paris", "Lyon")]
        http = FakeHttp(json={"https://api.rippling.com/platform/api/ats/v1/board/acme/jobs": rows})
        [job] = ats.fetch_jobs(ats.Board("rippling", {"token": "acme"}), http)
        self.assertEqual(job.location, "Paris / Lyon")

    def test_paradox_reads_every_offer_of_a_page(self):
        def item(i):
            return (f'<li><a class="results-list__item-title--link" href="/dev-{i}/job/R-{i}">Dev {i}</a>'
                    f'<span class="results-list__item-street--label">Lyon {i}</span></li>')
        http = FakeHttp(text={"https://jobs.acme.com/jobs/page/1": f"<ul>{''.join(map(item, range(10)))}</ul>",
                              "https://jobs.acme.com/jobs/page/2": f"<ul>{item(9)}{item(10)}</ul>",
                              "https://jobs.acme.com/jobs/page/3": ""})
        jobs = ats.fetch_jobs(ats.Board("paradox", {"base": "https://jobs.acme.com"}), http)
        self.assertEqual([(j.title, j.location) for j in jobs], [(f"Dev {i}", f"Lyon {i}") for i in range(11)])


class LongLists(unittest.TestCase):
    """Listes trop longues pour être lues en entier (Safran : 4 393 offres)."""
    def offers(self, total, size, match):
        calls = []

        def page(query, n):
            calls.append((query, n))
            found = [i for i in range(total) if not query or match(query, i)]
            return [Job(f"T{i}", f"u{i}", extra={"id": str(i)}) for i in found[n * size:(n + 1) * size]]
        return page, calls

    def test_complete_when_short_enough(self):
        page, calls = self.offers(25, 10, None)
        jobs = read_pages(page, ["dev"], 5)
        self.assertEqual((len(jobs), isinstance(jobs, Partial)), (25, False))
        self.assertEqual({q for q, _ in calls}, {""})            # pas de recherche inutile

    def test_keywords_are_searched_beyond_the_limit(self):
        page, _ = self.offers(1000, 10, lambda q, i: i in (3, 500, 999))
        jobs = read_pages(page, ["dev"], 5)
        self.assertEqual([j.title for j in jobs][-3:], ["T49", "T500", "T999"])
        self.assertIsInstance(jobs, Partial)
        self.assertFalse(CheckResult(jobs=jobs, board={"type": "talentsoft"}).complete)      # absence ≠ retrait
        self.assertTrue(CheckResult(jobs=list(jobs), board={"type": "talentsoft"}).complete)

    def test_page_already_seen_with_another_keyword(self):
        """« data » commence par les offres déjà trouvées avec « engineer » : la suite est lue quand même."""
        found = {"engineer": range(20), "data": [*range(10), *range(20, 25)]}
        for size, calls in ((10, 5), (0, 6)):                  # taille de page connue : une requête de moins
            jobs, page = {}, mock.Mock(side_effect=lambda q, n: [Job(f"T{i}", f"u{i}") for i in found[q][n * 10:n * 10 + 10]])
            self.assertTrue(all(read_query(jobs, page, q, 20, size) for q in found))
            self.assertEqual((len(jobs), page.call_count), (25, calls))

    def test_site_that_repeats_its_last_page(self):
        jobs = read_pages(lambda q, n: [Job("A", "u1")], None, 5)
        self.assertEqual((len(jobs), isinstance(jobs, Partial)), (1, False))

    def test_missing_page_is_the_end_but_a_failure_is_a_failure(self):
        def page(status):
            def read(query, n):
                if n:
                    raise ats.FetchError("x", status=status)
                return [Job("A", "u1")]
            return read
        self.assertEqual(len(read_pages(page(404), None, 5)), 1)
        with self.assertRaises(ats.FetchError):
            read_pages(page(503), None, 5)

    def test_avature_and_talentsoft_search_addresses(self):
        http = FakeHttp()
        for board, first in ((ats.Board("avature", {"base": "https://a.net/en_US/careers"}),
                              "https://a.net/en_US/careers/SearchJobs/?jobOffset=0"),
                             (ats.Board("talentsoft", {"base": "https://t.fr"}),
                              "https://t.fr/offre-de-emploi/liste-toutes-offres.aspx?page=1")):
            with self.assertRaises(ats.FetchError):
                ats.fetch_jobs(board, http)
            self.assertEqual(http.calls[-1], first)
        item = '<a href="/offre-de-emploi/emploi-dev_{0}.aspx">Dev {0}</a>'
        base = "https://t.fr/offre-de-emploi/liste-toutes-offres.aspx?page="
        http = FakeHttp(text={**{f"{base}{n}": item.format(n) for n in (1, 2)},
                              f"{base}1&keywords=data%20engineer": item.format(77), f"{base}2&keywords=data%20engineer": ""})
        with mock.patch("collect.ats.talentsoft.MAX_PAGES", 2):
            jobs = ats.fetch_jobs(ats.Board("talentsoft", {"base": "https://t.fr"}), http, ["data engineer"])
        self.assertEqual([j.title for j in jobs], ["Dev 1", "Dev 2", "Dev 77"])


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

    def test_avature_table(self):
        page = ('<tr><th><a href="/en_CA/careers/JobDetail/DEV/12" title="Dev">Dev &amp; Ops</a></th> <td> Montreal, Quebec </td>'
                '<td>Hybrid</td></tr><tr><th><a href="/en_CA/careers/JobDetail/OPS/13">Ops</a></th><td>Hybrid</td></tr>')
        base = "https://emplois.acme.ca/en_CA/careers"
        http = FakeHttp(text={f"{base}/SearchJobs/?jobOffset=0": page, f"{base}/SearchJobs/?jobOffset=2": ""})
        jobs = ats.fetch_jobs(ats.Board("avature", {"base": base}), http)
        self.assertEqual([(j.title, j.location, j.url) for j in jobs], [
            ("Dev & Ops", "Montreal, Quebec", "https://emplois.acme.ca/en_CA/careers/JobDetail/DEV/12"),
            ("Ops", "", "https://emplois.acme.ca/en_CA/careers/JobDetail/OPS/13")])

    def test_successfactors_city_in_the_address(self):
        for href, title, city in (("/job/PARIS-Gestionnaire-Middle-Office-75-75015/137/", "Gestionnaire Middle Office", "PARIS"),
                                  ("/job/LE-MANS-Charg%C3%A9%28e%29-de-client%C3%A8le/138/", "Chargé(e) de clientèle", "LE MANS"),
                                  ("/job/Gestionnaire-Middle-Office/139/", "Gestionnaire Middle Office", ""), ("/x", "A", "")):
            self.assertEqual(_city(href, title), city)

    def test_radancy_title_without_the_category(self):
        html = ('<a href="/job/lyon/dev/1/2" data-job-id="2"><span class="search-results--link-jobtitle">Data Engineer</span>'
                '<span class="job-location">Lyon, France</span><span class="job-categories">ENGINEERING / DESIGN</span></a>')
        [job] = parse_results(html, "https://jobs.acme.com")
        self.assertEqual((job.title, job.location), ("Data Engineer", "Lyon, France"))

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
