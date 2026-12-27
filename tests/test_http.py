import unittest
from unittest import mock

from collect.ats import FetchError, Http
from collect.ats import base


class Resp:
    def __init__(self, status, headers=None):
        self.status_code, self.headers, self.url, self.text = status, headers or {}, "u", ""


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


if __name__ == "__main__":
    unittest.main()
