"""
Web search for the organiser finder.

Tries every search engine that's available, best first, and moves on to the
next one if a search fails (blocked, timed out, out of credits):
  TAVILY_API_KEY                         Tavily (1,000 free searches a month, no card)
  SERPER_API_KEY                         Google results via serper.dev (2,500 free searches)
  GOOGLE_CSE_KEY + GOOGLE_CSE_ID         Google Programmable Search
  BRAVE_SEARCH_KEY                       Brave Search
  always                                 Bing's normal results page (free, no key)
  always                                 DuckDuckGo's plain pages (free, no key; often blocks servers)

Each returns a list of {"title", "url", "snippet"}.
"""
import html
import logging
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import requests
from django.conf import settings

logger = logging.getLogger("nexivo.scout")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
TIMEOUT = 15


class SearchError(Exception):
    pass


def available():
    names = []
    if getattr(settings, "TAVILY_API_KEY", ""):
        names.append("tavily")
    if getattr(settings, "SERPER_API_KEY", ""):
        names.append("serper")
    if getattr(settings, "GOOGLE_CSE_KEY", "") and getattr(settings, "GOOGLE_CSE_ID", ""):
        names.append("google")
    if getattr(settings, "BRAVE_SEARCH_KEY", ""):
        names.append("brave")
    return names + ["bing", "duckduckgo_lite", "duckduckgo"]


def provider_name():
    return available()[0]


# Engines that failed recently are skipped for a while instead of wasting a timeout on every search.
_resting = {}
REST_SECONDS = 1800


def search(query, num=10):
    """(engine used, results). Raises SearchError only if every engine failed."""
    import time
    errors = []
    now = time.time()
    names = available()
    usable = [n for n in names if _resting.get(n, 0) <= now] or names
    for name in usable:
        try:
            results = PROVIDERS[name](query, num)
        except (requests.RequestException, SearchError, ValueError) as exc:
            errors.append(f"{name}: {str(exc)[:120]}")
            _resting[name] = now + REST_SECONDS
            continue
        _resting.pop(name, None)
        return name, results
    raise SearchError("; ".join(errors) or "no search engine")


def _tavily(query, num):
    key = settings.TAVILY_API_KEY
    r = requests.post("https://api.tavily.com/search", timeout=TIMEOUT,
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      json={"api_key": key, "query": query, "max_results": min(num, 20), "search_depth": "basic"})
    if r.status_code >= 400:
        raise SearchError(f"tavily {r.status_code}: {r.text[:200]}")
    return [{"title": i.get("title", ""), "url": i.get("url", ""), "snippet": (i.get("content") or "")[:500]}
            for i in r.json().get("results", [])]


class _BingParser(HTMLParser):
    """Reads titles, links and snippets from Bing's results page."""
    def __init__(self):
        super().__init__()
        self.results, self._cur, self._field, self._depth = [], None, None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "") or ""
        if tag == "li" and "b_algo" in cls:
            self._cur = {"title": "", "url": "", "snippet": ""}
            self.results.append(self._cur)
        elif self._cur is not None:
            if tag == "h2":
                self._field = "title"
            elif tag == "a" and self._field == "title" and not self._cur["url"]:
                self._cur["url"] = _bing_target(a.get("href", ""))
            elif tag == "p" or (tag == "div" and "b_caption" in cls):
                if not self._cur["snippet"]:
                    self._field = "snippet"

    def handle_endtag(self, tag):
        if tag in ("h2", "p"):
            self._field = None

    def handle_data(self, data):
        if self._cur is not None and self._field:
            self._cur[self._field] += data


def _bing_target(href):
    # Bing sometimes wraps links: /ck/a?...&u=a1<base64 url>
    if "bing.com/ck/a" in href and "u=a1" in href:
        import base64
        enc = parse_qs(urlparse(href).query).get("u", [""])[0][2:]
        try:
            return base64.urlsafe_b64decode(enc + "=" * (-len(enc) % 4)).decode()
        except Exception:
            return ""
    return href


def _bing(query, num):
    r = requests.get("https://www.bing.com/search", params={"q": query, "count": min(num, 30), "setlang": "en"},
                     headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=(8, TIMEOUT))
    if r.status_code >= 400:
        raise SearchError(f"bing {r.status_code}")
    p = _BingParser()
    p.feed(r.text)
    out = [{k: html.unescape(v).strip() for k, v in x.items()} for x in p.results if x["url"].startswith("http")]
    if not out and "b_results" not in r.text:
        raise SearchError("bing returned a page without results (probably a check page)")
    return out[:num]


def _duckduckgo_lite(query, num):
    r = requests.post("https://lite.duckduckgo.com/lite/", data={"q": query, "kl": "wt-wt"},
                      headers={"User-Agent": UA}, timeout=(8, TIMEOUT))
    if r.status_code >= 400:
        raise SearchError(f"duckduckgo lite {r.status_code}")
    links = re.findall(r'<a[^>]+href="([^"]+)"[^>]*class=[\'"]result-link[\'"][^>]*>(.*?)</a>', r.text, re.S)
    snippets = re.findall(r"<td[^>]*class=['\"]result-snippet['\"][^>]*>(.*?)</td>", r.text, re.S)
    out = []
    for i, (href, title) in enumerate(links):
        url = _ddg_target(href)
        if url.startswith("http"):
            out.append({"title": html.unescape(_strip(title)).strip(), "url": url,
                        "snippet": html.unescape(_strip(snippets[i] if i < len(snippets) else "")).strip()})
    return out[:num]


def _serper(query, num):
    r = requests.post("https://google.serper.dev/search", timeout=TIMEOUT,
                      headers={"X-API-KEY": settings.SERPER_API_KEY, "Content-Type": "application/json"},
                      json={"q": query, "num": num})
    if r.status_code >= 400:
        raise SearchError(f"serper {r.status_code}: {r.text[:200]}")
    return [{"title": i.get("title", ""), "url": i.get("link", ""), "snippet": i.get("snippet", "")}
            for i in r.json().get("organic", [])]


def _google(query, num):
    r = requests.get("https://www.googleapis.com/customsearch/v1", timeout=TIMEOUT,
                     params={"key": settings.GOOGLE_CSE_KEY, "cx": settings.GOOGLE_CSE_ID, "q": query,
                             "num": min(num, 10)})
    if r.status_code >= 400:
        raise SearchError(f"google {r.status_code}: {r.text[:200]}")
    return [{"title": i.get("title", ""), "url": i.get("link", ""), "snippet": i.get("snippet", "")}
            for i in r.json().get("items", [])]


def _brave(query, num):
    r = requests.get("https://api.search.brave.com/res/v1/web/search", timeout=TIMEOUT,
                     headers={"X-Subscription-Token": settings.BRAVE_SEARCH_KEY, "Accept": "application/json"},
                     params={"q": query, "count": min(num, 20)})
    if r.status_code >= 400:
        raise SearchError(f"brave {r.status_code}: {r.text[:200]}")
    return [{"title": i.get("title", ""), "url": i.get("url", ""), "snippet": _strip(i.get("description", ""))}
            for i in r.json().get("web", {}).get("results", [])]


class _DDGParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results, self._cur, self._field = [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "") or ""
        if tag == "a" and "result__a" in cls:
            self._cur = {"title": "", "url": _ddg_target(a.get("href", "")), "snippet": ""}
            self.results.append(self._cur)
            self._field = "title"
        elif tag in ("a", "div") and "result__snippet" in cls and self._cur is not None:
            self._field = "snippet"

    def handle_endtag(self, tag):
        if tag in ("a", "div"):
            self._field = None

    def handle_data(self, data):
        if self._cur is not None and self._field:
            self._cur[self._field] += data


def _ddg_target(href):
    if "uddg=" in href:
        return unquote(parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query)
                       .get("uddg", [""])[0])
    return href


def _duckduckgo(query, num):
    r = requests.post("https://html.duckduckgo.com/html/", data={"q": query, "kl": "wt-wt"},
                      headers={"User-Agent": UA}, timeout=(8, TIMEOUT))
    if r.status_code >= 400:
        raise SearchError(f"duckduckgo {r.status_code}")
    p = _DDGParser()
    p.feed(r.text)
    out = [{k: html.unescape(v).strip() for k, v in x.items()} for x in p.results if x["url"].startswith("http")]
    return out[:num]


def _strip(s):
    return re.sub(r"<[^>]+>", "", s or "")


PROVIDERS = {"tavily": _tavily, "serper": _serper, "google": _google, "brave": _brave, "bing": _bing,
             "duckduckgo_lite": _duckduckgo_lite, "duckduckgo": _duckduckgo}
