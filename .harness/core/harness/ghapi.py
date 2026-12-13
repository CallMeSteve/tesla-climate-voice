"""A small GitHub REST and GraphQL client (standard library only), and a fake for tests."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")


class GitHubError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message[:300]}")
        self.status = status


class GitHub:
    def __init__(self, token: str | None = None):
        self.token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not self.token:
            raise GitHubError(0, "no GITHUB_TOKEN")

    def request(self, method: str, path: str, body=None, accept="application/vnd.github+json", raw=False):
        url = path if path.startswith("http") else API + path
        req = urllib.request.Request(url, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "tesla-climate-voice-harness")
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, data=data, timeout=60) as resp:
                text = resp.read().decode("utf-8", errors="replace")
                link = resp.headers.get("Link", "")
        except urllib.error.HTTPError as exc:
            raise GitHubError(exc.code, exc.read().decode("utf-8", errors="replace")) from exc
        if raw:
            return text
        return (json.loads(text) if text else {}), link

    def get(self, path: str, accept="application/vnd.github+json"):
        return self.request("GET", path, accept=accept)[0]

    def get_raw(self, path: str, accept: str):
        return self.request("GET", path, accept=accept, raw=True)

    def post(self, path: str, body):
        return self.request("POST", path, body)[0]

    def put(self, path: str, body):
        return self.request("PUT", path, body)[0]

    def patch(self, path: str, body):
        return self.request("PATCH", path, body)[0]

    def paginate(self, path: str, key: str | None = None, limit: int = 1000):
        """Follow Link headers. `key` picks a list out of an object answer."""
        out: list = []
        sep = "&" if "?" in path else "?"
        url = path if "per_page=" in path else f"{path}{sep}per_page=100"
        while url and len(out) < limit:
            data, link = self.request("GET", url)
            out.extend(data[key] if key else data)
            url = None
            for part in link.split(","):
                if 'rel="next"' in part:
                    url = part[part.find("<") + 1 : part.find(">")]
        return out

    def graphql(self, query: str, variables: dict):
        data, _ = self.request("POST", "/graphql", {"query": query, "variables": variables})
        if data.get("errors"):
            raise GitHubError(200, json.dumps(data["errors"]))
        return data["data"]


class FakeGitHub:
    """Serves recorded API answers: a dict of 'METHOD path' -> answer. Records writes."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.writes: list = []

    def _find(self, method: str, path: str):
        key = f"{method} {path.split('?')[0]}"
        if key not in self.answers:
            raise GitHubError(404, f"no recorded answer for {key}")
        ans = self.answers[key]
        if isinstance(ans, GitHubError):
            raise ans
        return ans

    def get(self, path, accept=None):
        return self._find("GET", path)

    def get_raw(self, path, accept):
        return self._find("GET", path)

    def paginate(self, path, key=None, limit=1000):
        data = self._find("GET", path)
        return data[key] if key else data

    def post(self, path, body):
        self.writes.append(("POST", path, body))
        return {}

    def put(self, path, body):
        self.writes.append(("PUT", path, body))
        return {}

    def patch(self, path, body):
        self.writes.append(("PATCH", path, body))
        return {}

    def graphql(self, query, variables):
        self.writes.append(("GRAPHQL", query.split("(")[0].strip(), variables))
        return {}
