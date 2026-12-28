import unittest
from unittest import mock

from collect.ats import FetchError, Http, Job, base, registry
from tests.fakes import FakeHttp


class Resp:
    def __init__(self, status, headers=None, content=b""):
        self.status_code, self.headers, self.url, self.content = status, headers or {}, "https://a.com/", content
        self.encoding = base.requests.utils.get_encoding_from_headers({"content-type": self.headers.get("Content-Type", "")})


class Session:
    def __init__(self, responses):
        self.responses, self.headers, self.n = list(responses), {}, 0

    def request(self, *a, **kw):
        self.n += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@mock.patch.object(base, "MIN_INTERVAL", 0)
@mock.patch.object(base.time, "sleep")
class HttpRetry(unittest.TestCase):
    def test_429_then_ok(self, sleep):
        s = Session([Resp(429, {"Retry-After": "2"}), Resp(200)])
        Http(s)._request("GET", "https://a.example.com/x")
        sleep.assert_called_once_with(2.0)

    def test_long_retry_after_gives_up(self, sleep):
        s = Session([Resp(429, {"Retry-After": "1490"}), Resp(200)])
        with self.assertRaises(FetchError) as cm:
            Http(s)._request("GET", "https://a.example.com/x")
        self.assertEqual((cm.exception.status, cm.exception.transient, s.n), (429, True, 1))
        sleep.assert_not_called()

    def test_429_exhausted(self, sleep):
        s = Session([Resp(429)] * 5)
        with self.assertRaises(FetchError):
            Http(s)._request("GET", "https://a.example.com/x")
        self.assertEqual(s.n, 1 + base.RETRIES_429)

    def test_5xx_and_network_retry_once(self, sleep):
        s = Session([Resp(503), Resp(200)])
        Http(s)._request("GET", "https://a.example.com/x")
        s = Session([base.requests.ConnectionError(), base.requests.ConnectionError()])
        with self.assertRaises(FetchError) as cm:
            Http(s)._request("GET", "https://a.example.com/x")
        self.assertTrue(cm.exception.transient)

    def test_403_is_structural_with_status(self, sleep):
        with self.assertRaises(FetchError) as cm:
            Http(Session([Resp(403)]))._request("GET", "https://a.example.com/x")
        self.assertEqual((cm.exception.status, cm.exception.transient), (403, False))

    def test_gate_shared_per_domain(self, sleep):
        g1 = Http._gate("https://a.wd3.myworkdayjobs.com/x")
        g2 = Http._gate("https://b.wd5.myworkdayjobs.com/y")
        self.assertIs(g1, g2)
        self.assertIsNot(g1, Http._gate("https://api.lever.co/z"))
        self.assertIsNot(Http._gate("https://jobs.acme.co.uk/"), Http._gate("https://jobs.other.co.uk/"))

    def test_page_text_is_decoded_correctly(self, sleep):
        def read(content, content_type="text/html"):
            return Http(Session([Resp(200, {"Content-Type": content_type}, content)])).get_text("https://a.com/")[1]
        for enc in ("utf-8", "cp1252"):                          # rien d'annoncé : déduit du contenu
            self.assertEqual(read("Ingénieur à Orléans".encode(enc)), "Ingénieur à Orléans")
        self.assertIn("été", read('<meta charset="iso-8859-1">été'.encode("latin-1")))
        self.assertIn("été", read('<meta http-equiv=x content="text/html; charset=utf-8">été'.encode()))
        self.assertEqual(read("été".encode("latin-1"), "text/html; charset=ISO-8859-1"), "été")
        self.assertEqual(read("été".encode()[:-1], "text/html"), "ét")                  # coupé au milieu du « é »
        self.assertEqual(read(b"abc", "text/html; charset=inconnu"), "abc")


class Addresses(unittest.TestCase):
    def test_registrable(self):
        for host, site in (("https://jobs.acme.com/x", "acme.com"), ("jobs.acme.co.uk", "acme.co.uk"),
                           ("https://emplois.ville.qc.ca", "ville.qc.ca"), ("www.interieur.gouv.fr:443", "interieur.gouv.fr"),
                           ("jobs.on.fr", "on.fr"), ("acme.com", "acme.com"), ("https://[oups/", "")):
            self.assertEqual(base.registrable(host), site)

    def test_malformed_link_is_ignored(self):
        page = '<a href="http://[oups">Voir les offres</a><a href="/jobs/search">Voir les offres</a>'
        self.assertEqual(registry.listing_links(page, "https://acme.com/"), ["https://acme.com/jobs/search"])
        self.assertEqual(registry.listing_links('<a href="https://jobs.autre.co.uk/jobs">All jobs</a>', "https://acme.co.uk/"), [])

    def test_unexpected_answer_is_a_normal_failure(self):
        """Format d'API changé : la détection est refaite, la nuit n'est pas interrompue."""
        for answer in ([1, 2], {"jobs": ["texte"]}, {"jobs": 5}):
            http = FakeHttp(json={"https://boards-api.greenhouse.io/v1/boards/x/jobs": answer})
            with self.assertRaises(FetchError) as cm:
                registry.fetch_jobs(registry.Board("greenhouse", {"token": "x"}), http)
            self.assertFalse(cm.exception.transient)

    def test_missing_field_is_an_empty_text(self):
        job = Job(None, "u", location=None, description=None)
        self.assertEqual((job.title, job.location, job.description), ("", "", ""))


if __name__ == "__main__":
    unittest.main()
