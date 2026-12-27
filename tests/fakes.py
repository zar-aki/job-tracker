from collect.ats import FetchError


class FakeHttp:
    """Faux Http : réponses indexées par URL ; une FetchError peut être injectée."""

    def __init__(self, json=None, text=None, post=None):
        self.json, self.text, self.post = json or {}, text or {}, post or {}
        self.calls = []

    def _get(self, table, url):
        self.calls.append(url)
        v = table.get(url)
        if v is None:
            raise FetchError("HTTP 404", transient=False)
        if isinstance(v, FetchError):
            raise v
        return v

    def get_json(self, url, params=None):
        return self._get(self.json, url)

    def post_json(self, url, body):
        v = self.post.get(url)
        if callable(v):
            self.calls.append(url)
            return v(body)
        return self._get(self.post, url)

    def request_json(self, method, url, body=None, headers=None):
        v = self.post.get(url) if method == "POST" else self.json.get(url)
        if callable(v):
            self.calls.append(url)
            return v(body)
        return self._get(self.post if method == "POST" else self.json, url)

    def get_text(self, url, **kw):
        v = self._get(self.text, url)
        return v if isinstance(v, tuple) else (url, v)
