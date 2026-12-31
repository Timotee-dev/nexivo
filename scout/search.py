"""
Web search for the organiser finder.

Uses the best search engine that's set up, in this order:
  SERPER_API_KEY                         Google results via serper.dev (2,500 free searches)
  GOOGLE_CSE_KEY + GOOGLE_CSE_ID         Google Programmable Search (100 free searches a day)
  BRAVE_SEARCH_KEY                       Brave Search (2,000 free a month)
  nothing set                            DuckDuckGo's plain HTML page (free, no key; slower and
                                         can be rate-limited, so the finder searches gently)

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


def provider_name():
    if getattr(settings, "SERPER_API_KEY", ""):
        return "serper"
    if getattr(settings, "GOOGLE_CSE_KEY", "") and getattr(settings, "GOOGLE_CSE_ID", ""):
        return "google"
    if getattr(settings, "BRAVE_SEARCH_KEY", ""):
        return "brave"
    return "duckduckgo"


def search(query, num=10):
    name = provider_name()
    try:
        return name, PROVIDERS[name](query, num)
    except requests.RequestException as exc:
        raise SearchError(f"{name}: {exc}") from exc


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
                      headers={"User-Agent": UA}, timeout=TIMEOUT)
    if r.status_code >= 400:
        raise SearchError(f"duckduckgo {r.status_code}")
    p = _DDGParser()
    p.feed(r.text)
    out = [{k: html.unescape(v).strip() for k, v in x.items()} for x in p.results if x["url"].startswith("http")]
    return out[:num]


def _strip(s):
    return re.sub(r"<[^>]+>", "", s or "")


PROVIDERS = {"serper": _serper, "google": _google, "brave": _brave, "duckduckgo": _duckduckgo}
